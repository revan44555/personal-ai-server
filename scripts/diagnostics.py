"""Notebook reports: tool calling, speed and memory, and how to connect a client.

Nothing here stops the server: a failed check is reported, not raised.
"""
from __future__ import annotations

import json

import requests

from monitoring import gpu_snapshot, system_snapshot

TOOL = {"type": "function", "function": {
    "name": "get_weather",
    "description": "Get the current weather for a city.",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                   "required": ["city"]},
}}


def read_tool_calls(lines) -> list[dict]:
    """Join the pieces of streamed (SSE) tool calls into {name, arguments}."""
    calls: dict[int, dict] = {}
    for line in lines:
        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
            continue
        data = json.loads(line[5:])
        if "error" in data:
            raise RuntimeError(str(data["error"].get("message", data["error"])))
        for choice in data.get("choices") or []:
            for part in choice.get("delta", {}).get("tool_calls") or []:
                call = calls.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
                if part.get("id"):
                    call["id"] += part["id"]
                function = part.get("function") or {}
                call["name"] += function.get("name") or ""
                call["arguments"] += function.get("arguments") or ""
    return [calls[index] for index in sorted(calls)]


def check_tool_calling(base_url: str, headers: dict, model: str, tool_choice: str = "auto",
                       timeout: float = 240) -> tuple[bool, str]:
    """Ask a question that needs a tool, then execute it through the gateway."""
    if not str(headers.get("Authorization", "")).startswith("Bearer "):
        return False, "tool execution requires LLAMA_API_KEY and the authenticated gateway"
    body = {"model": model, "stream": True, "temperature": 0, "max_tokens": 128,
            "tools": [TOOL], "tool_choice": tool_choice,
            "messages": [{"role": "user", "content": "What is the weather in Baku? Use the tool."}]}
    try:
        with requests.post(base_url + "/v1/chat/completions", headers=headers, json=body,
                           stream=True, timeout=timeout) as response:
            response.raise_for_status()
            response.encoding = "utf-8"
            calls = read_tool_calls(response.iter_lines(decode_unicode=True))
        if not calls:
            return False, "the model answered without calling the tool"
        if calls[0]["name"] != TOOL["function"]["name"]:
            return False, f"unknown tool name: {calls[0]['name']!r}"
        arguments = json.loads(calls[0]["arguments"])
        city = arguments.get("city") if isinstance(arguments, dict) else None
        if not isinstance(city, str) or not city.strip() or not calls[0]["id"]:
            return False, f"missing tool id or city argument: {calls[0]['arguments'][:200]!r}"
        executed = requests.post(
            base_url.rstrip("/") + "/tools/execute",
            headers=headers,
            json={
                "tool_call_id": calls[0]["id"],
                "name": calls[0]["name"],
                "arguments": calls[0]["arguments"],
            },
            timeout=30,
        )
        executed.raise_for_status()
        result = executed.json().get("result")
        if not isinstance(result, dict):
            return False, "tool executor returned an invalid result"
        return True, f"get_weather(city={city!r}) executed successfully"
    except (requests.RequestException, RuntimeError, ValueError, AttributeError) as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:200]}"


def measure_speed(base_url: str, headers: dict, model: str, timeout: float = 240) -> dict:
    """Tokens per second as measured by llama-server itself."""
    body = {"model": model, "stream": False, "temperature": 0.7, "max_tokens": 128,
            "messages": [{"role": "user", "content": "Write a short paragraph about the sea."}]}
    response = requests.post(base_url + "/v1/chat/completions", headers=headers, json=body,
                             timeout=timeout)
    response.raise_for_status()
    timings = response.json().get("timings") or {}
    return {"prompt": timings.get("prompt_per_second"),
            "generate": timings.get("predicted_per_second")}


def report(base_url: str, headers: dict, model: str, context: int, gpus: list | None = None) -> None:
    passed, detail = check_tool_calling(base_url, headers, model)
    print(f"Tool calling: {'OK' if passed else 'PROBLEM'} — {detail}")
    if not passed:
        print("  Chat still works; agent tools such as DeepSeek Harness may not.")
    try:
        speed = measure_speed(base_url, headers, model)
        shown = {key: f"{value:.1f}" if value else "?" for key, value in speed.items()}
        print(f"Speed: reading {shown['prompt']} tokens/s, writing {shown['generate']} tokens/s")
    except (requests.RequestException, ValueError) as exc:
        print("Speed: could not be measured:", str(exc)[:200])
    telemetry = gpu_snapshot()
    if telemetry["available"]:
        for gpu in telemetry["devices"]:
            print(
                f"GPU {gpu['index']} {gpu['name']}: "
                f"{gpu['utilization_gpu_percent']}% load, "
                f"{gpu['memory_free_mib']} MiB free VRAM, "
                f"{gpu['temperature_celsius']} °C"
            )
    else:
        print("GPU telemetry:", telemetry["error"])
        for gpu in gpus or []:
            print(f"GPU {gpu.get('index', '?')}: {gpu.get('memory_free_mib', '?')} MiB free")
    system = system_snapshot()
    if system["ram_total_mib"] is not None:
        print(f"RAM: {system['ram_used_mib']}/{system['ram_total_mib']} MiB")
    if system["disk_free_gib"] is not None:
        print(f"Disk free: {system['disk_free_gib']} GiB")
    print(f"Context in use: {context} tokens")


def connection_card(url: str, model: str, context: int, streaming: bool) -> str:
    """Everything a client needs. The API key is deliberately never printed."""
    rows = [
        ("Chat page", url),
        ("Base URL", url + "/v1"),
        ("API key", "your LLAMA_API_KEY secret"),
        ("Model", model),
        ("API protocol", "OpenAI Chat Completions"),
        ("Context window", str(context)),
        ("Max tokens", str(min(4096, context // 4))),
        ("Streaming", "yes" if streaming else "NO — use ngrok for DeepSeek Harness"),
    ]
    line = "-" * 60
    return "\n".join([line, *(f"{name:<15} {value}" for name, value in rows), line])
