# Security model and deployment limitations

This document describes the current security boundary of the repository. It is not a claim of production certification or a substitute for a deployment-specific threat assessment.

## Supported trust models

The default configuration remains **single trusted operator / single shared API credential**. An opt-in static tenant credential mode is also implemented for isolated RAG and Skills data.

- Without `TENANT_API_KEYS_JSON`, one shared Bearer API key protects inference, RAG, Skills, tools, and monitoring endpoints. All clients share one RAG corpus and Skills directory.
- With `TENANT_API_KEYS_JSON`, the gateway authenticates each configured bearer key and derives a tenant identity from that credential. RAG documents and retrieval, Skills directories (with owner-only directory permissions), and rate-limit buckets are scoped to that tenant.
- Tenant credentials must be at least 32 characters and map to unique tenant IDs. The reserved `legacy` identity cannot be assigned to a tenant credential.
- Existing RAG records are migrated to the `legacy` identity and are not visible to newly configured tenant IDs.
- The tenant credential map is static deployment configuration, not a persistent user/account registry. Key rotation requires updating the secret and restarting the gateway.
- Inference, monitoring, and the upstream model remain shared. There is no tenant-scoped conversation history, audit console, self-service account lifecycle, or administrative revocation API.

Do not describe the service as a fully managed production multi-tenant platform. The tenant mode provides data separation for the listed RAG and Skills resources, but it does not provide complete account management or isolation of every shared service.

## Data and execution boundaries

| Area | Current protection | Remaining limitation |
| --- | --- | --- |
| Gateway | Bearer-key check, request-size cap, concurrency cap, persistent SQLite rate limit; optional static tenant credential map | No persistent account/key registry, revocation API, or tenant-wide usage accounting |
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

- Replace the static deployment credential map with a persistent credential registry or identity provider, including revocation, rotation overlap, and administrative lifecycle controls.
- Add tenant-scoped usage accounting and quotas for inference and tool execution; currently these services are shared.
- Define tenant-aware monitoring and audit logs without exposing other tenants' activity.
- Define retention, export, deletion, backup isolation, and tested disaster recovery procedures.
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
