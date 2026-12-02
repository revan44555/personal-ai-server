# Personal AI Server

A manually operated, temporary GPU inference experiment for personal coding and agent workflows.

## Goal

Use a free Kaggle GPU session for up to about one hour when needed, then stop it manually. GitHub stores source and configuration; a private Kaggle Dataset stores the model weights.

## Current status

**Implementation scaffold committed; not yet executed on Kaggle hardware.**

- [x] Public GitHub repository and safe starter structure
- [x] Select a conservative GGUF coding-model baseline
- [x] Add Kaggle notebook, CUDA build script, local server launcher and smoke test
- [x] Document one-time model Dataset setup
- [ ] Create and attach the Kaggle model Dataset
- [ ] Run the notebook on a real Kaggle GPU and record performance
- [ ] Verify any future external API access method against Kaggle policy

## Architecture

- GitHub: source code, notebook, scripts and configuration
- Kaggle Dataset: persistent model weights
- Kaggle Notebook: temporary GPU runtime
- llama.cpp: CUDA inference with OpenAI-compatible local endpoints
- Server bind: `127.0.0.1` only; no public tunnel or always-on hosting

## Baseline model

Qwen2.5-Coder-7B-Instruct GGUF, Q4_K_M, approximately 4.7 GB, with an initial 8K context. It is a compatibility-first baseline, not a claim that it is the best coding model in December 2026. Newer models should be benchmarked before final selection.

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
