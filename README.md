# Personal AI Server

A manually operated, temporary GPU inference experiment for personal coding and agent workflows.

## Goal

Use a free Kaggle GPU session for up to about one hour when needed, then stop it manually. GitHub stores source and configuration; a private Kaggle Dataset stores the model weights.

## Current status

**Implementation scaffold committed; not yet executed on Kaggle hardware.**

- [x] Public GitHub repository and safe starter structure
- [x] Select Gemma 4 E4B IT Q4_K_M as the first model candidate
- [x] Add Kaggle notebook, CUDA build script, local server launcher and smoke test
- [x] Document one-time model Dataset setup
- [ ] Create and attach the Kaggle model Dataset
- [ ] Run the notebook on a real Kaggle GPU and record performance
- [ ] Compare Gemma 4 with Qwen3.5-4B and other small coding models on identical project tasks
- [ ] Verify any future external API access method against Kaggle policy

## Architecture

- GitHub: source code, notebook, scripts and configuration
- Kaggle Dataset: persistent model weights
- Kaggle Notebook: temporary GPU runtime
- llama.cpp: CUDA inference with OpenAI-compatible local endpoints
- Server bind: `127.0.0.1` only; no public tunnel or always-on hosting

## Selected model candidate

**Gemma 4 E4B IT**, GGUF **Q4_K_M**, from [Xylolabs on Hugging Face](https://huggingface.co/Xylolabs/gemma-4-E4B-it-GGUF).

- File: `gemma-4-E4B-it-Q4_K_M.gguf`
- Reported file size: approximately 4.98 GB
- Initial context: 8,192 tokens
- Runtime: llama.cpp with CUDA and `--jinja`

This is the project's first candidate, not a proven final winner. The leaderboard result that motivated the choice is a small coding benchmark, not a direct test of our Kotlin/Java agent workflow. Real Kaggle execution and identical task-based comparisons are still required.

## Quick start

1. Follow [Kaggle model Dataset setup](kaggle/MODEL_DATASET_SETUP.md).
2. Import [the Kaggle notebook](kaggle/personal-ai-server.ipynb) into Kaggle.
3. Attach the model Dataset and enable a GPU accelerator.
4. Run notebook cells in order; first run compiles llama.cpp.
5. Run the smoke test and then stop the process and Kaggle session.

See [Kaggle workflow](kaggle/README.md) for constraints and troubleshooting.

## Important API limitation

The notebook binds the API to loopback only. This lets the notebook test OpenAI-compatible requests, but it does **not** make the endpoint reachable from an Android app or another machine. Kaggle is not being treated as a general-purpose public API host. External access requires a separate provider or a platform-approved private connection.

## Security

Never commit credentials, `.env` files, Kaggle API tokens, tunnel tokens, passwords, model weights or generated private keys. Keep the model Dataset private unless redistribution is intentional and its licence permits it.
