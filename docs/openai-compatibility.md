# OpenAI-compatible Chat Completions

The project uses the `llama-server` binary built from the exact llama.cpp commit in `config/model-config.json`. The binary implements the OpenAI-compatible HTTP API; this repository deliberately does not add a second proxy or reimplement chat serialization.

## Base URL and authentication

- Kaggle-local SDK base URL: `http://127.0.0.1:8000/v1`
- Public SDK base URL: `https://<current-quick-tunnel-host>/v1` (temporary; changes between sessions)
- Authentication: `Authorization: Bearer <LLAMA_API_KEY>` when `LLAMA_API_KEY` is configured in Kaggle Secrets.
- Model id: `gemma-4-E4B-it` (the configured `model_name` / server alias).

Use the `/v1` suffix as the SDK `base_url`; do not append `/chat/completions` yourself when using the OpenAI SDK.

## Python SDK example

```python
from openai import OpenAI

client = OpenAI(
    base_url="https://<current-quick-tunnel-host>/v1",
    api_key="<LLAMA_API_KEY>",
)

response = client.chat.completions.create(
    model="gemma-4-E4B-it",
    messages=[
        {"role": "system", "content": "You are a concise assistant."},
        {"role": "user", "content": "Salam. Necəsən?"},
    ],
    temperature=0.2,
    max_tokens=128,
    stream=False,
)
print(response.choices[0].message.content)
```

Install the official client with `pip install openai`. Only the `base_url` and API key differ from a standard OpenAI client configuration.

## Runtime-tested compatibility contract

The Kaggle smoke test invokes `scripts/openai_compat_check.py` against the actual loaded model. It verifies:

1. `GET /v1/models` returns an OpenAI-style model list containing the configured alias.
2. If an API key is configured, an unauthenticated model-list request is rejected with HTTP 401.
3. `POST /v1/chat/completions` accepts system/user messages and common sampling parameters (`temperature`, `top_p`, `max_tokens`) with `stream: false`, and returns a `chat.completion` envelope with an assistant message and recognized finish reason.
4. `POST /v1/chat/completions` with `stream: true` emits parseable Server-Sent Events, `chat.completion.chunk` objects, assistant text deltas and the `[DONE]` terminator.

These are conformance checks for the pinned binary and configured Gemma model. They are not a claim that every OpenAI API feature or request parameter is supported.

## Streaming and Cloudflare Quick Tunnel

The local Kaggle server is checked for SSE streaming before the tunnel starts. The project's Cloudflare Quick Tunnel path does not support SSE; therefore use `stream=False` through the public Quick Tunnel. A future deployment using a transport that preserves SSE can use `stream=True`.

## Not guaranteed by this project

The current smoke test does not certify tool/function calling, constrained JSON output, image/audio input, embeddings, the newer Responses API, logprobs, multiple choices (`n > 1`), or all OpenAI-specific request fields. llama.cpp exposes additional capabilities, but model chat-template support and the exact pinned llama.cpp revision affect behavior. Add a targeted integration test before advertising any of these as supported.

## Run the checks manually

```bash
OPENAI_COMPAT_API_KEY="$LLAMA_API_KEY" \
python scripts/openai_compat_check.py \
  --base-url http://127.0.0.1:8000 \
  --model gemma-4-E4B-it
```

For a public route known not to support SSE, add `--skip-streaming`. Do not put API keys directly in command-line arguments or commit them to the repository.
