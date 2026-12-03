# Personal AI Server

A manually operated, free-tier GPU inference and coding-agent workspace for Kotlin/Java development.

## Current primary workflow: Google Colab + persistent Google Drive artifacts

The project uses Google Colab for temporary GPU compute and Google Drive for persistent model and compiled llama.cpp artifacts.

- **GitHub:** source code, scripts, notebook and agent rules
- **Google Drive:** Gemma 4 GGUF model and the verified llama.cpp `build/bin` output
- **Google Colab:** temporary GPU runtime (NVIDIA T4 when allocated)
- **llama.cpp:** CUDA inference and OpenAI-compatible local API
- **Aider:** coding agent running in the same notebook runtime
- **Network binding:** `127.0.0.1` only; no public tunnel or always-on hosting

## Current verified state

- [x] Repository and Colab launcher are in GitHub
- [x] Gemma 4 E4B IT Q4_K_M model is stored in Google Drive
- [x] NVIDIA T4 / CUDA 13.0 runtime was detected
- [x] llama.cpp CUDA build completed for architecture 75
- [x] Built `llama-server` reports version `1.1.0-dev`, commit `45b8962`
- [x] The complete `build/bin` output was copied to Drive: 23 top-level files, approximately 0.31 GiB
- [x] The Drive copy contains the server and required llama.cpp / CUDA shared libraries
- [x] The saved binary's `--version` command was verified after setting `LD_LIBRARY_PATH`
- [x] Model file was found in Drive and copied to Colab local storage
- [x] Colab `/health`, `/v1/models` and OpenAI-compatible Chat Completions verified
- [x] Aider 0.86.2 connected to Gemma 4 and completed a one-file Kotlin edit
- [ ] Validate Kotlin/Java compilation, project tests and multi-file edits
- [ ] Record performance: load time, VRAM, tokens/sec and task success

The compiled artifacts are **not** committed to GitHub. They are kept in Drive under `MyDrive/personal-ai-server/bin/`.

## Quick start

1. Open [the Colab launcher](https://colab.research.google.com/github/revan44555/personal-ai-server/blob/main/colab/colab-launcher.ipynb).
2. Select **Runtime → Change runtime type → T4 GPU**, save, then run notebook cells in order.
3. The diagnostics cell checks `nvidia-smi`. The CUDA compiler (`nvcc`) is checked only if the Drive binary backup is incomplete and a rebuild is required. A T4 is not guaranteed by Colab.
4. Authorize Google Drive when prompted.
5. The notebook checks `MyDrive/personal-ai-server/bin/`. If the saved binary set is complete, it restores those files into `/content/llama.cpp/build/bin/` and **skips the long CUDA compilation**.
6. If the Drive binary set is missing or incomplete, the notebook builds llama.cpp for CUDA architecture 75 (T4) and copies the resulting `build/bin` files back to Drive for the next session.
7. The notebook reuses the model at `MyDrive/personal-ai-server/models/gemma-4/gemma-4-E4B-it-Q4_K_M.gguf`, copies it to local Colab storage, starts the local API with a conservative 4,096-token context, disables Gemma's thinking mode for direct responses, and runs an API smoke test that rejects empty completions.
8. Install Aider in its isolated Python 3.12 environment, select the target files, and run a focused coding task. The notebook disables Aider auto-commits and dirty-file commits.
9. If a Gradle/Maven Wrapper exists, the notebook offers to run the project test task. Review `git diff` (or the backup for a non-Git folder) before committing or pushing.
10. Stop the server and disconnect the Colab runtime when finished.

See [the Colab workflow guide](colab/README.md) for restore behavior, build fallback and troubleshooting.

## Selected model

**Gemma 4 E4B IT**, GGUF **Q4_K_M**, from [Xylolabs on Hugging Face](https://huggingface.co/Xylolabs/gemma-4-E4B-it-GGUF).

- File: `gemma-4-E4B-it-Q4_K_M.gguf`
- Observed size in this setup: approximately 4.64 GiB
- Initial context in the launcher: 4,096 tokens
- Runtime: llama.cpp with CUDA and `--jinja`

This is the current working candidate. Colab API inference and a one-file Kotlin edit through Aider 0.86.2 have been verified. Compilation, project tests and multi-file agent quality remain to be benchmarked.

## Persistent paths

| Artifact | Google Drive path |
|---|---|
| llama.cpp executable and shared libraries | `MyDrive/personal-ai-server/bin/` |
| Gemma 4 model | `MyDrive/personal-ai-server/models/gemma-4/gemma-4-E4B-it-Q4_K_M.gguf` |

The launcher restores Drive's `bin/` contents to `/content/llama.cpp/build/bin/`. This is intentional: the binary is run from Colab local storage, and `LD_LIBRARY_PATH` is set to that local directory so the shared libraries can be found.

The Drive copy is a **runtime artifact backup**, not a full resumable CMake build directory. It avoids recompiling when the saved executable and required libraries are intact, but it does not preserve CMake's intermediate object files or compiler cache.

## Platform limitations

Colab GPU access and session duration are dynamic and not guaranteed. The model and compiled runtime artifacts persist in Drive, but the Colab process, local files and running server do not survive a runtime reset. The notebook binds the model API to loopback only and uses it from Aider in the same runtime. It does **not** expose a public API endpoint for an Android app, IDE on another machine, or continuous remote service. Do not use tunnels or keep-alive workarounds to bypass platform limits.

## Legacy Kaggle workflow

The original Kaggle experiment remains under [`kaggle/`](kaggle/README.md) for reference. It is not the current primary setup.

## Security

Never commit credentials, `.env` files, GitHub tokens, tunnel tokens, passwords, private keys or model weights. The model and compiled binaries are stored in Google Drive, not GitHub. Keep agent work scoped to the intended project and inspect diffs before accepting changes.
