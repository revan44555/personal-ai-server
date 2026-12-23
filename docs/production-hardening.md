# Production hardening changes

## Implemented

- LlamaServer.stop() isolates failures in individual shutdown hooks and still terminates the inference process, removes the API-key file, and closes its log.
- Public Kaggle tunnel traffic now passes through scripts/gateway.py; the tunnel no longer targets llama-server directly.
- The gateway exposes only the web UI assets, /health, and /v1/*; internal llama-server endpoints such as /completion, /props, /slots, and /metrics are denied. The gateway requires the same Bearer API key as the model server for every /v1/* request. The backend independently validates the key as a second layer.
- A bounded per-client token bucket limits API traffic to 20 requests per 60 seconds by default. It returns HTTP 429 with Retry-After.
- Request bodies are capped at 2 MiB (HTTP 413); active upstream requests are capped at two (HTTP 429 with a short retry hint).
- The gateway forwards upstream response chunks as they arrive, preserving SSE/chat streaming. It does not buffer complete model responses in memory.
- The gateway binds to loopback and is started only when LLAMA_API_KEY is configured. Colab's loopback-only mode remains unchanged.
- Tunnel-injected client addresses are used only when the immediate connection is loopback; Cloudflare's CF-Connecting-IP and ngrok's last X-Forwarded-For hop are parsed as IP addresses. The in-memory limiter is bounded to 4,096 client buckets.

## Security and deployment notes

- The public service is still a single shared API-key deployment, not a multi-user identity system.
- Rate-limit state is in memory and resets when the notebook restarts. It is not distributed across multiple gateway processes.
- A tunnel provider or any intermediary must preserve streaming responses. Cloudflare Quick Tunnel may still have streaming limitations; ngrok is the preferred option for streaming.
- The /health route is intentionally public for basic availability checks; model API routes require authentication.
- For sustained production traffic, place a maintained reverse proxy/API gateway with centralized rate-limit storage and provider-level WAF controls in front of the service. Do not expose the llama-server port directly.

## Validation

Automated tests cover token-bucket refill and bounded memory, missing/wrong/valid API keys, unauthenticated health checks, oversized bodies, rate-limit responses, and chunk-by-chunk streaming. Kaggle notebook code cells are syntax-checked by CI.

A real Kaggle GPU and public-tunnel integration run is still required to validate provider-specific client-IP headers and end-to-end streaming.


## Runtime cache authenticity

- Runtime build-info.json is authenticated with HMAC-SHA256; its key is supplied only through Kaggle/Colab Secrets and never stored with the Drive archive.
- The signed metadata contains an issue time and a 90-day expiry. Missing, invalid, wrong-key, tampered, future-dated, or expired signatures are rejected.
- The runtime manifest signature authenticates the per-file SHA-256 list, CUDA architectures, CUDA version and pinned llama.cpp commit.
- Google Drive SHA-256 metadata is checked in addition to the existing size and MD5 checks when the API supplies it. Drive checksums detect transfer corruption; the out-of-band HMAC key establishes authenticity.
- Without RUNTIME_MANIFEST_HMAC_KEY, cached runtime restore and upload are disabled. Freshly built runtimes remain usable for the current session.
- HMAC is symmetric: both Kaggle and Colab need the same secret. A compromised notebook runtime that can read this secret can create valid signatures; this mechanism protects against cache/Drive modification by parties who do not possess the secret, not against a compromised runtime or secret store.

- The 90-day expiry bounds replay of old signed caches; there is no remote monotonic high-water mark, so a previously valid cache could be replayed until it expires. The cache still has to match the pinned source commit, CUDA target and authenticated file hashes.


## Safe model tool execution

- Tool execution is implemented by an explicit allowlist: get_weather and calculate. No model-generated shell command, arbitrary Python, filesystem operation, or arbitrary URL is executed.
- Tool arguments are parsed as JSON and checked against exact expected fields. The calculator uses a restricted Python AST visitor; function calls, names, attributes, indexing and oversized expressions are rejected.
- Weather requests use fixed HTTPS Open-Meteo geocoding and forecast endpoints, short timeouts, redirects disabled, and bounded city input. No user-supplied URL is fetched.
- POST /tools/execute is Bearer-key protected by the gateway, uses the same per-IP rate limiter, and has a two-request concurrency cap.
- The browser sends tools only when the user enables the opt-in setting. A single response is limited to three tool executions and three tool rounds. Tool output is passed back as data and is not trusted as instructions.
- Open-Meteo's free API terms restrict use to non-commercial projects and publish request quotas; this integration is intended for personal/non-commercial use.


## Retrieval-augmented generation

- Local documents are stored in SQLite. Dense embeddings use a pinned multilingual E5-small ONNX model; both model and tokenizer files are SHA-256 checked before the embedding runtime is loaded.
- Query and passage inputs use the E5-specific `query:` and `passage:` prefixes. Chunks are bounded to 1,200 characters with overlap; upload, document-count, chunk-count, and retrieval-result limits are enforced.
- Search fuses cosine-similarity vector ranking with SQLite FTS5/BM25 ranking using reciprocal-rank fusion. This hybrid strategy retains exact-term matching while adding multilingual semantic retrieval.
- Only .txt, .md and .csv are accepted in this first version. File names are reduced to basenames; document text is never written to arbitrary filesystem paths. SQL statements are parameterized.
- All /rag routes require Bearer authentication and share the gateway's per-IP rate limiter and request-size cap. Embedding and database work run off the event loop.
- Retrieved passages are bounded, labeled with source names/chunk numbers, and explicitly treated as untrusted reference data. This does not eliminate indirect prompt injection; the model may still follow hostile instructions inside a retrieved document. The current tool allowlist and server-side argument validation remain independent security boundaries.
- The local database defaults to data/knowledge.sqlite3; operators should set RAG_DB_PATH to a persistent, access-controlled location if knowledge must survive notebook sessions. The embedding cache defaults to data/embedding-models and can be overridden with RAG_MODEL_CACHE.


## Frontend isolation

- Browser code is separated into app.js, api.js, sse-module.js and CSS assets; the entry point uses native JavaScript modules.
- The page no longer contains inline JavaScript or CSS. Content Security Policy restricts scripts and styles to same-origin assets (`script-src 'self'; style-src 'self'`) and the gateway allowlists only the required frontend files.
- Textarea resizing uses the rows attribute rather than mutating inline styles, allowing the stricter style policy.
- Frontend tests run Node syntax checks on every module and assert that inline scripts/styles are absent.


## GPU and inference telemetry

- llama-server starts with its Prometheus-compatible `--metrics` endpoint enabled. The authenticated gateway exposes raw `GET /metrics` and a combined `GET /monitoring` JSON snapshot.
- GPU telemetry uses bounded `nvidia-smi` queries for every visible GPU: utilization, VRAM total/used/free and temperature. The command has a five-second timeout and degrades to an unavailable status when the driver tool is absent.
- Host telemetry reads RAM from `/proc/meminfo` and free disk space from the runtime filesystem.
- llama.cpp counters/gauges include prompt and generation throughput, active/deferred requests and context high-watermark. Metrics are snapshots; counters reset when the server restarts.
- Monitoring endpoints require Bearer auth and share the gateway rate limiter. The gateway does not expose llama-server's internal metrics endpoint directly to unauthenticated tunnel traffic.


## Browser credential handling

The chat UI keeps the gateway API key in page memory only and removes legacy `pa_key` values from both Web Storage areas at startup. It does not persist the key across reloads. This reduces exposure from unattended browser profiles and persistent storage, but does not protect the key from malicious same-origin JavaScript while the page is open. The public deployment still uses a shared bearer credential; it is intended for a trusted personal workspace, not multi-user identity or tenant isolation. For multi-user deployment, add individual server-side identities, short-lived scoped sessions in Secure/HttpOnly/SameSite cookies, CSRF protection where applicable, and per-user authorization before exposing the service to untrusted users.

## Frontend accessibility and usability

The chat UI includes a keyboard-visible focus outline, a mobile navigation backdrop, a welcome/quick-prompt state, a recent-chat list, and an automatically refreshed monitoring panel while it is open. These are implementation improvements, not a claim of WCAG conformance. Verify color contrast, keyboard navigation, screen-reader announcements, zoom/reflow and touch target dimensions with automated and manual browser testing against WCAG 2.2 AA.
