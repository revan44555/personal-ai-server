import asyncio
import hashlib
import re
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from gateway import create_gateway_app
from rag_store import RAGStore


class HashEmbedder:
    def embed(self, texts, batch_size=8):
        for text in texts:
            vector = np.zeros(384, dtype=np.float32)
            for token in re.findall(r"[\w]+", text.lower(), re.UNICODE):
                if token in {"query", "passage"}:
                    continue
                vector[int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big") % 384] += 1
            vector /= max(float(np.linalg.norm(vector)), 1.0)
            yield vector


class RAGGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = RAGStore(
            Path(self.temp.name) / "knowledge.sqlite3", embedder=HashEmbedder()
        )
        upstream = web.Application()
        upstream.router.add_get("/v1/models", lambda request: web.json_response({"data": []}))
        self.upstream = TestClient(TestServer(upstream))
        await self.upstream.start_server()
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"), "test-secret",
            max_body_bytes=1024 * 1024, rag_store=self.store,
        )
        self.gateway = TestClient(TestServer(app))
        await self.gateway.start_server()
        self.headers = {"Authorization": "Bearer test-secret"}

    async def asyncTearDown(self):
        await self.gateway.close()
        await self.upstream.close()
        self.temp.cleanup()

    async def test_rag_routes_require_bearer_auth(self):
        response = await self.gateway.get("/rag/documents")
        self.assertEqual(response.status, 401)

    async def test_upload_search_list_and_delete(self):
        uploaded = await self.gateway.post(
            "/rag/documents", headers=self.headers,
            json={"name": "baku.md", "text": "Bakı Azərbaycanın paytaxtıdır."},
        )
        self.assertEqual(uploaded.status, 201)
        document = await uploaded.json()
        self.assertEqual(document["chunks"], 1)

        searched = await self.gateway.post(
            "/rag/search", headers=self.headers,
            json={"query": "Azərbaycanın paytaxtı Bakı", "limit": 3},
        )
        self.assertEqual(searched.status, 200)
        results = (await searched.json())["results"]
        self.assertEqual(results[0]["name"], "baku.md")

        listed = await self.gateway.get("/rag/documents", headers=self.headers)
        self.assertEqual((await listed.json())["documents"][0]["name"], "baku.md")

        deleted = await self.gateway.delete(
            "/rag/documents/" + document["document_id"], headers=self.headers
        )
        self.assertEqual(deleted.status, 200)
        self.assertTrue((await deleted.json())["deleted"])

    async def test_invalid_document_payload_is_rejected(self):
        response = await self.gateway.post(
            "/rag/documents", headers=self.headers,
            json={"name": "baku.exe", "text": "no"},
        )
        self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
