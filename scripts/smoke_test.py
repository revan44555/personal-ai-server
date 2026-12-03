#!/usr/bin/env python3
"""Smoke-test the local llama.cpp OpenAI-compatible API. Exits 0 on success, 1 on failure."""
import os
import sys

import requests

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
MODEL = os.environ.get("MODEL_NAME", "gemma-4-E4B-it")
API_KEY = os.environ.get("LLAMA_API_KEY", "")


def headers():
    h = {"Content-Type": "application/json"}
    if API_KEY:
        h["Authorization"] = f"Bearer {API_KEY}"
    return h


def fail(message):
    print(f"Smoke test failed: {message}", file=sys.stderr)
    sys.exit(1)


def main():
    try:
        requests.get(BASE + "/health", timeout=5).raise_for_status()
        print("Health: OK")

        models = requests.get(BASE + "/v1/models", headers=headers(), timeout=10)
        models.raise_for_status()
        ids = [m.get("id") for m in models.json().get("data", [])]
        if not ids:
            fail("/v1/models returned no models")
        print("Models: OK", ids)

        response = requests.post(
            BASE + "/v1/chat/completions",
            headers=headers(),
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": "Reply with one short word."}],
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
            fail(f"empty completion: {data}")
        print("Chat Completions: OK")
        print("Model response:", content.strip())
    except requests.RequestException as exc:
        fail(str(exc))
    except (ValueError, KeyError, IndexError, AttributeError, TypeError) as exc:
        fail(f"unexpected response shape: {exc}")


if __name__ == "__main__":
    main()
