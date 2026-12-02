# Google Colab workflow

This is the primary workflow after moving away from Kaggle phone verification.

## What it does

- Uses a temporary Google Colab GPU runtime (T4 when actually allocated).
- Mounts Google Drive and stores the GGUF model persistently at:
  `MyDrive/personal-ai-server/models/gemma-4/gemma-4-E4B-it-Q4_K_M.gguf`
- Copies the model to Colab local disk for inference.
- Builds llama.cpp with CUDA architecture 75 (NVIDIA T4).
- Starts an OpenAI-compatible llama-server bound to `127.0.0.1` only.
- Installs Aider and runs it in the cloned GitHub repository against the local model.

## Start

1. Open [colab-launcher.ipynb](colab-launcher.ipynb) in Google Colab.
2. Select Runtime → Change runtime type → T4 GPU, save, then run cells from top to bottom.
3. The diagnostics cell checks `nvidia-smi` and `nvcc`. PyTorch's `torch.cuda.is_available()` is informational only; a CPU-only PyTorch build can report False even when llama.cpp can use CUDA.
4. Authorize Google Drive when prompted.
5. The first run downloads the ~4.98 GB GGUF into Drive; later runs reuse it.
6. Wait for the CUDA build, API health check and Kotlin smoke test.
7. Submit coding tasks to Aider. Review the Git diff before committing or pushing.
8. Stop the inference process and disconnect the Colab runtime when finished.

## CUDA diagnosis

- `nvidia-smi` fails: the runtime has no visible NVIDIA GPU/driver. Reconnect after selecting GPU; do not reinstall PyTorch first.
- `nvidia-smi` works but `nvcc` is missing: the NVIDIA driver is visible but the CUDA compiler/toolkit is not. The CUDA build cannot proceed until the runtime image exposes a compatible toolkit.
- Both work but PyTorch says CUDA False: likely a CPU-only or mismatched PyTorch install. This alone does not prevent the C++ llama.cpp CUDA backend from compiling.
- Both work and CMake fails: preserve the full CMake error and inspect CUDA compiler / toolkit compatibility.

## Constraints

The endpoint is local to the notebook VM and is not exposed through a public tunnel. This workflow is for interactive notebook use, not an always-on remote API service. Colab GPU availability and session duration are dynamic and not guaranteed.

## Model

- Repository: [Xylolabs/gemma-4-E4B-it-GGUF](https://huggingface.co/Xylolabs/gemma-4-E4B-it-GGUF)
- File: `gemma-4-E4B-it-Q4_K_M.gguf`
- Quantization: Q4_K_M
- Initial context: 8192
- llama.cpp: current upstream build with Gemma 4 support and `--jinja`

