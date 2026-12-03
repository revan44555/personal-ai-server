# Gemma 4 API Server

A minimal Google Colab GPU runtime that loads Gemma 4 and serves an OpenAI-compatible HTTP inference API.

**Scope:** model runtime + API only. No coding agent, APK analyzer, application parser, or additional analysis pipeline.

## Architecture

- **Google Colab:** temporary GPU runtime (NVIDIA T4 when allocated)
- **Google Drive:** persistent Gemma GGUF weights and compiled llama.cpp runtime files
- **llama.cpp:** CUDA inference server
- **API:** OpenAI-compatible HTTP endpoints on `127.0.0.1:8000`

## Verified setup

- Model: Gemma 4 E4B IT, GGUF Q4_K_M
- Model file: `gemma-4-E4B-it-Q4_K_M.gguf`
- Observed file size in this setup: approximately 4.64 GiB
- GPU: NVIDIA Tesla T4, 16 GiB VRAM
- llama.cpp: `1.1.0-dev`, commit `45b8962`
- CUDA architecture: 75
- Initial context: 4,096 tokens
- API health, model listing and a non-empty Chat Completions response were verified in the Colab runtime

## Quick start

1. Open [the Colab launcher](https://colab.research.google.com/github/revan44555/personal-ai-server/blob/main/colab/colab-launcher.ipynb).
2. Select **Runtime → Change runtime type → T4 GPU**, save, and run the notebook from top to bottom.
3. Authorize Google Drive.
4. The launcher restores the compiled llama.cpp runtime from Drive when all required files are present. It builds the runtime for T4 only if the backup is missing or incomplete.
5. The model is reused from Drive and copied to local Colab storage.
6. llama.cpp starts Gemma 4 with a 4,096-token context and one parallel slot.
7. The notebook waits for the health endpoint and sends a real Chat Completions request.

## API

Base URL inside the Colab runtime:

```text
http://127.0.0.1:8000
```

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Server health |
| GET | `/v1/models` | Available model |
| POST | `/v1/chat/completions` | Chat inference |

Example:

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gemma-4-E4B-it",
    "messages": [{"role": "user", "content": "Salam"}],
    "temperature": 0.2,
    "max_tokens": 256
  }'
```

The API follows the OpenAI Chat Completions request/response format, so clients that support a configurable OpenAI-compatible base URL can use it.

## Important network limitation

The server binds to `127.0.0.1`. It is accessible only to processes running inside the same Colab runtime. A remote Android app, IDE, or another computer cannot connect directly to this loopback address.

Colab runtimes are temporary and can disconnect or be reclaimed. This repository does not create a public tunnel or claim to provide an always-on public API. If an externally reachable, stable API is required, deploy the same model server on a hosting provider that explicitly supports API serving.

## Persistent Drive layout

```text
MyDrive/personal-ai-server/
├── bin/
└── models/
    └── gemma-4/
        └── gemma-4-E4B-it-Q4_K_M.gguf
```

The `bin/` directory stores the executable and shared libraries required by llama.cpp. The notebook copies these files to Colab local storage before starting the server; it does not execute binaries directly from Drive.

## Runtime constraints

- Colab GPU allocation and session duration are not guaranteed.
- Model weights and compiled runtime files persist in Drive; the running process and local Colab files do not.
- The initial 4K context is a conservative starting point for a 16 GiB T4.
- The notebook disables Gemma's reasoning mode for direct responses.
- No credentials, model weights, or compiled binaries are committed to GitHub.

## Model source

[Xylolabs/Gemma 4 E4B IT GGUF](https://huggingface.co/Xylolabs/gemma-4-E4B-it-GGUF)
