# Multi-tenant isolation design

Status: **design only; not implemented**.

The current gateway has one shared Bearer key and one shared RAG/Skills store. Do not expose it to mutually untrusted users as a multi-tenant service. This document defines the minimum implementation sequence before that deployment model can be supported.

## 1. Identity and authentication

- Introduce a credential registry backed by a secret manager or a private database table. Never store raw API keys.
- Generate high-entropy per-user keys and store only a keyed HMAC digest. Compare digests in constant time.
- Resolve the credential to an immutable internal `tenant_id` in gateway middleware.
- Never accept `tenant_id`, `owner_id`, or equivalent ownership claims from request JSON, query parameters, or headers supplied by the caller.
- Support key revocation, rotation with a bounded overlap window, and per-tenant rate limits.
- Keep the current single-key mode explicitly marked as single-operator compatibility mode. Do not silently interpret one shared key as multiple tenants.

## 2. RAG schema migration

Target schema (illustrative):

```sql
ALTER TABLE documents ADD COLUMN tenant_id TEXT;
CREATE INDEX idx_documents_tenant_created
    ON documents(tenant_id, created_at DESC);
CREATE INDEX idx_documents_tenant_sha
    ON documents(tenant_id, sha256);
```

The final schema must enforce non-null tenant ownership for all tenant-mode records. A global `UNIQUE(sha256)` constraint must be replaced with tenant-scoped deduplication, such as `UNIQUE(tenant_id, sha256)`. Existing records must not be assigned to an arbitrary tenant.

Migration policy:

1. Back up the database and verify the backup can be restored.
2. Run migration in an explicit maintenance mode with writes disabled.
3. Preserve existing documents under a dedicated legacy-owner identity, or require an operator to explicitly assign/export/delete them. Never make legacy documents visible to every newly created tenant.
4. Rebuild constraints and indexes transactionally where SQLite permits; use a versioned migration table.
5. Verify document and chunk counts, FTS row mappings, embeddings, and checksums before enabling writes.
6. Keep a tested rollback/restore procedure. Do not rely on copying only the main SQLite file while WAL is active.

## 3. Mandatory store API changes

Every data operation must require a trusted tenant identity:

- `add_document(tenant_id, name, text)`
- `list_documents(tenant_id)`
- `delete_document(tenant_id, document_id)`
- `search(tenant_id, query, limit)`

Every SQL path must include tenant scoping, including duplicate detection, count limits, list, search, update, and delete. Dense-vector candidate generation and FTS candidate generation must both be tenant-scoped before ranking. A post-filter after global retrieval is insufficient because it can leak document metadata and distort ranking.

Use a composite identity for document references where appropriate. An unguessable document UUID is not authorization: every read and delete must still check the tenant.

## 4. Skills, uploads, and other state

- Store imported Skills in tenant-specific directories or object-storage prefixes with server-derived paths.
- Scope list, enable/disable, import, export, and delete to the authenticated tenant.
- Do not let a tenant choose filesystem paths.
- Apply the same tenant scope to upload staging, conversation history, caches, exports, background jobs, and audit records.
- Avoid global caches keyed only by document ID, filename, query, or content hash.

## 5. Required negative tests

Use two tenants, A and B, and seed distinct documents and Skills for each. Tests must prove:

- A cannot list, search, read, export, update, or delete B's data.
- B cannot list, search, read, export, update, or delete A's data.
- A duplicate upload by A does not disclose B's document ID or name.
- FTS and vector retrieval never return cross-tenant chunks.
- Forged tenant IDs in body, query, and headers are ignored.
- Revoked and rotated credentials behave as specified.
- Rate-limit buckets and usage accounting are tenant-scoped.
- Legacy records are not visible to a new tenant after migration.

Run these tests against the real SQLite schema and gateway middleware, not only mocked stores.

## 6. Rollout gates

Do not enable tenant mode until all of the following are complete:

- Versioned schema migration and tested restore.
- Credential registry, revocation, and key rotation.
- Tenant-scoped RAG and Skills operations.
- Tenant-scoped quotas, caches, and logs.
- Cross-tenant negative integration tests.
- A review of backup access, retention, deletion, and operational access.
- An end-to-end deployment test with two independent credentials.

Until then, the supported trust model remains one trusted operator using one shared API credential.
