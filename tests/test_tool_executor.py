import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tool_executor import ToolExecutionError, calculate, execute_tool_call, get_weather


class CalculatorTests(unittest.TestCase):
    def test_basic_arithmetic(self):
        self.assertEqual(calculate("(2 + 3) * 4")["result"], 20)
        self.assertEqual(calculate("2 ** 3 + 1")["result"], 9)
        self.assertEqual(calculate("-7 // 2")["result"], -4)

    def test_rejects_code_execution_and_unsupported_nodes(self):
        for expression in ("__import__('os').system('id')", "open('/etc/passwd').read()",
                           "x + 1", "[1, 2, 3]", "True + 1"):
            with self.subTest(expression=expression):
                with self.assertRaises(ToolExecutionError):
                    calculate(expression)

    def test_limits_expression_size_and_exponents(self):
        with self.assertRaises(ToolExecutionError):
            calculate("2 ** 100")
        with self.assertRaises(ToolExecutionError):
            calculate("1+" * 40 + "1")

    def test_division_by_zero_is_reported(self):
        with self.assertRaises(ToolExecutionError):
            calculate("10 / 0")

    def test_tool_dispatch_rejects_unknown_and_extra_arguments(self):
        with self.assertRaises(ToolExecutionError):
            asyncio.run(execute_tool_call("shell", {}, None))
        with self.assertRaises(ToolExecutionError):
            asyncio.run(execute_tool_call("calculate", {"expression": "1+1", "extra": 1}, None))


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status = payload, status
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        return False
    async def json(self, content_type=None):
        return self.payload


class FakeSession:
    def __init__(self):
        self.calls = []
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.startswith("https://geocoding-api.open-meteo.com/"):
            return FakeResponse({"results": [{
                "name": "Baku", "country": "Azerbaijan",
                "latitude": 40.4093, "longitude": 49.8671,
            }]})
        return FakeResponse({
            "timezone": "Asia/Baku",
            "current": {"temperature_2m": 12.5, "weather_code": 3},
            "current_units": {"temperature_2m": "°C"},
        })


class WeatherTests(unittest.TestCase):
    def test_weather_uses_fixed_provider_hosts_and_returns_conditions(self):
        session = FakeSession()
        result = asyncio.run(get_weather("Baku", session))
        self.assertEqual(result["location"]["name"], "Baku")
        self.assertEqual(result["current"]["temperature_2m"], 12.5)
        self.assertEqual(len(session.calls), 2)
        self.assertTrue(all(url.startswith("https://") for url, _ in session.calls))
        self.assertTrue(all(kwargs["allow_redirects"] is False for _, kwargs in session.calls))

    def test_invalid_city_is_rejected_before_network(self):
        session = FakeSession()
        with self.assertRaises(ToolExecutionError):
            asyncio.run(get_weather(" ", session))
        self.assertEqual(session.calls, [])


if __name__ == "__main__":
    unittest.main()
