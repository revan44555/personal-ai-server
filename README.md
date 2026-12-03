# Gemma 4 API Server

A Google Colab GPU runtime that loads Gemma 4 and serves an OpenAI-compatible HTTP inference API through llama.cpp.

**Scope:** model runtime and API only. No coding agent, APK analyzer, or application pipeline.

## Architecture

- **Google Colab:** temporary GPU runtime (NVIDIA T4 in the verified setup)
- **Google Drive:** Gemma GGUF weights and a per-GPU-architecture llama.cpp runtime backup
- **llama.cpp:** CUDA `llama-server`, built from a pinned commit
- **API:** OpenAI-compatible endpoints on `127.0.0.1:8000`

## Verified setup

- Model: `gemma-4-E4B-it-Q4_K_M.gguf` (about 4.64 GiB)
- GPU: NVIDIA Tesla T4, 16 GiB, CUDA architecture 75
- llama.cpp: commit `45b8962622cd60fd84454822e4ceb8744eb6a875`
- Context: 4,096 tokens, one parallel slot
- Health, model listing and a non-empty Chat Completions response were verified in the Colab runtime.

## Quick start

1. Open `colab/colab-launcher.ipynb` in Colab.
2. Select **Runtime → Change runtime type → T4 GPU**, save, and run all cells in order.
3. Authorize Google Drive.
4. The notebook checks out the revision in `config/model-config.json`, restores a valid runtime backup or builds one, verifies the model, and starts and smoke-tests the server.

## Configuration

All versions and paths live in `config/model-config.json`. The notebook and build script read from it; nothing is duplicated.

| Field | Meaning |
| --- | --- |
| `repo_ref` | Commit SHA of this repository to run. Set this to a SHA (see below). |
| `llama_cpp_commit` | Full llama.cpp commit SHA to build. |
| `hf_repo_id`, `hf_revision`, `model_file` | Model source. Set `hf_revision` to a commit SHA of the Hugging Face repo. |
| `expected_sha256` | SHA-256 of the GGUF file. Empty means trust-on-first-use (see below). |
| `min_model_bytes` | Minimum plausible model size; smaller files are rejected. |
| `context_length`, `port`, `model_name` | Server settings. |
| `drive_root` | Drive folder for the backup and model. |

### Pinning (required before relying on the setup)

The shipped `repo_ref` is `main` and `hf_revision` is `main`. Both are moving targets. Before depending on this setup:

1. Commit your changes and copy the commit SHA into `repo_ref`.
2. On the Hugging Face model page, copy the commit SHA of the file revision you tested into `hf_revision`.
3. Download the file once, compute its SHA-256 (the notebook prints it), and put it in `expected_sha256`.

Until step 3 is done, the notebook records the first hash it sees in `<model>.sha256` on Drive and refuses to continue if a later file differs. To change the model deliberately, delete that sidecar file.

## API

Base URL inside the runtime: `http://127.0.0.1:8000`

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/health` | Server health (never requires a key) |
| GET | `/v1/models` | Available model |
| POST | `/v1/chat/completions` | Chat inference |

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $LLAMA_API_KEY" \
  -d '{"model": "gemma-4-E4B-it", "messages": [{"role": "user", "content": "Hello"}], "max_tokens": 256}'
```

Omit the `Authorization` header when no `LLAMA_API_KEY` is set.

## Security

- The server binds to `127.0.0.1` and is reachable only from processes inside the same Colab runtime.
- Optional: set `LLAMA_API_KEY` (for example via Colab secrets). The notebook passes it to the server as `--api-key` and to the smoke test. Set it before running the server cell.
- No credentials, model weights or compiled binaries are committed to this repository.
- Do not expose this server through a tunnel without a key. This repository does not create a tunnel.

## Drive layout

```text
MyDrive/personal-ai-server/
├── bin/
│   └── sm75/                  # one directory per GPU architecture
│       ├── llama-server
│       ├── lib*.so*
│       └── build-info.json    # written last; records commit, arch, CUDA version
└── models/
    └── gemma-4/
        ├── gemma-4-E4B-it-Q4_K_M.gguf
        └── gemma-4-E4B-it-Q4_K_M.gguf.sha256
```

The notebook uses `bin/sm<arch>/` when it has every required file and a `build-info.json` matching the GPU and config. Otherwise, on a T4, it uses the flat `bin/` backup if all required files are present. If neither works, it rebuilds into `bin/sm<arch>/` when `nvcc` is available.

**Existing backups:** the older flat layout (binaries directly in `MyDrive/personal-ai-server/bin/`) is still used for T4 (sm_75). The notebook uses it without rebuilding, provided every required file is present. Nothing needs to be moved. A build for another GPU is stored in `bin/sm<arch>/`.

## Runtime constraints

- Colab GPU allocation and session length are not guaranteed.
- Drive keeps the model and runtime files, not the running server.
- Colab is intended for interactive and development use. Running a server on it continuously may conflict with Google's Colab terms. A stable API needs a hosting provider that supports API serving.

## Tests

Run locally (no GPU required):

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

The tests cover backup validation, model verification, config loading, and the smoke test against a mock server.

## License

MIT. See `LICENSE`.
