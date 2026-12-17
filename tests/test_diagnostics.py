import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import diagnostics as dg


def chunk(**function):
    return "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": function}]}}]})


def answer(lines):
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.iter_lines.return_value = lines
    return response


class ToolCallTests(unittest.TestCase):
    def check(self, lines):
        with mock.patch.object(dg.requests, "post", return_value=answer(lines)):
            return dg.check_tool_calling("u", {}, "m")

    def test_split_stream_is_joined(self):
        passed, detail = self.check([chunk(name="get_weather", arguments='{"ci'), "",
                                     chunk(arguments='ty":"Baku"}'), "data: [DONE]"])
        self.assertTrue(passed, detail)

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
