import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import openai_compat_check as compat  # noqa: E402


class OpenAICompatibilityTests(unittest.TestCase):
    def test_models_payload_contains_expected_alias(self):
        compat.validate_models({"object": "list", "data": [{"id": "gemma"}]}, "gemma")

    def test_models_payload_rejects_wrong_alias(self):
        with self.assertRaises(compat.CompatibilityError):
            compat.validate_models({"object": "list", "data": [{"id": "other"}]}, "gemma")

    def test_chat_payload_returns_assistant_text(self):
        payload = {
            "id": "chatcmpl-test", "object": "chat.completion", "model": "gemma",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Hello"},
                         "finish_reason": "stop"}],
        }
        self.assertEqual(compat.validate_chat(payload, "gemma"), "Hello")

    def test_chat_payload_rejects_empty_assistant_text(self):
        payload = {
            "id": "chatcmpl-test", "object": "chat.completion", "model": "gemma",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": " "},
                         "finish_reason": "stop"}],
        }
        with self.assertRaises(compat.CompatibilityError):
            compat.validate_chat(payload, "gemma")

    def test_sse_parser_collects_delta_and_requires_done(self):
        events = [
            ": keepalive",
            "data: " + json.dumps({"object": "chat.completion.chunk", "model": "gemma",
                                   "choices": [{"index": 0, "delta": {"role": "assistant"}}]}),
            "data: " + json.dumps({"object": "chat.completion.chunk", "model": "gemma",
                                   "choices": [{"index": 0, "delta": {"content": "Hello"}}]}),
            "data: [DONE]",
        ]
        self.assertEqual(compat.validate_stream(compat.sse_data(events), "gemma"), "Hello")

    def test_sse_parser_rejects_missing_done(self):
        events = ["data: " + json.dumps({"object": "chat.completion.chunk", "model": "gemma",
                                         "choices": [{"index": 0, "delta": {"content": "Hi"}}]})]
        with self.assertRaises(compat.CompatibilityError):
            compat.validate_stream(compat.sse_data(events), "gemma")


if __name__ == "__main__":
    unittest.main()
