#!/usr/bin/env bash
set -euo pipefail

# This notebook is intended to run one llama-server process.
# The bracket expression prevents pkill from matching its own command line.
pkill -TERM -f '[l]lama-server' 2>/dev/null || true
echo "Stop signal sent. Confirm the Kaggle session is stopped in the UI."
