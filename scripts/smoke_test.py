#!/usr/bin/env python3
import os
import sys
import requests

base = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
model = os.environ.get("MODEL_NAME", "gemma-4-E4B-it")
try:
    health = requests.get(base + "/health", timeout=5)
    health.raise_for_status()
    response = requests.post(
        base + "/v1/chat/completions",
        json={
            "model": model,
            "messages": [
                {"role": "user", "content": "Return only a Kotlin function that adds two Int values."}
            ],
            "temperature": 0.1,
            "max_tokens": 100,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        timeout=240,
    )
    response.raise_for_status()
    print(response.json()["choices"][0]["message"]["content"])
except requests.RequestException as exc:
    print(f"Local API test failed: {exc}", file=sys.stderr)
    raise SystemExit(1)
