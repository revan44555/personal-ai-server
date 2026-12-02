# Personal AI Server

A manually operated, free-tier GPU inference and coding-agent workspace for Kotlin/Java development.

## Current primary workflow: Google Colab

Kaggle was explored first, but the project now uses Google Colab because Kaggle phone verification blocked setup. The Colab runtime is temporary; Google Drive stores the model persistently.

- GitHub: source, scripts, notebooks and agent rules
- Google Drive: persistent Gemma 4 GGUF model
- Google Colab: temporary GPU runtime (T4 when available)
- llama.cpp: CUDA inference and OpenAI-compatible local API
- Aider: coding agent running inside the same notebook runtime
- API binding: `127.0.0.1` only; no public tunnel or always-on hosting

## Repository status

- [x] Public GitHub repository and safe starter structure
- [x] Select Gemma 4 E4B IT Q4_K_M as the first model candidate
- [x] Existing Kaggle workflow preserved as a legacy experiment
- [x] Add Google Colab launcher notebook
- [x] Add T4 CUDA build script and Colab setup documentation
- [x] Add Kotlin and Java agent rules
- [ ] Run Colab diagnostics and confirm actual GPU allocation
- [ ] Build llama.cpp successfully on a real Colab T4
- [ ] Download model to Drive and verify inference
- [ ] Run Aider on a real Kotlin/Java repository and evaluate edits/tests
- [ ] Record performance: model load time, VRAM, tokens/sec and task success

## Quick start

1. Open [Colab launcher](https://colab.research.google.com/github/revan44555/personal-ai-server/blob/main/colab/colab-launcher.ipynb).
2. Select **Runtime → Change runtime type → T4 GPU**, save, and run notebook cells in order.
3. The first diagnostics cell checks `nvidia-smi` and `nvcc`. PyTorch CUDA status is informational; PyTorch can be CPU-only even when the C++ CUDA runtime is available.
4. Authorize Google Drive. The notebook downloads the model to `MyDrive/personal-ai-server/models/gemma-4/` once and reuses it in later sessions.
5. The notebook copies the model to local Colab storage, builds llama.cpp for CUDA architecture 75 (T4), starts the local API, and runs a Kotlin smoke test.
6. Install/use Aider in the same runtime. Review `git diff` before committing or pushing any changes.
7. Stop the server and disconnect the Colab runtime when finished.

See [Colab workflow](colab/README.md) for diagnosis and details.

## Selected model candidate

**Gemma 4 E4B IT**, GGUF **Q4_K_M**, from [Xylolabs on Hugging Face](https://huggingface.co/Xylolabs/gemma-4-E4B-it-GGUF).

- File: `gemma-4-E4B-it-Q4_K_M.gguf`
- Reported file size: approximately 4.98 GB
- Initial context: 8,192 tokens
- Runtime: current llama.cpp with CUDA and `--jinja`

This is the first candidate, not a proven final winner. Real Colab execution and task-based Kotlin/Java comparisons are still required.

## Important platform limitation

Colab GPU access and session duration are dynamic and not guaranteed. The notebook binds the model API to loopback only and uses it from Aider in the same runtime. It does **not** expose a public API endpoint for an Android app, IDE on another machine, or continuous remote service. Do not use tunnels or keep-alive workarounds to bypass platform limits.

## Legacy Kaggle workflow

The original Kaggle experiment remains under [`kaggle/`](kaggle/README.md) for reference. It is not the current primary setup.

## Security

Never commit credentials, `.env` files, GitHub tokens, tunnel tokens, passwords, private keys or model weights. The model is stored in Google Drive, not GitHub. Keep agent work scoped to the intended project and inspect diffs before accepting changes.
