import asyncio
import json
import sys
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from gateway import create_gateway_app


class ToolGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async def models(request):
            return web.json_response({"data": []})
        upstream = web.Application()
        upstream.router.add_get("/v1/models", models)
        self.upstream = TestClient(TestServer(upstream))
        await self.upstream.start_server()
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"), "test-secret",
            max_body_bytes=1024 * 1024,
        )
        self.gateway = TestClient(TestServer(app))
        await self.gateway.start_server()

    async def asyncTearDown(self):
        await self.gateway.close()
        await self.upstream.close()

    async def test_tool_endpoint_requires_bearer_auth(self):
        response = await self.gateway.post("/tools/execute", json={
            "tool_call_id": "call-1", "name": "calculate",
            "arguments": {"expression": "2+2"},
        })
        self.assertEqual(response.status, 401)

    async def test_tool_endpoint_executes_allowlisted_calculator(self):
        response = await self.gateway.post(
            "/tools/execute", headers={"Authorization": "Bearer test-secret"},
            json={"tool_call_id": "call-2", "name": "calculate",
                  "arguments": {"expression": "(2+3)*4"}},
        )
        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertEqual(payload["tool_call_id"], "call-2")
        self.assertEqual(payload["result"]["result"], 20)

    async def test_tool_endpoint_rejects_unregistered_tools(self):
        response = await self.gateway.post(
            "/tools/execute", headers={"Authorization": "Bearer test-secret"},
            json={"tool_call_id": "call-3", "name": "shell",
                  "arguments": {"command": "id"}},
        )
        self.assertEqual(response.status, 400)
        self.assertIn("not allowlisted", (await response.json())["error"])


if __name__ == "__main__":
    unittest.main()
