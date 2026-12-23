import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gateway
from rag_store import RAGStore


class MonitoringGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = RAGStore(Path(self.temp.name) / "rag.sqlite3", embedder=object())

        async def metrics(request):
            return web.Response(
                text="llamacpp:predicted_tokens_seconds 19.5\n",
                content_type="text/plain",
            )

        upstream = web.Application()
        upstream.router.add_get("/metrics", metrics)
        self.upstream = TestClient(TestServer(upstream))
        await self.upstream.start_server()
        app = gateway.create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"), "monitor-secret",
            rag_store=self.store,
        )
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.headers = {"Authorization": "Bearer monitor-secret"}

    async def asyncTearDown(self):
        await self.client.close()
        await self.upstream.close()
        self.temp.cleanup()

    async def test_monitoring_requires_bearer_auth(self):
        response = await self.client.get("/monitoring")
        self.assertEqual(response.status, 401)

    async def test_monitoring_returns_authenticated_snapshot(self):
        snapshot = {
            "timestamp": "2026-12-23T00:00:00+00:00",
            "metrics_available": True,
            "llama": {"llamacpp:predicted_tokens_seconds": 19.5},
            "gpus": {"available": True, "devices": [], "error": None},
            "system": {"ram_total_mib": 1000},
        }
        with mock.patch.object(gateway, "monitoring_snapshot", return_value=snapshot):
            response = await self.client.get("/monitoring", headers=self.headers)
        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertEqual(payload["llama"]["llamacpp:predicted_tokens_seconds"], 19.5)

    async def test_raw_metrics_are_authenticated_and_proxied(self):
        response = await self.client.get("/metrics")
        self.assertEqual(response.status, 401)
        response = await self.client.get("/metrics", headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertIn("19.5", await response.text())


if __name__ == "__main__":
    unittest.main()
