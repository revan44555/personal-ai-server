# Create the Gemma 4 model Dataset once

The model weights must not be committed to GitHub. Use a separate Kaggle Dataset.

## Selected model candidate

- Model: `google/gemma-4-E4B-it`
- GGUF repository: [Xylolabs/gemma-4-E4B-it-GGUF](https://huggingface.co/Xylolabs/gemma-4-E4B-it-GGUF)
- File: `gemma-4-E4B-it-Q4_K_M.gguf`
- Quantization: Q4_K_M
- Reported size: 4.98 GB
- Runtime context target: 8,192 tokens
- llama.cpp: use a current build with Gemma 4 support; the notebook builds the current upstream llama.cpp source.

The GGUF repository documents this file as compatible with llama.cpp and recommends llama.cpp release b12531 or later. The project build script compiles the current upstream source rather than pinning an older release. See the [Gemma 4 llama.cpp deployment guide](https://gemma.ai/deployment/llamacpp/).

## Kaggle UI steps

1. Open [Kaggle Datasets](https://www.kaggle.com/datasets) and choose **New Dataset**.
2. Download `gemma-4-E4B-it-Q4_K_M.gguf` from the Hugging Face repository linked above.
3. Create a Dataset named exactly `personal-ai-models`.
4. Upload the GGUF file without renaming it.
5. Keep the Dataset private unless you deliberately want to redistribute the model and have checked its licence and Kaggle's sharing rules.
6. Attach it to the inference notebook as an input.
7. Confirm the file appears at:

   `/kaggle/input/personal-ai-models/gemma-4-E4B-it-Q4_K_M.gguf`

Do not upload the model to GitHub. The GGUF file is several gigabytes and belongs in the Kaggle Dataset.

## Runtime notes

- Start with one NVIDIA T4 16 GB GPU, 8K context and one parallel slot.
- The Q4_K_M model file is approximately 4.98 GB; runtime also needs memory for the KV cache, CUDA buffers and compute graph.
- If model loading fails with an out-of-memory error, do not assume the model is unsupported. First inspect the log and reduce context to 4096; if necessary allow partial CPU offload by lowering `--n-gpu-layers`.
- `--jinja` is enabled in the launcher because Gemma 4 uses its own chat template and tool-call formatting.
- This repository has not yet been executed on Kaggle hardware. Record actual load time, VRAM use, tokens/sec and task quality after the first run.

## Model integrity

After downloading, you can record a local checksum with:

```bash
sha256sum gemma-4-E4B-it-Q4_K_M.gguf
```

Compare it with the checksum published by the exact Hugging Face repository revision you downloaded. Do not use a checksum copied from a different quantizer or repository.
