# Multi-tenant isolation design

Status: **partially implemented; opt-in static tenant mode**.

The gateway supports tenant credentials through `TENANT_API_KEYS_JSON` or the `tenant_api_keys` argument. Tenant identity is derived from the matched bearer key, and RAG documents, Skills directories, and rate-limit buckets are tenant-scoped. The default remains the legacy shared-key mode. This is not yet a complete production multi-tenant account service; the remaining work is listed below.

## 1. Identity and authentication

- **Implemented:** load a static JSON map from deployment secrets; each bearer key must be at least 32 characters and map to a unique, non-reserved tenant ID.
- **Implemented:** derive `tenant_id` in gateway middleware from the matched bearer credential; compare the supplied authorization value using constant-time comparison.
- **Implemented:** reject caller-supplied tenant ownership fields in the RAG upload/search request schemas.
- **Not implemented:** persistent credential registry, digest-at-rest credential storage, self-service provisioning, revocation API, or bounded key-rotation overlap. Replace the static environment map with a managed identity service before production account lifecycle is required.
- The legacy single-key mode remains available when `TENANT_API_KEYS_JSON` is absent. When the map is configured, the legacy shared key is not accepted for protected routes.

## 2. RAG schema migration

Target schema (illustrative):

```sql
ALTER TABLE documents ADD COLUMN tenant_id TEXT;
CREATE INDEX idx_documents_tenant_created
    ON documents(tenant_id, created_at DESC);
CREATE INDEX idx_documents_tenant_sha
    ON documents(tenant_id, sha256);
```

**Implemented:** the store adds `tenant_id TEXT NOT NULL DEFAULT 'legacy'` to existing databases, creates tenant-scoped indexes, and assigns pre-existing rows to `legacy`. New content digests are namespaced by tenant before being stored, so identical content in different tenants does not collide. New databases use a unique index on `(tenant_id, sha256)`. On upgraded databases, SQLite's previous global unique constraint may remain; tenant-namespaced digests preserve separate tenant uploads without rebuilding that table.

**Not yet implemented:** a versioned migration ledger, a maintenance-mode migration command, automated backup verification, or a documented rollback tool. Back up the SQLite database safely before first tenant-mode startup, accounting for WAL/SHM state, and verify restore separately.

## 3. Mandatory store API changes

Implemented store methods accept a trusted `tenant_id` keyword (defaulting to `legacy` for backward compatibility): `add_document`, `list_documents`, `delete_document`, and `search`. Duplicate detection, per-tenant document counts, document listing, vector candidates, FTS candidates, and deletion are tenant-scoped before results are returned. Gateway handlers pass only the identity set by authentication middleware. An unguessable document UUID is not authorization: delete still checks tenant ownership.

## 4. Skills, uploads, and other state

- **Implemented:** Skills list, activation, enable/disable, import, recommended install, export, and delete operate on a server-derived tenant-specific directory in tenant mode. Tenant Skills roots are owner-only (mode 0700), and symbolic-link roots are rejected.
- **Implemented:** document uploads, including ZIP members, are indexed using the authenticated tenant identity.
- **Not implemented:** server-side conversation history, tenant-scoped audit records, background jobs, or any future shared cache policy. Review each new server-side state feature before exposing it to tenant mode.

## 5. Required negative tests

Current tests cover two-tenant RAG list/search/delete/deduplication, legacy-row migration, gateway credential selection, rejection of forged RAG tenant fields, and separate Skills import/enable state. Extend coverage to tenant export, Skills delete/activation, explicit FTS-only cases, key revocation/rotation when a registry exists, and persistent deployment storage. The real SQLite store tests and gateway middleware tests are run in CI.

## 6. Rollout gates

Tenant mode is currently opt-in and suitable only where the implemented RAG/Skills isolation is sufficient. Before production use as a complete multi-tenant service, add a managed credential lifecycle, tested backup/restore and rollback, tenant-scoped inference/tool quotas and usage accounting, tenant-aware audit/monitoring, and an end-to-end persistent deployment test with independent credentials.
