"""Small, explicit allowlist of read-only tools available to the chat UI."""
from __future__ import annotations

import ast
import asyncio
import json
import math
import operator
from typing import Any

from aiohttp import ClientError, ClientTimeout

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TOOL_TIMEOUT = ClientTimeout(total=10)

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get current weather for a city. Use this for current weather questions.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "minLength": 2, "maxLength": 100}},
                "required": ["city"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Evaluate a basic arithmetic expression. Only arithmetic is supported.",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string", "minLength": 1, "maxLength": 256}},
                "required": ["expression"],
                "additionalProperties": False,
            },
        },
    },
]


class ToolExecutionError(ValueError):
    """A tool call is invalid or its read-only provider failed."""


def _arguments(value: str | dict) -> dict:
    if isinstance(value, str):
        if len(value) > 4096:
            raise ToolExecutionError("Tool arguments are too large.")
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ToolExecutionError("Tool arguments are not valid JSON.") from exc
    if not isinstance(value, dict):
        raise ToolExecutionError("Tool arguments must be a JSON object.")
    return value


_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _safe_number(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolExecutionError("Only numeric values are allowed.")
    if abs(value) > 1e12 or (isinstance(value, float) and not math.isfinite(value)):
        raise ToolExecutionError("Numeric value is outside the supported range.")
    return value


def _eval_node(node: ast.AST, depth: int = 0) -> int | float:
    if depth > 10:
        raise ToolExecutionError("Expression is too deeply nested.")
    if isinstance(node, ast.Constant):
        return _safe_number(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _safe_number(_UNARY[type(node.op)](_eval_node(node.operand, depth + 1)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left = _eval_node(node.left, depth + 1)
        right = _eval_node(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(right) > 12 or abs(left) > 1e6):
            raise ToolExecutionError("Exponentiation is limited to small values.")
        return _safe_number(_BINOPS[type(node.op)](left, right))
    raise ToolExecutionError("Expression contains an unsupported operation.")


def calculate(expression: str) -> dict:
    if not isinstance(expression, str) or not 1 <= len(expression.strip()) <= 256:
        raise ToolExecutionError("expression must contain 1 to 256 characters.")
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError) as exc:
        raise ToolExecutionError("Expression syntax is invalid.") from exc
    if sum(1 for _ in ast.walk(tree)) > 32:
        raise ToolExecutionError("Expression contains too many operations.")
    try:
        result = _eval_node(tree.body)
    except (ArithmeticError, OverflowError) as exc:
        raise ToolExecutionError("Arithmetic operation failed.") from exc
    return {"expression": expression, "result": result}


async def get_weather(city: str, session) -> dict:
    if not isinstance(city, str):
        raise ToolExecutionError("city must be a string.")
    city = city.strip()
    if not 2 <= len(city) <= 100 or any(ord(char) < 32 for char in city):
        raise ToolExecutionError("city must contain 2 to 100 printable characters.")
    try:
        async with session.get(
            GEOCODING_URL,
            params={"name": city, "count": 1, "language": "en", "format": "json"},
            timeout=TOOL_TIMEOUT,
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise ToolExecutionError(f"Geocoding provider returned HTTP {response.status}.")
            locations = (await response.json(content_type=None)).get("results") or []
        if not locations:
            raise ToolExecutionError(f"No matching city was found for {city!r}.")
        location = locations[0]
        latitude, longitude = location.get("latitude"), location.get("longitude")
        if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
            raise ToolExecutionError("Geocoding provider returned invalid coordinates.")
        async with session.get(
            FORECAST_URL,
            params={
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
                "timezone": "auto",
            },
            timeout=TOOL_TIMEOUT,
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise ToolExecutionError(f"Weather provider returned HTTP {response.status}.")
            forecast = await response.json(content_type=None)
        current = forecast.get("current")
        if not isinstance(current, dict):
            raise ToolExecutionError("Weather provider returned no current conditions.")
        return {
            "location": {
                "name": location.get("name", city),
                "country": location.get("country"),
                "timezone": forecast.get("timezone"),
            },
            "current": current,
            "units": forecast.get("current_units", {}),
            "source": "Open-Meteo",
        }
    except (ClientError, asyncio.TimeoutError) as exc:
        raise ToolExecutionError(f"Weather provider unavailable: {type(exc).__name__}.") from exc


async def execute_tool_call(name: str, arguments: str | dict, session) -> dict:
    """Execute only registered read-only tools; reject unknown names and extra fields."""
    args = _arguments(arguments)
    if name == "calculate":
        if set(args) != {"expression"}:
            raise ToolExecutionError("calculate accepts only the expression field.")
        return calculate(args["expression"])
    if name == "get_weather":
        if set(args) != {"city"}:
            raise ToolExecutionError("get_weather accepts only the city field.")
        return await get_weather(args["city"], session)
    raise ToolExecutionError(f"Tool is not allowlisted: {str(name)[:80]}")
