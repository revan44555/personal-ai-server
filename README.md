# Gemma 4 API Server

A reproducible local OpenAI-compatible inference API for Gemma 4 E4B IT, powered by llama.cpp. The repository provides separate launchers for Kaggle and Google Colab.

**Scope:** model runtime, API and a small chat page. No coding agent, APK analyzer, or application pipeline.

## Chat page

Open the server address in a browser (`http://127.0.0.1:8000`, or the tunnel URL). `web/index.html` is a single file with no dependencies: saved conversations, system prompt, temperature and length settings, copy, regenerate, stop and Markdown export. Enter `LLAMA_API_KEY` once under **Ayarlar**; it is kept for the browser tab unless you choose to remember it. Conversations are stored in that browser only. Pick a role (general, translator, code helper, summarizer) above the input, and use **+** to attach text files (16,000 characters in total). When the 8,192-token context fills up, the oldest exchanges are left out of the request.

The page itself loads without a key; every `/v1/` request still needs it.

## Supported launchers

- **Kaggle:** kaggle/kaggle-launcher.ipynb — preferred for repeatable GPU sessions. Prefers attached Kaggle Input Datasets for model/runtime artifacts, then falls back to Google Drive and Hugging Face; uses /kaggle/working for writable staging.
- **Colab:** colab/colab-launcher.ipynb — uses Google Drive for persistent model/runtime backups.

## Baseline model and runtime

- Model: gemma-4-E4B-it-Q4_K_M.gguf (about 4.98 GB decimal / 4.64 GiB)
- Model source: Xylolabs/gemma-4-E4B-it-GGUF
- Baseline context: 8,192 tokens (lower `context_length` to 4096 if the server runs out of GPU memory); one parallel slot
- llama.cpp: full commit SHA in config/model-config.json
- API bind: 127.0.0.1:8000

The Q4_K_M quant is a quality/size compromise. Do not assume a higher context, larger batch, or multi-GPU split is faster: benchmark on the actual Kaggle GPU before changing the baseline.

## Kaggle quick start

1. Open kaggle/kaggle-launcher.ipynb in Kaggle.
2. In Notebook Settings, select a GPU and enable Internet.
3. Run all cells in order.
4. After the first successful run, use **Save Version** with outputs enabled. Attach the saved output as an Input Dataset in later sessions.
5. The launcher verifies model SHA-256 and GGUF magic, resolves and records the Hugging Face revision, validates runtime ELF files and hashes, checks dynamic library dependencies, and reuses a compatible CUDA runtime Dataset when available.

The first run can take longer because it downloads the model and compiles llama.cpp. On later runs, attach the model/runtime Dataset as Input; the launcher checks Kaggle Input before Google Drive, avoiding a repeated multi-GiB Drive restore. Kaggle sessions are ephemeral; the 55-minute service TTL starts only after the API becomes healthy. Stopping the server does not stop the Kaggle session: use **Stop Session** in Kaggle when finished.

### Kaggle artifact layout

Save these output directories as a Kaggle Dataset. If you chose the model from an existing Kaggle Input Dataset, keep that original model Dataset attached on later runs; model-cache then stores the writable hash manifest and source metadata rather than a duplicate of the 5 GB model:

- /kaggle/working/model-cache/ — model cache, SHA-256 manifest and resolved source revision metadata.
- /kaggle/working/llama-runtime/ — llama-server, shared libraries and build-info.json.

Runtime artifacts are accepted only when the manifest matches the exact llama.cpp commit, includes the current GPU compute capability, and validates the hashes of all required runtime files.

### Google Drive runtime restore

For runtime archives, the Kaggle launcher probes Google Drive byte-range support before starting parallel transfer. When supported, it downloads 8 MiB ranges with at most four concurrent connections. Every response must be HTTP 206 with the exact requested `Content-Range` and byte count; the assembled archive is checked against Drive's MD5 metadata before it can be extracted. If Drive ignores Range requests, the launcher automatically uses the sequential downloader. Transient range failures are retried with bounded backoff; if the parallel transfer still fails, all partial ranges are discarded and the complete archive is retried sequentially. Failed or incomplete downloads remain temporary and are never promoted as a usable cache. The extracted runtime still passes the existing llama.cpp/CUDA compatibility, ELF and per-file SHA-256 checks.

## Configuration

All shared model and build settings live in config/model-config.json.

| Field | Meaning |
| --- | --- |
| model_name, model_file | API alias and exact GGUF filename |
| hf_repo_id, hf_revision | Hugging Face repository and requested revision |
| expected_sha256 | Optional pinned 64-character SHA-256; recommended for immutable deployments |
| min_model_bytes | Rejects implausibly small or truncated model files |
| context_length, port | llama-server context and local API port |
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

### Temporary Kaggle HTTPS access

After the Kaggle launcher completes its API smoke test, run the **Cloudflare Quick Tunnel** cell (section 6). `TUNNEL_UPDATE_SECRET` is optional and only used to register the URL with the Worker in `worker_url`. Before starting it, create a Kaggle Notebook Secret named `LLAMA_API_KEY`; the tunnel cell refuses to start without it and verifies `/v1/models` through the generated HTTPS URL using that key. The key is never printed or passed to the `cloudflared` process.

The launcher downloads a pinned release of the official Cloudflare `cloudflared` binary, verifies its SHA-256 (`scripts/tunnel.py`) and starts a temporary Quick Tunnel to `http://127.0.0.1:8000`. The generated `https://*.trycloudflare.com` hostname changes between sessions and works only while the Kaggle session and tunnel process remain active. The existing 55-minute API TTL also shuts down the tunnel. Quick Tunnels are for development/testing, not production; anyone who knows the URL can reach the public edge, so keep API authentication enabled and do not publish the URL or API key. Quick Tunnels do not support Server-Sent Events (SSE) and have a 200 in-flight request limit; use non-streaming chat requests (`stream: false`) for this temporary route. See [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/).

## CUDA build

The build script requires a full llama.cpp commit SHA, CUDA Toolkit compiler, CMake, Git and the CUDA driver link stub. It disables GGML_NATIVE and builds for the detected/selected CUDA architecture list rather than relying on one device's native code generation. It writes build-info.json last and includes SHA-256 hashes for the required runtime files.

See docs/kaggle-cuda-build.md for the Kaggle artifact workflow.

## Tests

Run locally without a GPU:

    pip install -r requirements.txt
    python -m unittest discover -s tests -v

Tests validate config parsing, GGUF magic and hashes, runtime manifests, ELF headers, architecture selection, and Kaggle notebook Python syntax/safety guards. They do not replace an end-to-end run on the actual Kaggle GPU.

## License

MIT. See LICENSE.
