#!/usr/bin/env python3
import os
import sys
import requests

base = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
try:
    health = requests.get(base + "/health", timeout=5)
    health.raise_for_status()
    response = requests.post(
        base + "/v1/chat/completions",
        json={
            "model": os.environ.get("MODEL_NAME", "qwen2.5-coder-7b-instruct"),
            "messages": [
                {"role": "user", "content": "Return only the Kotlin expression for the sum of two Int values."}
            ],
            "temperature": 0.1,
            "max_tokens": 80,
        },
        timeout=180,
    )
    response.raise_for_status()
    print(response.json()["choices"][0]["message"]["content"])
except requests.RequestException as exc:
    print(f"Local API test failed: {exc}", file=sys.stderr)
    raise SystemExit(1)
