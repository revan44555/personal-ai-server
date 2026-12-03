#!/usr/bin/env python3
"""Smoke-test the local llama.cpp OpenAI-compatible Gemma API."""
import os
import sys

import requests

base = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
model = os.environ.get("MODEL_NAME", "gemma-4-E4B-it")

try:
    health = requests.get(base + "/health", timeout=5)
    health.raise_for_status()

    models = requests.get(base + "/v1/models", timeout=10)
    models.raise_for_status()

    response = requests.post(
        base + "/v1/chat/completions",
        headers={"Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "user", "content": "Reply with exactly: GEMMA_API_OK"}
            ],
            "temperature": 0.1,
            "max_tokens": 64,
            "stream": False,
        },
        timeout=240,
    )
    response.raise_for_status()
    data = response.json()
    choices = data.get("choices") or []
    content = choices[0].get("message", {}).get("content") if choices else None

    if not isinstance(content, str) or not content.strip():
        raise RuntimeError(f"API returned an empty completion: {data}")

    print("Health: OK")
    print("Models: OK")
    print("Chat Completions: OK")
    print("Model response:", content.strip())
except (requests.RequestException, ValueError, RuntimeError, KeyError) as exc:
    print(f"Gemma API smoke test failed: {exc}", file=sys.stderr)
    raise SystemExit(1)
