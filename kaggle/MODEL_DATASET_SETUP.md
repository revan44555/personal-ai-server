# Create the model Dataset once

The model weights must not be committed to GitHub. Use a separate Kaggle Dataset.

## Selected baseline

- Model: `Qwen/Qwen2.5-Coder-7B-Instruct-GGUF`
- File: `qwen2.5-coder-7b-instruct-q4_k_m.gguf`
- Quantization: Q4_K_M
- Size: 4.68 GB
- SHA-256: `509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c`
- Runtime context target: 8,192 tokens

This is a conservative compatibility baseline, not a claim that it is the strongest coding model available.

## Kaggle UI steps

1. Open Kaggle Datasets and choose **New Dataset**.
2. Use the remote-file / URL import option if it is available in your account.
3. Add this direct model file URL:

   `https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct-GGUF/resolve/main/qwen2.5-coder-7b-instruct-q4_k_m.gguf`

4. Name the Dataset `personal-ai-models`.
5. Keep it private unless you deliberately want to redistribute the model and have checked its licence and Kaggle's sharing rules.
6. Attach it to the inference notebook as an input.
7. Confirm the file appears at:

   `/kaggle/input/personal-ai-models/qwen2.5-coder-7b-instruct-q4_k_m.gguf`

The SHA-256 above can be used to verify the downloaded file if you choose to run a one-time integrity check. The check reads the full 4.68 GB file and may take a few minutes.

If remote URL import is unavailable, download the file once through a Kaggle notebook with Internet enabled, save it under `/kaggle/working`, save a notebook version, and create a Dataset from that notebook's output. Do not repeat the download on every inference session.

## Why not GitHub?

Git is for source code, scripts, notebooks and small configuration files. A multi-gigabyte model file is a poor fit for normal Git history and GitHub repository limits. Kaggle Datasets support much larger data artifacts and can be attached directly to notebooks.
