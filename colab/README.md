# Google Colab Gemma 4 API

This notebook has one responsibility: load Gemma 4 on a Colab GPU and serve its inference API. It does not install or run Aider, APK analysis tools, or other application services.

## Start

1. Open [colab-launcher.ipynb](colab-launcher.ipynb) in Google Colab.
2. Select **Runtime → Change runtime type → T4 GPU**, save, and run all cells in order.
3. Authorize Google Drive.
4. The notebook restores the llama.cpp executable and shared libraries from Drive if the backup is complete. Otherwise, it checks for `nvcc` and builds llama.cpp for T4 (CUDA architecture 75).
5. It reuses the Gemma GGUF file in Drive and copies it to local Colab storage.
6. It starts the API server and verifies a real non-empty Chat Completions response.

## API endpoints

Base URL: `http://127.0.0.1:8000`

- `GET /health`
- `GET /v1/models`
- `POST /v1/chat/completions`

Example body:

```json
{
  "model": "gemma-4-E4B-it",
  "messages": [{"role": "user", "content": "Salam"}],
  "temperature": 0.2,
  "max_tokens": 256
}
```

Use an OpenAI-compatible client with base URL `http://127.0.0.1:8000/v1` from a process running inside the same Colab runtime.

## Network and availability

The server intentionally binds to `127.0.0.1`. It is not reachable directly from an external Android app, another computer, or a remote server. Colab sessions are temporary and do not provide a stable always-on API address. This notebook does not create a public tunnel.

## Drive storage

```text
MyDrive/personal-ai-server/
├── bin/
└── models/
    └── gemma-4/
        └── gemma-4-E4B-it-Q4_K_M.gguf
```

The binary backup contains the llama.cpp server and its shared libraries. The notebook restores it to `/content/llama.cpp/build/bin/` and sets `LD_LIBRARY_PATH` to that local directory before launching the server.

## Verified runtime details

- GPU: NVIDIA Tesla T4, 16 GiB VRAM
- CUDA architecture: 75
- CUDA toolkit observed in the verified runtime: 13.0
- llama.cpp version: `1.1.0-dev`, commit `45b8962`
- CMake: `-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=75 -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_SERVER=ON`
- Build parallelism: `-j2`
- Model: `gemma-4-E4B-it-Q4_K_M.gguf`
- Context size: 4,096 tokens
- Parallel slots: 1

## Limitations

GPU availability and session duration depend on Colab. Drive preserves the model and compiled runtime, not the running server. If the Drive binary backup is incomplete and `nvcc` is unavailable, the fallback build cannot run in that session.
