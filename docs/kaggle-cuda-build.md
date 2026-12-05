# Kaggle CUDA runtime and artifact workflow

## Recommended workflow

1. Enable Internet and select a Kaggle GPU.
2. Run kaggle/kaggle-launcher.ipynb.
3. On the first run, the notebook resolves the Hugging Face model revision, downloads the configured GGUF, verifies its magic and SHA-256, and builds llama.cpp from the exact commit in config/model-config.json.
4. Save the notebook version with outputs. Attach the model Dataset and saved model-cache/ and llama-runtime/ outputs as Kaggle Input Datasets on later sessions. The launcher prefers compatible Kaggle Input artifacts before attempting Google Drive restore. If the model was selected from an existing Kaggle Input Dataset, keep that original model Dataset attached too; model-cache/ then contains its writable SHA-256 manifest and source metadata, not a duplicate 5 GB model copy.

## Runtime acceptance criteria

A runtime Dataset must contain the llama-server executable and shared libraries, plus build-info.json. The manifest records:

- exact llama.cpp commit;
- one or more CUDA compute capabilities;
- CUDA Toolkit version;
- SHA-256 for every required executable/library.

The notebook rejects a runtime if any required file is absent, not ELF, lacks a matching SHA-256, targets a different compute capability, or was built from another llama.cpp commit. It copies accepted artifacts into a clean staging directory, restores the server execute bit after copying from the read-only Dataset, and activates the copy transactionally; stale files from a previous build are not merged.

## Build behavior

scripts/build_llama_cpp_colab.sh is shared by Colab and Kaggle. It requires a full 40-character llama.cpp commit SHA and CUDA Toolkit compiler. It:

- detects all visible NVIDIA compute capabilities;
- builds a non-native CUDA binary for the architecture list;
- deletes the old CMake build directory to prevent stale cache reuse;
- checks llama-server --version and dynamic library resolution;
- writes a manifest with SHA-256 hashes after the copy completes.

The script requires a CUDA driver link stub under the Toolkit installation. It fails with a diagnostic rather than disabling CUDA VMM or silently linking an unverified library.

## Model integrity and download

The Kaggle launcher uses hf_hub_download, not a manually deleted .part file or a hard-coded Google Drive file ID. Hugging Face Hub manages partial-download cache/resume behavior. The resolved model commit is recorded in model-source.json. The model's complete SHA-256 is computed before inference. For a read-only Kaggle Input model, the trust-on-first-use sidecar is stored under writable /kaggle/working/model-cache/.

For immutable reproducibility, set hf_revision to a full Hugging Face commit SHA and expected_sha256 to the independently verified 64-character digest.

## GPU and performance

The notebook preserves all visible CUDA devices and compiles for the unique compute capabilities detected by nvidia-smi. It checks aggregate free VRAM before requesting full GPU offload. The baseline remains context 4,096, parallelism 1, batch 512 and microbatch 128. Treat these as conservative starting values, not measured optimums.

Benchmark context 4,096 vs 8,192, batch/microbatch combinations, and single-/multi-GPU behavior on the actual Kaggle accelerator. Record prompt tokens/s, generation tokens/s, peak VRAM, startup time and OOM behavior. Do not increase context or batch solely from theoretical estimates.

## Session lifecycle

The service TTL is 55 minutes and starts only after /health succeeds. Startup uses a monotonic 180-second deadline. Failed startup terminates the child process and prints the tail of its log. The watchdog stops only llama-server; Kaggle's notebook/GPU session must be stopped separately through the Kaggle UI.

## Validation boundary

Unit tests run without a GPU and verify logic and notebook syntax. A successful GitHub commit does not prove that a Kaggle GPU image has the expected CUDA compiler, driver stub, shared libraries, available disk/VRAM or compatible hardware. The final integration check must run on the target Kaggle accelerator.


## Google Drive persistent cache

The current Kaggle launcher optionally uses Google Drive API v3 when the three OAuth values are configured as Kaggle Secrets. Kaggle Input Datasets are checked first for both model and runtime artifacts. Google Drive is the second-level fallback and stores verified model/source/SHA-256 metadata plus a tar archive of the validated CUDA runtime. A Drive restore is attempted only when a compatible Kaggle Input artifact is not attached. If Drive is unavailable or a cache is missing/incompatible, Hugging Face download and/or a local CUDA build remain the final fallback.

See [google-drive-cache-setup.md](google-drive-cache-setup.md) for OAuth and Kaggle Secrets setup. The NVIDIA host driver library is never cached. Google Drive upload uses resumable chunks and prints progress.
