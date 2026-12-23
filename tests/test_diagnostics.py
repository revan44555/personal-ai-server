import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import diagnostics as dg


def chunk(**function):
    call = {"index": 0, "function": function}
    if "name" in function:
        call["id"] = "call_1"
    return "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]})


def answer(lines):
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.iter_lines.return_value = lines
    return response


class ToolCallTests(unittest.TestCase):
    def check(self, lines):
        model_response = answer(lines)
        tool_response = mock.MagicMock()
        tool_response.json.return_value = {"result": {"current": {"temperature_2m": 12}}}
        with mock.patch.object(dg.requests, "post", side_effect=[model_response, tool_response]) as post:
            result = dg.check_tool_calling(
                "http://127.0.0.1:8001", {"Authorization": "Bearer secret"}, "m"
            )
        if result[0]:
            self.assertEqual(post.call_count, 2)
            self.assertTrue(post.call_args_list[1].args[0].endswith("/tools/execute"))
        return result

    def test_split_stream_is_joined_and_tool_is_executed(self):
        passed, detail = self.check([chunk(name="get_weather", arguments='{"ci'), "",
                                     chunk(arguments='ty":"Baku"}'), "data: [DONE]"])
        self.assertTrue(passed, detail)

    def test_missing_gateway_key_prevents_execution(self):
        with mock.patch.object(dg.requests, "post") as post:
            passed, detail = dg.check_tool_calling("u", {}, "m")
        self.assertFalse(passed)
        self.assertIn("LLAMA_API_KEY", detail)
        post.assert_not_called()

    def test_plain_answer_is_a_problem_not_a_crash(self):
        passed, _ = self.check(['data: {"choices":[{"delta":{"content":"sunny"}}]}'])
        self.assertFalse(passed)

    def test_broken_arguments_and_server_errors_are_reported(self):
        for lines in ([chunk(name="get_weather", arguments="{oops")],
                      [chunk(name="get_weather", arguments="[1]")],
                      [chunk(name="get_weather", arguments='{"city": null}')],
                      ['data: {"error":{"message":"no tools"}}']):
            self.assertFalse(self.check(lines)[0])


class CardTests(unittest.TestCase):
    def test_card_has_the_connection_details_and_no_key(self):
        card = dg.connection_card("https://a.example", "m", 8192, streaming=False)
        for text in ("https://a.example/v1", "OpenAI Chat Completions", "8192", "2048", "use ngrok"):
            self.assertIn(text, card)


if __name__ == "__main__":
    unittest.main()
