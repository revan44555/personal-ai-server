# Kaggle notebook workflow

This folder contains the Kaggle-side setup for the temporary GPU inference experiment.

## Planned workflow

1. Keep source code and notebook configuration in this GitHub repository.
2. Store the model weights in a Kaggle Dataset; do not commit model files to Git.
3. Attach that Dataset to a Kaggle Notebook with a GPU accelerator.
4. Start the inference process only during a manual session.
5. Stop the notebook session when finished.

## Important constraints

- A Kaggle Notebook is an interactive compute environment, not a guaranteed always-on API host.
- Do not assume that a public tunnel or persistent API endpoint is permitted or reliable. Confirm current Kaggle rules before enabling network access or exposing a service.
- Never put Kaggle API tokens, tunnel tokens, passwords, or private API keys in this repository or notebook source.
- GPU memory and the running process are temporary; the Dataset is the persistent model storage.
- Two T4 GPUs do not automatically behave like one 32 GB GPU. Multi-GPU model splitting requires explicit runtime support.

The exact model, build flags, notebook and API access method will be added after the model and platform constraints are verified.
