#!/usr/bin/env python3
"""Runtime conformance checks for the OpenAI-compatible llama-server API."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Iterable

import requests


class CompatibilityError(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CompatibilityError(message)


def validate_models(payload, model: str) -> None:
    require(isinstance(payload, dict) and payload.get("object") == "list",
            "GET /v1/models must return an OpenAI-style list object")
    data = payload.get("data")
    require(isinstance(data, list), "GET /v1/models is missing its data array")
    ids = [item.get("id") for item in data if isinstance(item, dict)]
    require(model in ids, f"Configured model alias missing from /v1/models: {ids}")


def validate_chat(payload, model: str) -> str:
    require(isinstance(payload, dict), "Chat Completions response must be a JSON object")
    require(payload.get("object") == "chat.completion", "Unexpected Chat Completions object type")
    require(isinstance(payload.get("id"), str) and payload["id"], "Completion id is missing")
    require(payload.get("model") == model, "Response model alias does not match request")
    choices = payload.get("choices")
    require(isinstance(choices, list) and choices, "Completion choices must be a non-empty array")
    choice = choices[0]
    require(isinstance(choice, dict) and choice.get("index") == 0, "First choice is malformed")
    message = choice.get("message")
    require(isinstance(message, dict) and message.get("role") == "assistant",
            "Completion message must have role='assistant'")
    content = message.get("content")
    require(isinstance(content, str) and content.strip(), "Assistant content is empty or not text")
    require(choice.get("finish_reason") in {"stop", "length", "tool_calls", "content_filter", "function_call"},
            "Completion finish_reason is missing or unrecognized")
    return content.strip()


def sse_data(lines: Iterable[str]):
    for raw in lines:
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        line = line.strip()
        if line.startswith("data:"):
            yield line[5:].strip()


def validate_stream(events: Iterable[str], model: str) -> str:
    pieces, saw_chunk, saw_done = [], False, False
    for data in events:
        if data == "[DONE]":
            saw_done = True
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError as exc:
            raise CompatibilityError("SSE data event is not valid JSON") from exc
        require(isinstance(chunk, dict) and chunk.get("object") == "chat.completion.chunk",
                "Unexpected SSE chunk object type")
        require(chunk.get("model") == model, "SSE model alias does not match request")
        choices = chunk.get("choices")
        require(isinstance(choices, list), "SSE chunk choices must be an array")
        saw_chunk = True
        for choice in choices:
            delta = choice.get("delta", {}) if isinstance(choice, dict) else {}
            if isinstance(delta, dict) and isinstance(delta.get("content"), str):
                pieces.append(delta["content"])
    require(saw_chunk, "No Chat Completions SSE chunks received")
    require(saw_done, "SSE stream did not end with data: [DONE]")
    content = "".join(pieces).strip()
    require(bool(content), "SSE stream contained no assistant text")
    return content


def run_checks(base_url: str, model: str, api_key: str = "", timeout: int = 240,
               streaming: bool = True, session=None) -> None:
    client = session or requests.Session()
    base_url = base_url.rstrip("/")
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    started = time.perf_counter()

    response = client.get(base_url + "/v1/models", headers=headers, timeout=15)
    require(response.status_code == 200, f"GET /v1/models returned HTTP {response.status_code}")
    validate_models(response.json(), model)
    print("[PASS] /v1/models: model alias and response envelope")

    if api_key:
        unauth = client.get(base_url + "/v1/models", timeout=15)
        require(unauth.status_code == 401,
                f"Unauthenticated /v1/models must return 401, got {unauth.status_code}")
        print("[PASS] Bearer auth: unauthenticated request rejected")

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": "Reply briefly to this greeting."},
        ],
        "temperature": 0.2, "top_p": 0.9, "max_tokens": 64, "stream": False,
    }
    response = client.post(base_url + "/v1/chat/completions", headers=headers,
                           json=body, timeout=timeout)
    require(response.status_code == 200,
            f"Non-streaming Chat Completions returned HTTP {response.status_code}")
    content = validate_chat(response.json(), model)
    print(f"[PASS] /v1/chat/completions stream=false: {content[:120]}")

    if streaming:
        body = {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with a short greeting."}],
            "temperature": 0.2, "max_tokens": 32, "stream": True,
        }
        stream_headers = dict(headers)
        stream_headers["Accept"] = "text/event-stream"
        response = client.post(base_url + "/v1/chat/completions", headers=stream_headers,
                               json=body, stream=True, timeout=(15, timeout))
        try:
            require(response.status_code == 200,
                    f"Streaming Chat Completions returned HTTP {response.status_code}")
            content = validate_stream(sse_data(response.iter_lines()), model)
        finally:
            response.close()
        print(f"[PASS] /v1/chat/completions stream=true (SSE): {content[:120]}")

    print(f"OpenAI-compatible API checks passed in {time.perf_counter() - started:.2f}s")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--model", required=True)
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--skip-streaming", action="store_true",
                        help="Skip SSE when the network route does not support streaming.")
    args = parser.parse_args(argv)
    try:
        run_checks(args.base_url, args.model, os.environ.get("OPENAI_COMPAT_API_KEY", ""),
                   args.timeout, not args.skip_streaming)
    except (requests.RequestException, ValueError, CompatibilityError) as exc:
        print(f"OpenAI-compatible API check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
