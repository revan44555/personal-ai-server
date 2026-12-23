import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from gateway import create_gateway_app
from rag_store import RAGStore
from skills_manager import SkillsManager


class SkillsGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.skills = SkillsManager(root / "skills")
        folder = self.skills.root / "pdf"
        folder.mkdir()
        (folder / "SKILL.md").write_text(
            "---\nname: pdf\ndescription: Create and read PDF documents.\n---\n# PDF\nUse pypdf for PDF tasks.",
            encoding="utf-8",
        )
        self.store = RAGStore(root / "rag.sqlite3", embedder=object())
        upstream = web.Application()
        self.upstream = TestClient(TestServer(upstream))
        await self.upstream.start_server()
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "skills-secret",
            rag_store=self.store,
            skills_manager=self.skills,
        )
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.headers = {"Authorization": "Bearer skills-secret"}

    async def asyncTearDown(self):
        await self.client.close()
        await self.upstream.close()
        self.temp.cleanup()

    async def test_skills_routes_require_bearer_auth(self):
        response = await self.client.get("/skills")
        self.assertEqual(response.status, 401)
        response = await self.client.get("/skills/activate?query=PDF")
        self.assertEqual(response.status, 401)

    async def test_list_and_activate_skills(self):
        response = await self.client.get("/skills", headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["skills"][0]["name"], "pdf")
        response = await self.client.get(
            "/skills/activate?query=create+PDF", headers=self.headers
        )
        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertEqual(payload["skills"][0]["name"], "pdf")
        self.assertIn("Use pypdf", payload["skills"][0]["instructions"])

    async def test_toggle_and_delete_skill(self):
        response = await self.client.patch(
            "/skills/pdf", headers=self.headers, json={"enabled": False}
        )
        self.assertEqual(response.status, 200)
        active = await self.client.get(
            "/skills/activate?query=PDF", headers=self.headers
        )
        self.assertEqual((await active.json())["skills"], [])
        response = await self.client.delete("/skills/pdf", headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.json())["deleted"])


    async def test_recommended_and_zip_routes(self):
        with mock.patch.object(self.skills, "install_recommended", return_value={
            "installed": ["pdf"], "skipped": [], "failed": []
        }):
            response = await self.client.post("/skills/install-recommended", headers=self.headers, json={})
        self.assertEqual(response.status, 200)
        response = await self.client.get("/skills/export.zip", headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"], "application/zip")
        response = await self.client.post("/skills/import-zip", headers=self.headers, data=b"not a zip")
        self.assertEqual(response.status, 400)

    async def test_import_route_validates_payload_and_returns_skill(self):
        expected = {
            "name": "pdf", "description": "Create and read PDF documents.",
            "license": "MIT", "enabled": True, "instruction_chars": 20, "files": 1,
        }
        with mock.patch.object(self.skills, "import_github", return_value=expected):
            response = await self.client.post(
                "/skills/import", headers=self.headers,
                json={"repo": "anthropics/skills", "path": "skills/pdf", "ref": "main"},
            )
        self.assertEqual(response.status, 201)
        self.assertEqual((await response.json())["name"], "pdf")
        invalid = await self.client.post(
            "/skills/import", headers=self.headers,
            json={"repo": "https://example.com", "path": "skills/pdf"},
        )
        self.assertEqual(invalid.status, 400)


if __name__ == "__main__":
    unittest.main()
