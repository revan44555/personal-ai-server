# Multi-tenant isolation design

Status: **partially implemented; opt-in static or persistent tenant mode**.

The gateway supports a static `TENANT_API_KEYS_JSON` map or a persistent SQLite credential registry configured with `TENANT_CREDENTIAL_DB_PATH` and `TENANT_CREDENTIAL_HMAC_KEY`. Tenant identity is derived from the authenticated bearer credential. RAG, Skills, aggregate request throttling, and daily request counts are tenant-scoped in registry mode and retained for 365 days. Global `/metrics` and `/monitoring` are blocked in tenant mode to prevent cross-tenant telemetry disclosure. The default remains the legacy shared-key mode. This is not a complete production multi-tenant account service; the remaining work is listed below.

## 1. Identity and authentication

- **Implemented:** static JSON credentials remain supported for compatibility; each bearer key must be at least 32 characters and map to a unique, non-reserved tenant ID.
- **Implemented:** persistent SQLite registry stores keyed HMAC-SHA256 digests, never raw API keys. The local CLI creates, lists, and revokes credentials; the gateway checks the registry on each protected request, so revocation takes effect without restart.
- **Implemented:** derive `tenant_id` in gateway middleware from the matched bearer credential; registry tenant IDs are validated again when read from storage.
- **Implemented:** reject caller-supplied tenant ownership fields in the RAG upload/search request schemas.
- **Not implemented:** external identity provider, remote administrative API, self-service provisioning, or seamless HMAC-key rotation. Losing or changing the registry HMAC key invalidates all stored credentials.
- The legacy single-key mode remains available when neither tenant configuration is present. Static map and registry modes are mutually exclusive.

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

**Implemented:** `scripts/sqlite_backup.py` uses SQLite's online backup API (including committed WAL content), verifies the copy with `PRAGMA integrity_check`, and supports restore after the service is stopped. Tests cover WAL consistency, file permissions, path safety, and restore behavior.

**Implemented:** schema migration version 1 is recorded in `schema_migrations`; startup applies the tenant column and tenant-scoped indexes in a transaction, and refuses databases with a newer unknown schema version.

**Implemented:** before applying the first tenant migration to a pre-existing RAG database, startup creates a verified online backup alongside the database using a `.pre-tenant-migration-*.sqlite3` suffix. Migration itself is transactional and versioned.

**Still not implemented:** maintenance-mode migration command or automatic rollback. Operators should still create and verify an independent backup before schema changes.

## 3. Mandatory store API changes

Implemented store methods accept a trusted `tenant_id` keyword (defaulting to `legacy` for backward compatibility): `add_document`, `list_documents`, `delete_document`, and `search`. Duplicate detection, per-tenant document counts, document listing, vector candidates, FTS candidates, and deletion are tenant-scoped before results are returned. Gateway handlers pass only the identity set by authentication middleware. An unguessable document UUID is not authorization: delete still checks tenant ownership.

## 4. Skills, uploads, and other state

- **Implemented:** Skills list, activation, enable/disable, import, recommended install, export, and delete operate on a server-derived tenant-specific directory in tenant mode. Tenant Skills roots are owner-only (mode 0700), and symbolic-link roots are rejected.
- **Implemented:** document uploads, including ZIP members, are indexed using the authenticated tenant identity.
- **Implemented in registry mode:** daily request counters grouped by tenant and category (inference, tools, RAG, Skills), retained for 365 days; and route outcome audit events (category, method, HTTP status), retained for 90 days and capped at 100,000 recent events per tenant. These are admitted request counts and metadata-only audit events, not token usage or billing. Failed authentication and rate-limit denials are not yet audited.
- **Not implemented:** server-side conversation history, audit coverage for failed authentication/rate-limit denials/credential administration, background jobs, or any future shared cache policy. Review each new server-side state feature before exposing it to tenant mode.

## 5. Required negative tests

Current tests cover two-tenant RAG list/search/delete/deduplication, legacy-row migration, gateway credential selection, rejection of forged RAG tenant fields, separate Skills import/enable state, registry persistence, immediate revocation, tampered tenant identity rejection, CLI operations, aggregate tenant request limits across IPs, daily usage counts, and SQLite backup/restore. Remaining useful coverage includes explicit FTS-only cases, automated RAG migration rollback, and a long-lived deployment test using an actual persistent volume. These tests run in GitHub Actions.

## 6. Rollout gates

Tenant mode is opt-in. The gateway now enforces an aggregate request-rate limit per tenant across client IPs as well as a per-tenant/IP limit (defaults: 20 requests per 60 seconds). Registry mode records daily admitted request counts by category. These are not token-based inference budgets.

Before treating the service as a complete production multi-tenant platform, add an external identity provider or remote administrative interface, a tested HMAC-key rotation procedure, token-based inference/tool budgets, tenant-aware audit events and monitoring, automated migration rollback, scheduled backup/restore exercises, and an end-to-end deployment test with independent credentials on persistent storage.
