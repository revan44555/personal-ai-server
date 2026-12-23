# Technical reference

Details for maintainers. For setup and daily use see the [README](../README.md).

A reproducible local OpenAI-compatible inference API for Gemma 4 E4B IT, powered by llama.cpp. The repository provides separate launchers for Kaggle and Google Colab.

**Scope:** model runtime, API and a small chat page. No coding agent, APK analyzer, or application pipeline.

## Supported launchers

- **Kaggle:** kaggle/kaggle-launcher.ipynb — preferred for repeatable GPU sessions. Prefers attached Kaggle Input Datasets for model/runtime artifacts, then falls back to Google Drive and Hugging Face; uses /kaggle/working for writable staging.
- **Colab:** colab/colab-launcher.ipynb — uses Google Drive for persistent model/runtime backups.

## Baseline model and runtime

- Model: gemma-4-E4B-it-Q4_K_M.gguf (about 4.98 GB decimal / 4.64 GiB)
- Model source: Xylolabs/gemma-4-E4B-it-GGUF
- Context: 16,384 tokens; if the server fails to start with it, the launcher retries with `context_fallback` (8,192); one parallel slot
- llama.cpp: full commit SHA in config/model-config.json
- API bind: 127.0.0.1:8000

The Q4_K_M quant is a quality/size compromise. Do not assume a higher context, larger batch, or multi-GPU split is faster: benchmark on the actual Kaggle GPU before changing the baseline.

## Kaggle quick start

1. Open kaggle/kaggle-launcher.ipynb in Kaggle.
2. In Notebook Settings, select a GPU and enable Internet. Generate a dedicated runtime cache key with `python scripts/runtime_manifest.py` on a trusted machine and save it as `RUNTIME_MANIFEST_HMAC_KEY` in Kaggle Secrets and Colab Secrets. Use the same value in both environments; never commit it or put it in Drive.
3. Run all cells in order.
4. After the first successful run, use **Save Version** with outputs enabled. Attach the saved output as an Input Dataset in later sessions.
5. The launcher verifies model SHA-256 and GGUF magic, resolves and records the Hugging Face revision, validates runtime ELF files and hashes, checks dynamic library dependencies, and reuses a compatible CUDA runtime Dataset when available.

The first run can take longer because it downloads the model and compiles llama.cpp. On later runs, attach the model/runtime Dataset as Input; the launcher checks Kaggle Input before Google Drive, avoiding a repeated multi-GiB Drive restore. Kaggle sessions are ephemeral; the 55-minute service TTL starts only after the API becomes healthy. Stopping the server does not stop the Kaggle session: use **Stop Session** in Kaggle when finished.

### Kaggle artifact layout

Save these output directories as a Kaggle Dataset. If you chose the model from an existing Kaggle Input Dataset, keep that original model Dataset attached on later runs; model-cache then stores the writable hash manifest and source metadata rather than a duplicate of the 5 GB model:

- /kaggle/working/model-cache/ — model cache, SHA-256 manifest and resolved source revision metadata.
- /kaggle/working/llama-runtime/ — llama-server, shared libraries and build-info.json.

Runtime artifacts are accepted only when the manifest has a valid HMAC-SHA256 signature from the out-of-band `RUNTIME_MANIFEST_HMAC_KEY`, is within its 90-day validity window, matches the exact llama.cpp commit, includes the current GPU compute capability, and validates the hashes of all required runtime files. If the key is absent, cached runtimes are rejected; a fresh build remains usable locally but is not persisted to Drive.

### Google Drive runtime restore

For runtime archives, the Kaggle launcher probes Google Drive byte-range support before starting parallel transfer. When supported, it downloads 8 MiB ranges with at most four concurrent connections. Every response must be HTTP 206 with the exact requested `Content-Range` and byte count; the assembled archive is checked against Drive's MD5 and SHA-256 metadata when available before it can be extracted. If Drive ignores Range requests, the launcher automatically uses the sequential downloader. Transient range failures are retried with bounded backoff; if the parallel transfer still fails, all partial ranges are discarded and the complete archive is retried sequentially. Failed or incomplete downloads remain temporary and are never promoted as a usable cache. The extracted runtime still passes its out-of-band HMAC authentication-tag and expiry checks, plus llama.cpp/CUDA compatibility, ELF and per-file SHA-256 checks.

