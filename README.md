# Personal AI Server

A manually operated, temporary GPU inference environment for personal coding and agent workflows.

## Goal

Run an open-weight coding model on free cloud GPU compute when needed (target: up to about one hour per day), then stop the session. The repository holds code and configuration; model weights belong in a separate Kaggle Dataset.

## Current status

**Scaffold only — not ready to serve requests yet.**

- [x] Public GitHub repository created
- [x] Safe starter structure and secret exclusions
- [ ] Select and benchmark a suitable coding model
- [ ] Create a Kaggle Dataset for the model weights
- [ ] Build and test the GPU inference runtime in Kaggle
- [ ] Verify current Kaggle rules before attempting any network/API exposure
- [ ] Add a manual start/stop workflow and test it end to end

## Repository layout

- `kaggle/` — Kaggle notebook workflow and setup notes
- `config/` — example model configuration
- `scripts/` — session helper scripts (to be added after runtime selection)
- `requirements.txt` — lightweight Python dependencies only

## Security

Never commit credentials, `.env` files, Kaggle API tokens, tunnel tokens, passwords, or model weights. The `.gitignore` file excludes common secret and model-file patterns. Rotate any credential immediately if it is accidentally committed.

## Important

Kaggle GPU sessions are temporary. This project does not assume that Kaggle provides a permanent hosting service or permits public API tunneling. Network exposure will only be configured after checking the current platform rules and choosing a compliant access method.
