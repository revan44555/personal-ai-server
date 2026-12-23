# Security model and deployment limitations

This document describes the current security boundary of the repository. It is not a claim of production certification or a substitute for a deployment-specific threat assessment.

## Supported trust models

The default configuration remains **single trusted operator / single shared API credential**. Tenant mode is opt-in and can use either a static deployment map or the persistent credential registry.

- Without tenant configuration, one shared Bearer API key protects inference, RAG, Skills, tools, and monitoring endpoints. All clients share one RAG corpus and Skills directory.
- `TENANT_API_KEYS_JSON` provides compatibility with a static tenant-key map. It is not recommended for ongoing key lifecycle management.
- `TENANT_CREDENTIAL_DB_PATH` plus `TENANT_CREDENTIAL_HMAC_KEY` enables the SQLite credential registry. The gateway derives tenant identity from the matched credential digest on every protected request; revoked credentials stop authenticating without a gateway restart.
- Registry records contain a keyed HMAC-SHA256 digest, tenant ID, label, creation time, and optional revocation time. Raw API keys are returned once by the local management CLI and are never stored.
- The local `scripts/manage_tenant_credentials.py` utility creates, lists, and revokes credentials. It requires filesystem access to the registry and the HMAC key; there is no remote administrative endpoint.
- Configure either the static map or the registry, never both. The registry HMAC key must be at least 32 characters and must remain stable; losing or rotating it without a planned migration invalidates every stored credential.
- Registry database and SQLite sidecar files require private, persistent storage. Use `scripts/sqlite_backup.py` for consistent online backups and verified restores; back up the database and HMAC key separately and protect both. Kaggle session storage is ephemeral unless deliberately persisted.
- RAG documents, retrieval, Skills directories (with owner-only directory permissions), and rate-limit buckets are scoped to the authenticated tenant. In tenant mode, the configured request-rate limit applies both to the tenant aggregate across client IPs and to each tenant/client-IP pair. Existing RAG records remain under `legacy` and are not visible to newly configured tenants.
- Inference and the upstream model remain shared. Global monitoring endpoints are not exposed to tenant credentials. Registry mode records daily counts of rate-admitted authenticated requests by tenant and category (inference, tools, RAG, Skills); the local CLI can report these aggregates. This is request accounting, not token-based billing. There is no tenant-specific inference-token quota, tenant-scoped conversation history, remote account lifecycle, or tenant-aware audit console.

Do not describe the service as a fully managed production multi-tenant platform. The registry adds persistent credential lifecycle and immediate revocation, but it does not isolate every shared service or replace an external identity provider.

## Data and execution boundaries

| Area | Current protection | Remaining limitation |
| --- | --- | --- |
| Gateway | Bearer-key check, request-size cap, concurrency cap, persistent SQLite rate limit; optional HMAC-backed tenant credential registry with local create/list/revoke CLI | No remote identity provider, remote admin API, or tenant-wide inference/tool usage accounting |
| RAG | SQLite storage, bounded document sizes, file permissions, hybrid retrieval; tenant-scoped list/add/search/delete in tenant mode | Legacy default mode is shared; retrieved text can still influence model output despite prompt separation |
| Imported Skills | ZIP path/size/ratio checks; scripts are inert; tenant-specific directories with owner-only permissions in tenant mode | Legacy default mode is shared; Skill content is untrusted reference material, not a sandboxed workflow |
| Document parsing | PDF/DOCX/XLSX input and archive limits | Parser libraries run in the application process; no OS sandbox or resource cgroup |
| Tools | Explicit tool allowlist and bounded arguments | Tool results remain external data and must not be treated as instructions |
| Tunnel | Gateway authentication and rate limiting | Public exposure still depends on tunnel provider, TLS configuration, secret handling, and operator controls |

## Deployment requirements

Before exposing the gateway beyond a private test environment:

1. Use a high-entropy, dedicated API key. Keep it in the platform's secret store; never commit it, place it in a notebook output, or include it in logs.
2. Use HTTPS through a trusted tunnel or reverse proxy. Do not expose the inference server's loopback upstream directly.
3. Persist the rate-limit database only on storage with appropriate access controls. Kaggle session storage is ephemeral.
4. Restrict access to the host and its data directory. Protect RAG databases, WAL/SHM files, uploaded documents, model caches, and Skills files as sensitive data.
5. Keep dependencies and the base runtime updated. Review dependency changes before deployment.
6. Monitor authentication failures, rate-limit responses, process restarts, disk usage, and unexpected outbound traffic.
7. Back up required data securely and test restoration. Do not assume an ephemeral notebook session is durable storage.
8. Treat uploaded documents, retrieved passages, imported Skills, and tool results as untrusted input. Do not enable arbitrary code or shell execution based on their contents.

## Remaining work before production multi-tenant deployment

The following controls are still required before treating this as a complete multi-tenant product:

- Add an external identity provider or authenticated remote administrative interface if credential lifecycle must be managed without direct server filesystem access; define a safe HMAC-key rotation and credential migration procedure.
- Add tenant-scoped usage accounting and quotas for inference and tool execution; currently these services are shared.
- Define tenant-aware monitoring and audit logs without exposing other tenants' activity.
- Define retention, export, deletion, backup isolation, and scheduled disaster-recovery exercises. The repository now includes a SQLite online-backup/verified-restore utility, but operators must still schedule and test backups on their own persistent storage.
- Add tenant scoping to any future server-side conversation history, caches, and background jobs before enabling those features.
- Perform deployment-level security review and integration tests with two independent credentials and persistent storage.

Until those controls exist, use tenant mode only where its documented RAG and Skills isolation boundaries are sufficient.

## Reporting a vulnerability

Do not publish credentials, personal documents, or exploit details in a public issue. Contact the repository maintainer privately with a concise impact description and reproducible steps that avoid exposing real user data.


## Tenant-mode implementation status

The gateway now supports an opt-in tenant credential map through the `tenant_api_keys` argument or the `TENANT_API_KEYS_JSON` deployment environment variable. The value is a JSON object mapping each bearer key (at least 32 characters) to one unique tenant ID, for example:

```json
{"<secret-key-for-alpha>":"alpha","<secret-key-for-beta>":"beta"}
```

Keep this JSON in a deployment secret manager; never commit it or print it in logs. When configured, the legacy shared Bearer key is not accepted for protected routes. Each authenticated request receives its tenant identity from the matched credential; caller-supplied tenant IDs are not trusted. RAG documents, retrieval, deletion, Skills directories, and rate-limit buckets are tenant-scoped. Existing RAG rows are migrated as `legacy` and are not visible to newly configured tenant IDs.

This is an opt-in single-process credential map, not a complete user-management system: there is no self-service account lifecycle, persistent key registry, administrative revocation API, audit console, or tenant-scoped conversation history. The global monitoring endpoints and inference upstream remain shared. Review these constraints before production use with mutually untrusted tenants.