## Configuration

All shared model and build settings live in config/model-config.json.

| Field | Meaning |
| --- | --- |
| model_name, model_file | API alias and exact GGUF filename |
| hf_repo_id, hf_revision | Hugging Face repository and requested revision |
| expected_sha256 | Optional pinned 64-character SHA-256; recommended for immutable deployments |
| min_model_bytes | Rejects implausibly small or truncated model files |
| context_length, port | llama-server context and local API port |
| context_fallback | Smaller context tried once if startup fails |
| service_ttl_minutes | How long the Kaggle API runs after it becomes healthy |
| worker_url | Optional Cloudflare Worker that receives the tunnel URL |
| llama_cpp_repo, llama_cpp_commit | Exact llama.cpp source and commit |
| repo_ref | Repository ref used by the Colab launcher |

The Kaggle launcher resolves hf_revision (including main) to a concrete Hugging Face commit before download and stores that resolved SHA in model-source.json. The committed config pins both hf_revision and expected_sha256; update them together when you change the model.

## API

Base URL inside the notebook runtime: http://127.0.0.1:8000.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | /health | Runtime health |
| GET | /v1/models | Available model |
| POST | /v1/chat/completions | Chat inference |

Example:

    curl http://127.0.0.1:8000/v1/chat/completions \
      -H "Content-Type: application/json" \
      -H "Authorization: Bearer $LLAMA_API_KEY" \
      -d '{"model":"gemma-4-E4B-it","messages":[{"role":"user","content":"Hello"}],"max_tokens":128}'

Omit the Authorization header when LLAMA_API_KEY is unset. In Kaggle, create a Notebook Secret named LLAMA_API_KEY; the launcher reads it without printing the value. The API binds to loopback and is not remotely reachable by default. Do not expose it through a tunnel without authentication, TLS, rate limiting and an explicit threat review.

The public gateway uses a persistent SQLite token bucket by default. Its database is `data/rate_limits.sqlite3`; set `RATE_LIMIT_DB_PATH` before starting the gateway to move it to a persistent volume. Client addresses are transformed with HMAC-SHA256 keyed by the API key before storage, and the database is created with owner-only file permissions. The default quota is 20 requests per 60 seconds per client identity, shared across gateway restarts and processes that use the same database and API key. Rotating the API key changes the pseudonymous client keys. Kaggle session storage is ephemeral, so use a mounted persistent path if the limit state must survive a new session.

### Public HTTPS access (Kaggle)

Section 6 of the notebook calls `open_tunnel` in `scripts/tunnel.py`. It refuses to start without `LLAMA_API_KEY` and checks, locally and through the public address, that requests without the key get 401.

- With a `NGROK_AUTHTOKEN` secret it uses the official ngrok Python SDK (`ngrok==1.8.0`, installed on first use). `NGROK_DOMAIN` is optional. The account's free-plan limits apply.
- Otherwise it downloads a pinned `cloudflared` release, verifies its SHA-256 and opens a [Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/). Quick Tunnels do not support Server-Sent Events, so clients must send `stream: false`; the address changes every time and is meant for testing.

`TUNNEL_UPDATE_SECRET` is optional and only registers the address with the Worker in `worker_url`. The tunnel stops with the API time limit.

## CUDA build

The build script requires a full llama.cpp commit SHA, CUDA Toolkit compiler, CMake, Git and the CUDA driver link stub. It disables GGML_NATIVE and builds for the detected/selected CUDA architecture list rather than relying on one device's native code generation. It writes build-info.json last and includes SHA-256 hashes for the required runtime files.

See [kaggle-cuda-build.md](kaggle-cuda-build.md) for the Kaggle artifact workflow.

