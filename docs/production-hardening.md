# Production hardening changes

This branch applies the first production-hardening pass.

## Fixed

- `LlamaServer.stop()` now isolates failures in individual shutdown hooks. A tunnel cleanup failure no longer prevents the inference process from being terminated.
- Process termination, API-key file removal, and log closure now run in a cleanup-safe sequence. The stop method is guarded by a re-entrant lock and remains safe to call more than once.
- Removed the preconfigured third-party Worker URL from `model-config.json`. Worker registration is now opt-in only when an operator explicitly adds a trusted `worker_url` and configures `TUNNEL_UPDATE_SECRET`.

## Security notes

- Do not configure `worker_url` unless you control the endpoint and have verified its TLS/domain ownership.
- A bearer registration secret should be scoped to this one operation, rotated periodically, and never reused as the public API key.
- This pass does not add a public reverse-proxy rate limiter or multi-user identity layer. The public API remains a single shared-key service and should not be treated as a multi-tenant production deployment.

## Validation

The new regression test simulates a shutdown hook raising an exception and asserts that the child process is still stopped, the API-key file is removed, and the log handle is closed. The repository CI workflow runs the full unittest suite.

GPU inference and external tunnel behavior still require an integration run on the target Kaggle/Colab runtime.
