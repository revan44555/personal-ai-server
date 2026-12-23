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