## Tests

Run locally without a GPU:

    pip install -r requirements.txt
    python -m unittest discover -s tests -v

Tests validate config parsing, GGUF magic and hashes, runtime manifests, ELF headers, architecture selection, safe tool execution, authenticated gateway routing, SSE tool-call fragments, and Kaggle/Colab notebook Python syntax/safety guards. They do not replace an end-to-end run on the actual Kaggle GPU.

## License

MIT. See LICENSE.


## Safe model tool execution

- Tool execution is implemented by an explicit allowlist: get_weather and calculate. No model-generated shell command, arbitrary Python, filesystem operation, or arbitrary URL is executed.
- Tool arguments are parsed as JSON and checked against exact expected fields. The calculator uses a restricted Python AST visitor; function calls, names, attributes, indexing and oversized expressions are rejected.
- Weather requests use fixed HTTPS Open-Meteo geocoding and forecast endpoints, short timeouts, redirects disabled, and bounded city input. No user-supplied URL is fetched.
- POST /tools/execute is Bearer-key protected by the gateway, uses the same persistent per-IP SQLite token bucket, and has a two-request concurrency cap.
- The browser sends tools only when the user enables the opt-in setting. A single response is limited to three tool executions and three tool rounds. Tool output is passed back as data and is not trusted as instructions.
- Open-Meteo's free API terms restrict use to non-commercial projects and publish request quotas; this integration is intended for personal/non-commercial use.


## Local RAG API

The authenticated gateway exposes a local hybrid retrieval store:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | /rag/documents | List indexed documents |
| POST | /rag/documents | Index .txt, .md, .csv, .pdf, .docx, .xlsx, or bounded .zip uploads |
| POST | /rag/search | Hybrid vector + FTS5 retrieval |
| DELETE | /rag/documents/{document_id} | Remove a document and its chunks |

Document upload accepts either legacy text JSON `{"name":"notes.md","text":"..."}` or binary-safe JSON `{"name":"notes.pdf","content_base64":"..."}`; the web UI uses `content_base64` for all selected files. Binary uploads support .txt, .md, .csv, .pdf, .docx, and .xlsx (250 KB per file), plus .zip (1 MB compressed). ZIP members are indexed as separate documents. Search JSON is `{"query":"...","limit":5}`. The knowledge base is limited to 200 documents and 250 chunks per document. Search returns at most 8 passages. All RAG routes require the same Bearer API key as /v1.

The embedding model is the pinned `intfloat/multilingual-e5-small` ONNX snapshot (384 dimensions, 512-token limit). The first indexing/search operation downloads about 470 MB of ONNX weights and verifies the model and tokenizer SHA-256 values. Cache location defaults to `data/embedding-models`; set `RAG_MODEL_CACHE` to override. SQLite location defaults to `data/knowledge.sqlite3`; set `RAG_DB_PATH` to override.

The UI's knowledge-base toggle is off by default. Enable it in Settings to retrieve up to five passages for the latest user question. Retrieved excerpts are labeled as untrusted data and include document/chunk source labels.


## Frontend assets

The UI is split into same-origin assets: `index.html`, `style.css`, `app.js`, `api.js`, `sse-module.js`, and the CommonJS/browser-compatible `sse.js` parser. The authenticated gateway allowlists only these static assets. JavaScript modules are loaded with `type="module"`; there are no inline script blocks or inline style blocks. The page CSP uses `script-src 'self'` and `style-src 'self'`.


## GPU and inference monitoring API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | /monitoring | Combined GPU, system and llama.cpp metrics snapshot (JSON) |
| GET | /metrics | Raw Prometheus-compatible llama.cpp metrics |

Both endpoints require Bearer authentication and use the gateway rate limiter. The /monitoring snapshot includes all visible NVIDIA GPUs, utilization, memory, temperature, host RAM/disk, prompt/generation tokens per second, and active/deferred request gauges. If `nvidia-smi` or llama.cpp metrics are unavailable, the response reports that component as unavailable rather than failing the whole snapshot.


