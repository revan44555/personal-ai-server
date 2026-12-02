# Kaggle notebook workflow

This repository uses Kaggle as a manually operated, temporary GPU environment for personal ML inference experiments.

## Architecture

- GitHub: source code, scripts, notebook and configuration.
- Kaggle Dataset: persistent model weights.
- Kaggle Notebook: temporary GPU compute.
- llama.cpp: CUDA inference runtime with OpenAI-compatible local HTTP routes.
- Network binding: `127.0.0.1` only. No public tunnel or persistent hosting is configured.

## Setup

1. Create the private Kaggle Dataset described in [MODEL_DATASET_SETUP.md](MODEL_DATASET_SETUP.md).
2. Import `kaggle/personal-ai-server.ipynb` into Kaggle (or create a notebook and paste its cells).
3. Attach the model Dataset as an input.
4. Select a GPU accelerator and enable Internet for the first build.
5. Run the notebook cells in order.
6. Test the local endpoint using `/health` and `/v1/chat/completions`.
7. Stop the inference process and then stop the Kaggle session in the UI.

## Runtime notes

- The initial CUDA build takes additional time and is not persisted automatically between sessions.
- The model file persists in the Dataset; GPU memory and processes do not.
- Start with an 8K context and one parallel slot to reduce VRAM pressure.
- A single 7B Q4_K_M model is the initial target. Two T4 GPUs do not automatically act as one GPU; llama.cpp has explicit layer/tensor split modes, and tensor mode is experimental.
- The notebook is configured for loopback access only. It is not a remotely reachable API endpoint for an Android app or external project.

## Platform and security constraints

Kaggle documents GPU quotas and temporary notebook sessions. Its Terms describe personal, non-commercial use; the Acceptable Use Policy prohibits resource abuse and activity unrelated to ML data science. Do not use keep-alive tricks, session cycling, public tunnels, or public inference hosting to bypass those limits. If you need an API reachable from outside Kaggle, use a provider that explicitly permits temporary API serving.

Never commit Kaggle credentials, tunnel credentials, API keys, passwords, or model weights to GitHub. Keep model data in a private Kaggle Dataset unless redistribution is intentional and licensed.
