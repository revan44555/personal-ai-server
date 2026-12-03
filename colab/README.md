# Google Colab workflow

This is the primary workflow. Google Colab provides temporary GPU compute; Google Drive persists the model and the verified llama.cpp runtime files between sessions.

## Persistent Drive layout

```text
MyDrive/personal-ai-server/
├── bin/                                      # llama-server + required shared libraries
└── models/
    └── gemma-4/
        └── gemma-4-E4B-it-Q4_K_M.gguf
```

The current saved `bin/` backup contains 23 top-level files and is approximately 0.31 GiB. It includes `llama-server`, llama.cpp shared libraries and the CUDA backend library. It is not a complete CMake build tree.

## Start

1. Open [colab-launcher.ipynb](colab-launcher.ipynb) in Google Colab.
2. Select **Runtime → Change runtime type → T4 GPU**, save, then run cells from top to bottom.
3. The diagnostics cell checks `nvidia-smi`. The CUDA compiler (`nvcc`) is checked only if the Drive binary backup is incomplete and a rebuild is required. A T4 is not guaranteed.
4. Authorize Google Drive when prompted.
5. The launcher validates the required executable and shared libraries in Drive's `bin/` folder, restores them locally, checks `--version`, and runs `ldd` to detect missing shared libraries.
6. If the binary set is complete, it copies the files to `/content/llama.cpp/build/bin/`, sets `LD_LIBRARY_PATH` to that local directory and skips compilation.
7. If the binary set is absent or incomplete, the launcher runs `scripts/build_llama_cpp_colab.sh`. That script builds llama.cpp for T4 (CUDA architecture 75) and copies the completed `build/bin` output to Drive.
8. The model is reused from Drive and copied to `/content/models/gemma-4/` for inference.
9. The server starts on `127.0.0.1:8000` with `--ctx-size 4096`, `--n-gpu-layers 99`, `--parallel 1`, `--jinja` and `--reasoning off`.
10. The notebook waits for `/health`, sends a non-empty Chat Completions smoke test, then installs Aider in an isolated Python 3.12 environment using uv. This avoids mixing Aider's dependencies with Colab's Python 3.13 runtime.
11. Select the target project (Git URL, ZIP or existing folder), enter a focused task, and optionally list the relevant source files. Aider uses the repository map for Git checkouts; for non-Git folders, at least one explicit file path is required.
12. Aider runs with the tested `whole` edit format, auto-commits disabled and dirty-file commits disabled. For non-Git folders, selected existing files are backed up before editing.
13. If a Gradle or Maven Wrapper is detected, the notebook asks before running the project's test task. It does not install a global Kotlin compiler or replace the project's build-tool version.
14. Review the Git diff (or compare against the backup for a non-Git folder) before making your own commit or push.

## Aider and model configuration

- Aider is pinned to `0.86.2`, the version used for the successful Gemma 4 one-file Kotlin edit test.
- The installer uses uv and Python 3.12 in an isolated tool environment; the notebook adds the executable directory to `PATH`.
- Model metadata is in `config/aider-model-metadata.json`: 4,096 context tokens, 3,072 input tokens and 1,024 output tokens.
- The tested initial edit format is `whole`. It worked for the small Kotlin edit validated so far, but returns complete files and can be inefficient or hit output limits on large files. Large-file and multi-file tasks still require benchmarking.
- Aider's repository map summarizes tracked symbols; it does not replace explicitly adding the files that need editing. Keep the file list focused to avoid overwhelming the 4K context window.

## Why restore to local Colab storage?

Do not execute the binary directly from Drive. The launcher copies the saved files into `/content/llama.cpp/build/bin/` and sets:

```bash
LD_LIBRARY_PATH=/content/llama.cpp/build/bin:$LD_LIBRARY_PATH
```

This ensures the dynamic linker can find the matching `libllama`, `libggml`, server implementation and CUDA shared libraries next to the restored executable. The runtime is launched from local storage rather than depending on Drive's FUSE mount for executable loading.

## CUDA diagnosis

- `nvidia-smi` fails: the runtime has no visible NVIDIA GPU/driver. Recheck Runtime → Change runtime type → T4 GPU and reconnect.
- `nvidia-smi` works but `nvcc` is missing: the NVIDIA driver is visible but the CUDA compiler/toolkit is not. The CUDA build cannot proceed until the runtime image exposes a compatible toolkit.
- Both work but PyTorch says CUDA False: this may be a CPU-only or mismatched PyTorch install. It does not by itself prevent the C++ llama.cpp CUDA backend from compiling.
- The restored binary reports a missing `.so`: verify the Drive `bin/` backup is complete and that the notebook set `LD_LIBRARY_PATH` to the local `build/bin` directory.
- The CUDA build fails: preserve the full CMake output and inspect CUDA compiler/toolkit compatibility.

## Build details

- GPU used in the verified build: NVIDIA Tesla T4, 16 GiB VRAM
- CUDA toolkit reported by the runtime: 13.0
- CMake options: `-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=75 -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_SERVER=ON`
- Build parallelism: `-j2`
- Verified executable version: `1.1.0-dev`, commit `45b8962`, GNU 13.3.0

## Model

- Repository: [Xylolabs/gemma-4-E4B-it-GGUF](https://huggingface.co/Xylolabs/gemma-4-E4B-it-GGUF)
- File: `gemma-4-E4B-it-Q4_K_M.gguf`
- Observed file size: approximately 4.64 GiB
- Local Colab path: `/content/models/gemma-4/gemma-4-E4B-it-Q4_K_M.gguf`
- Initial context: 4,096 tokens (conservative starting point for a 16 GiB T4)

## Constraints

Colab GPU availability and session duration are dynamic and not guaranteed. The Drive backup avoids repeating the long compile when it is intact, but it does not preserve a live process or CMake checkpoint. The endpoint is local to the notebook VM and is not exposed through a public tunnel. This is for interactive notebook use, not an always-on remote API service.