## Agent Skills

The gateway implements the open Agent Skills directory format: each installed skill is a folder containing `SKILL.md` with YAML frontmatter (`name` and `description` required), plus optional `scripts/`, `references/`, and `assets/` resources. Skills are imported from a public GitHub repository by repository, directory path, and ref. Use a commit SHA for reproducible imports; `main` tracks upstream changes.

Authenticated endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | /skills | List installed skills and enabled state |
| POST | /skills/import | Import one skill from GitHub: `{"repo":"anthropics/skills","path":"skills/pdf","ref":"main"}` |
| GET | /skills/activate?query=... | Return the most relevant enabled skill instructions |
| PATCH | /skills/{name} | Enable or disable a skill with `{"enabled":true}` |
| DELETE | /skills/{name} | Remove an installed skill |

The browser Settings panel manages imports, enable/disable, and removal. During generation, the gateway selects up to two enabled skills using weighted lexical matching against the latest user message: skill-name matches score highest, description matches next, and configured multilingual aliases provide additional recall. This is not semantic embedding search. Only their `SKILL.md` instructions and up to two relevant Markdown references are added to the system context (progressive disclosure). This is keyword matching, not semantic ranking.

**Security and capability boundary:** imported content is untrusted guidance. The prompt explicitly prevents it from overriding system/security rules. Imports are size-limited, path-checked, YAML-validated, and symbolic links are rejected. Scripts are stored as inert files and are never executed. A skill does not grant new tools or file-system permissions. The current chat supports text-oriented attachments and RAG; importing a PDF/DOCX/XLSX skill alone does not add binary document parsing or file generation. Those require separately implemented, sandboxed document tools. `allowed-tools` metadata is preserved by the file but does not grant execution rights.

Useful official repository paths:
- PDF: `anthropics/skills` + `skills/pdf`
- Word: `anthropics/skills` + `skills/docx`
- PowerPoint: `anthropics/skills` + `skills/pptx`
- Excel: `anthropics/skills` + `skills/xlsx`
- UI design: `anthropics/skills` + `skills/frontend-design`
- Browser testing: `anthropics/skills` + `skills/webapp-testing`
- Skill authoring: `anthropics/skills` + `skills/skill-creator`

Document skills in the Anthropic repository include per-skill `LICENSE.txt` files referenced by their frontmatter. The importer retains those files. Review each skill's license and dependencies before use; the repository notes that examples are educational and should be tested before critical use.


To update an installed skill, remove it in Settings and import it again. The importer intentionally refuses silent overwrites. Skills are stored under `data/skills` by default; set `SKILLS_DIR` before starting the gateway to use a persistent volume or mounted Drive folder.


## Tenant credentials and registry

Tenant mode can use either a static JSON map or the persistent SQLite credential registry. Configure only one mode.

### Persistent registry (recommended)

Set these environment variables before starting the gateway:

- `TENANT_CREDENTIAL_DB_PATH`: path to the SQLite database on private, persistent storage.
- `TENANT_CREDENTIAL_HMAC_KEY`: independent random secret of at least 32 characters. Keep it stable and back it up separately from the database.

Generate an HMAC key on a trusted machine:

    python -c "import secrets; print(secrets.token_urlsafe(48))"

Create a tenant credential:

    export TENANT_CREDENTIAL_DB_PATH=/secure/persistent/tenant_credentials.sqlite3
    export TENANT_CREDENTIAL_HMAC_KEY='your-long-random-hmac-secret'
    python scripts/manage_tenant_credentials.py add --tenant alpha --label laptop

The command displays the generated `api_key` once. Store it in the client's secret manager; the registry stores only a keyed HMAC-SHA256 digest. The `credential_id` is used for administrative operations.

To migrate an existing static map without changing client keys, configure `TENANT_API_KEYS_JSON`, `TENANT_CREDENTIAL_DB_PATH`, and `TENANT_CREDENTIAL_HMAC_KEY` in the local administration environment, then run:

    python scripts/manage_tenant_credentials.py import-env

