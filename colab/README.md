# Colab notebook

`colab-launcher.ipynb` is the only entry point. It reads its settings from `config/model-config.json`, so change values there rather than in the notebook.

Cells, in order:

0. Check out `repo_ref`, install `requirements.txt`, load the config.
1. GPU diagnostics. Detects the compute capability and selects `bin/sm<arch>` on Drive.
2. Mount Drive and set paths.
3. Restore a runtime backup without rebuilding when one is usable: `bin/sm<arch>/` with a matching `build-info.json`, or the existing flat `bin/` backup on a T4. Otherwise build with `scripts/build_llama_cpp_colab.sh` (needs `nvcc`).
4. Verify the model (pinned hash, or trust-on-first-use sidecar) and copy it to local disk.
5. Start `llama-server` on `127.0.0.1` with optional `LLAMA_API_KEY`.
6. Run `scripts/smoke_test.py`.

Limitations: GPU allocation and session length depend on Colab. Drive preserves the model and runtime backup, not the running server.