This imports the existing keys as HMAC digests and prints credential IDs only; repeating the command is safe. After verifying the import, remove `TENANT_API_KEYS_JSON` from the gateway deployment and configure registry mode. Do not enable the static map and registry simultaneously.

List credentials without exposing API keys:

    python scripts/manage_tenant_credentials.py list
    python scripts/manage_tenant_credentials.py list --tenant alpha

Revoke a key immediately (the running gateway checks registry state on each protected request):

    python scripts/manage_tenant_credentials.py revoke CREDENTIAL_ID

View daily request counts recorded by the gateway:

    python scripts/manage_tenant_credentials.py usage
    python scripts/manage_tenant_credentials.py usage --tenant alpha --since 2026-12-01 --until 2026-12-31

Registry mode counts requests admitted by authentication and rate limiting, grouped by UTC day and service category (inference, tools, RAG, Skills). Records older than 365 days are pruned as new requests are recorded. These are request counts, not prompt/completion token counts or billing data.

View recent route outcome events (category, HTTP method, status code; no request body or client IP is stored):

    python scripts/manage_tenant_credentials.py audit
    python scripts/manage_tenant_credentials.py audit --tenant alpha --since 2026-12-01 --limit 100

Audit events older than 90 days and events beyond the latest 100,000 per tenant are pruned when new events are recorded. They cover authenticated requests admitted by rate limiting. Authentication failures and rate-limit denials are not included.

The management utility must run on the host with filesystem access to the registry and the HMAC key. It is not an HTTP endpoint. The registry database, WAL/SHM sidecars, and HMAC key are sensitive; protect backups and use persistent storage. A Kaggle session's local working directory is ephemeral unless saved and restored deliberately. Losing or changing the HMAC key invalidates all existing credentials.

### Static compatibility mode

For small deployments, `TENANT_API_KEYS_JSON` remains supported as a JSON object mapping bearer keys (at least 32 characters) to unique tenant IDs:

    {"<secret-key-for-alpha>":"alpha","<secret-key-for-beta>":"beta"}

Do not commit this value, place it in notebook output, or log it. Kaggle and Colab launchers can read it from a secret with the same name. Keep `LLAMA_API_KEY` configured separately: it remains the upstream llama-server credential and gateway rate-limit HMAC key, but is not accepted as a client credential in tenant mode.

Do not set `TENANT_API_KEYS_JSON` together with `TENANT_CREDENTIAL_DB_PATH`. Both tenant modes scope RAG document operations and Skills storage; existing RAG rows remain under the `legacy` tenant and are not automatically shared. Without either tenant mode, the existing single-operator shared-key mode remains active.


## SQLite backup and restore

Use the online SQLite backup API so committed WAL content is included consistently; do not copy only the main `.sqlite3` file while the gateway is running.

Create a private backup (destination must not already exist):

    python scripts/sqlite_backup.py backup data/knowledge.sqlite3 backups/knowledge.backup.sqlite3
    python scripts/sqlite_backup.py backup data/tenant_credentials.sqlite3 backups/tenant-credentials.backup.sqlite3

The utility verifies the copied database with `PRAGMA integrity_check` and writes the backup with mode `0600`. Back up `TENANT_CREDENTIAL_HMAC_KEY` separately in a secret manager; the credential database alone cannot authenticate existing keys.

On the first startup that migrates an existing pre-tenant RAG database, `RAGStore` also creates a verified automatic backup next to the database with a `.pre-tenant-migration-*.sqlite3` suffix. Keep that file private and copy it to independent backup storage; it is not a substitute for a scheduled backup policy.

To restore, stop the gateway and every process using the destination database first. Ensure no destination `-wal` or `-shm` sidecars remain, then run:

    python scripts/sqlite_backup.py restore backups/knowledge.backup.sqlite3 data/knowledge.sqlite3 --replace

Restore refuses to replace a destination while WAL/SHM sidecars exist. Keep backups private and periodically perform a restore test on a separate path before relying on them.
