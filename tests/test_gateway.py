import asyncio
import base64
import io
import os
import socket
import stat
import tempfile
import threading
from unittest.mock import patch
import sys
import zipfile
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from gateway import GatewayProxy, TokenBucketLimiter, create_gateway_app
from rate_limiter import SQLiteTokenBucketLimiter
from skills_manager import SkillsManager


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class LimiterTests(unittest.TestCase):
    def test_token_bucket_refills_and_returns_retry_time(self):
        clock = FakeClock()
        limiter = TokenBucketLimiter(2, 10, clock=clock)
        self.assertEqual(limiter.allow("ip"), (True, 0.0))
        self.assertEqual(limiter.allow("ip"), (True, 0.0))
        allowed, retry = limiter.allow("ip")
        self.assertFalse(allowed)
        self.assertEqual(retry, 5.0)
        clock.now = 5.0
        self.assertTrue(limiter.allow("ip")[0])

    def test_existing_parent_directory_permissions_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory) / "shared"
            parent.mkdir()
            os.chmod(parent, 0o755)
            limiter = SQLiteTokenBucketLimiter(
                str(parent / "limits.sqlite3"), "private-api-key"
            )
            try:
                self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o755)
                self.assertEqual(
                    stat.S_IMODE((parent / "limits.sqlite3").stat().st_mode),
                    0o600,
                )
            finally:
                limiter.close()

    def test_bucket_count_is_bounded(self):
        limiter = TokenBucketLimiter(1, 60, max_clients=2)
        for key in ("a", "b", "c"):
            limiter.allow(key)
        self.assertEqual(len(limiter._buckets), 2)


class SQLiteLimiterTests(unittest.TestCase):
    def test_limit_state_survives_limiter_recreation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "limits.sqlite3")
            clock = FakeClock()
            first = SQLiteTokenBucketLimiter(path, "private-api-key", 1, 60, clock=clock)
            self.assertEqual(first.allow("203.0.113.10"), (True, 0.0))
            first.close()

            second = SQLiteTokenBucketLimiter(path, "private-api-key", 1, 60, clock=clock)
            try:
                allowed, retry = second.allow("203.0.113.10")
                self.assertFalse(allowed)
                self.assertEqual(retry, 60.0)
            finally:
                second.close()

    def test_two_limiter_instances_share_one_atomic_bucket(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "limits.sqlite3")
            first = SQLiteTokenBucketLimiter(path, "private-api-key", 1, 60)
            second = SQLiteTokenBucketLimiter(path, "private-api-key", 1, 60)
            try:
                self.assertEqual(first.allow("same-client"), (True, 0.0))
                allowed, retry = second.allow("same-client")
                self.assertFalse(allowed)
                self.assertGreater(retry, 0)
            finally:
                first.close()
                second.close()

    def test_client_addresses_are_not_stored_in_plaintext(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "limits.sqlite3")
            limiter = SQLiteTokenBucketLimiter(path, "private-api-key", 2, 60)
            try:
                limiter.allow("203.0.113.11")
                row = limiter._db.execute(
                    "SELECT client_key FROM rate_limit_buckets"
                ).fetchone()
                self.assertNotIn("203.0.113.11", row[0])
                self.assertEqual(len(row[0]), 64)
            finally:
                limiter.close()

    def test_bucket_count_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            limiter = SQLiteTokenBucketLimiter(
                str(Path(directory) / "limits.sqlite3"),
                "private-api-key", 1, 60, max_clients=2,
            )
            try:
                for address in ("one", "two", "three"):
                    limiter.allow(address)
                count = limiter._db.execute(
                    "SELECT COUNT(*) FROM rate_limit_buckets"
                ).fetchone()[0]
                self.assertEqual(count, 2)
            finally:
                limiter.close()


class GatewayProxyStartupTests(unittest.TestCase):
    def test_failed_bind_cleans_up_started_application_contexts(self):
        cleaned = threading.Event()
        app = web.Application()

        async def lifecycle(application):
            yield
            cleaned.set()

        app.cleanup_ctx.append(lifecycle)
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen(1)
            port = blocker.getsockname()[1]
            with patch("gateway.create_gateway_app", return_value=app):
                proxy = GatewayProxy("http://127.0.0.1:1", "test-secret", port=port)
                with self.assertRaises(RuntimeError):
                    proxy.start()
        self.assertTrue(cleaned.wait(1), "application cleanup context was not finalized")


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async def models(request):
            return web.json_response({"data": [{"id": "test-model"}]})

        async def echo(request):
            body = await request.read()
            return web.Response(body=body, content_type="application/octet-stream")

        self.release_stream = asyncio.Event()

        async def stream(request):
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            await response.write(b"first")
            await self.release_stream.wait()
            await response.write(b"second")
            await response.write_eof()
            return response

        async def health(request):
            return web.json_response({"status": "ok"})

        async def auth_echo(request):
            return web.json_response({"authorization": request.headers.get("Authorization", "")})

        upstream_app = web.Application(client_max_size=1024 * 1024)
        upstream_app.router.add_get("/health", health)
        upstream_app.router.add_get("/v1/auth", auth_echo)
        upstream_app.router.add_get("/v1/models", models)
        upstream_app.router.add_post("/echo", echo)
        upstream_app.router.add_get("/v1/stream", stream)
        self.upstream = TestClient(TestServer(upstream_app))
        await self.upstream.start_server()

        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "test-secret",
            rate_limit_db_path=":memory:",
            rate_capacity=10,
            rate_period=60,
            max_body_bytes=8,
        )
        self.gateway = TestClient(TestServer(app))
        await self.gateway.start_server()

    async def asyncTearDown(self):
        await self.gateway.close()
        await self.upstream.close()

    async def test_api_requires_bearer_key(self):
        response = await self.gateway.get("/v1/models")
        self.assertEqual(response.status, 401)
        response = await self.gateway.get(
            "/v1/models", headers={"Authorization": "Bearer wrong"}
        )
        self.assertEqual(response.status, 401)

    async def test_valid_api_key_is_forwarded(self):
        response = await self.gateway.get(
            "/v1/models", headers={"Authorization": "Bearer test-secret"}
        )
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["data"][0]["id"], "test-model")

    async def test_all_sensitive_route_groups_require_bearer_key(self):
        protected_requests = (
            ("GET", "/rag/documents"),
            ("GET", "/rag/search"),
            ("GET", "/skills"),
            ("GET", "/monitoring"),
            ("GET", "/metrics"),
            ("POST", "/tools/execute"),
        )
        for method, path in protected_requests:
            with self.subTest(method=method, path=path):
                response = await self.gateway.request(method, path)
                self.assertEqual(response.status, 401)
                response = await self.gateway.request(
                    method, path, headers={"Authorization": "Bearer wrong"}
                )
                self.assertEqual(response.status, 401)

    async def test_tenant_api_keys_scope_rag_and_skills_data(self):
        class TenantRAG:
            def __init__(self):
                self.docs = {}

            def add_document(self, name, text, *, tenant_id="legacy"):
                self.docs.setdefault(tenant_id, []).append(name)
                return {"document_id": "a" * 32, "name": name, "chunks": 1, "duplicate": False}

            def list_documents(self, *, tenant_id="legacy"):
                return [{"name": name} for name in self.docs.get(tenant_id, [])]

            def search(self, query, limit=5, *, tenant_id="legacy"):
                return [{"name": name} for name in self.docs.get(tenant_id, [])]

            def delete_document(self, document_id, *, tenant_id="legacy"):
                return False

        rag = TenantRAG()
        skills_temp = tempfile.TemporaryDirectory()
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "rate-limit-secret",
            rate_limit_db_path=":memory:",
            rag_store=rag,
            skills_manager=SkillsManager(Path(skills_temp.name) / "skills"),
            tenant_api_keys={"alpha-secret-0123456789abcdef0123456789abcdef": "alpha", "beta-secret-0123456789abcdef0123456789abcdef": "beta"},
        )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            alpha_headers = {"Authorization": "Bearer alpha-secret-0123456789abcdef0123456789abcdef"}
            beta_headers = {"Authorization": "Bearer beta-secret-0123456789abcdef0123456789abcdef"}
            response = await client.post(
                "/rag/documents", json={"name": "alpha.txt", "text": "Alpha data"},
                headers=alpha_headers,
            )
            self.assertEqual(response.status, 201)
            response = await client.get("/rag/documents", headers=beta_headers)
            self.assertEqual(await response.json(), {"documents": []})
            response = await client.get("/rag/documents", headers=alpha_headers)
            self.assertEqual((await response.json())["documents"], [{"name": "alpha.txt"}])
            response = await client.post(
                "/rag/search", json={"query": "alpha"}, headers=beta_headers,
            )
            self.assertEqual(await response.json(), {"results": []})
            forged = await client.post(
                "/rag/documents",
                json={"name": "forged.txt", "text": "forged", "tenant_id": "alpha"},
                headers=beta_headers,
            )
            self.assertEqual(forged.status, 400)
            rejected = await client.get(
                "/rag/documents", headers={"Authorization": "Bearer test-secret"},
            )
            self.assertEqual(rejected.status, 401)
            def make_skill_archive(instructions):
                archive = io.BytesIO()
                skill = (
                    "---\nname: demo\ndescription: Tenant demo skill\nlicense: MIT\n---\n"
                    "# Instructions\n\n" + instructions
                )
                with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as bundle:
                    bundle.writestr("demo/SKILL.md", skill)
                return archive.getvalue()

            alpha_import = await client.post(
                "/skills/import-zip", data=make_skill_archive("Alpha private workflow."),
                headers=alpha_headers,
            )
            self.assertEqual(alpha_import.status, 201, await alpha_import.text())
            beta_skills = await client.get("/skills", headers=beta_headers)
            self.assertEqual((await beta_skills.json())["skills"], [])
            beta_import = await client.post(
                "/skills/import-zip", data=make_skill_archive("Beta private workflow."),
                headers=beta_headers,
            )
            self.assertEqual(beta_import.status, 201)
            tenant_skills_root = Path(skills_temp.name) / "skills" / "tenants"
            self.assertEqual(stat.S_IMODE(tenant_skills_root.stat().st_mode), 0o700)
            self.assertEqual(
                stat.S_IMODE((tenant_skills_root / "alpha").stat().st_mode), 0o700,
            )
            disabled = await client.patch(
                "/skills/demo", json={"enabled": False}, headers=alpha_headers,
            )
            self.assertEqual(disabled.status, 200)
            alpha_skills = await client.get("/skills", headers=alpha_headers)
            beta_skills = await client.get("/skills", headers=beta_headers)
            self.assertFalse((await alpha_skills.json())["skills"][0]["enabled"])
            self.assertTrue((await beta_skills.json())["skills"][0]["enabled"])
        finally:
            await client.close()
            skills_temp.cleanup()

    async def test_tenant_credential_is_not_forwarded_to_upstream(self):
        tenant_key = "tenant-secret-0123456789abcdef0123456789abcdef"
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "upstream-server-secret",
            rate_limit_db_path=":memory:",
            tenant_api_keys={tenant_key: "tenant-a"},
        )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            response = await client.get(
                "/v1/auth", headers={"Authorization": "Bearer " + tenant_key},
            )
            self.assertEqual(response.status, 200)
            self.assertEqual(
                (await response.json())["authorization"],
                "Bearer upstream-server-secret",
            )
        finally:
            await client.close()

    async def test_tenant_request_quota_is_aggregate_across_client_ips(self):
        keys = {
            "tenant-alpha-secret-0123456789abcdef0123456789": "alpha",
            "tenant-beta-secret-0123456789abcdef0123456789": "beta",
        }

        class EmptyRAG:
            def list_documents(self, *, tenant_id="legacy"):
                return [{"tenant": tenant_id}]

        with tempfile.TemporaryDirectory() as directory:
            app = create_gateway_app(
                str(self.upstream.make_url("/")).rstrip("/"),
                "upstream-server-secret",
                rate_limit_db_path=":memory:",
                rate_capacity=1,
                rate_period=60,
                rag_store=EmptyRAG(),
                skills_manager=SkillsManager(Path(directory) / "skills"),
                tenant_api_keys=keys,
            )
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                alpha_headers = {
                    "Authorization": "Bearer " + next(k for k, v in keys.items() if v == "alpha"),
                    "CF-Connecting-IP": "203.0.113.1",
                }
                first = await client.get("/rag/documents", headers=alpha_headers)
                self.assertEqual(first.status, 200)

                alpha_other_ip = dict(alpha_headers, **{"CF-Connecting-IP": "203.0.113.2"})
                second = await client.get("/rag/documents", headers=alpha_other_ip)
                self.assertEqual(second.status, 429)

                beta_key = next(k for k, v in keys.items() if v == "beta")
                beta = await client.get(
                    "/rag/documents",
                    headers={"Authorization": "Bearer " + beta_key,
                             "CF-Connecting-IP": "203.0.113.3"},
                )
                self.assertEqual(beta.status, 200)
                for path in ("/metrics", "/monitoring"):
                    hidden = await client.get(
                        path, headers={"Authorization": "Bearer " + beta_key},
                    )
                    self.assertEqual(hidden.status, 403, path)
            finally:
                await client.close()

    async def test_persistent_tenant_credential_can_be_revoked_without_gateway_restart(self):
        from tenant_credentials import TenantCredentialStore

        temp = tempfile.TemporaryDirectory()
        db_path = str(Path(temp.name) / "credentials.sqlite3")
        hmac_key = "credential-hmac-secret-at-least-32-characters"
        seed = TenantCredentialStore(db_path, hmac_key)
        created = seed.create("tenant_registry")
        seed.close()

        class EmptyRAG:
            def list_documents(self, *, tenant_id="legacy"):
                return [{"tenant": tenant_id}]

        skills = SkillsManager(Path(temp.name) / "skills")
        with patch.dict(os.environ, {
            "TENANT_CREDENTIAL_DB_PATH": db_path,
            "TENANT_CREDENTIAL_HMAC_KEY": hmac_key,
        }, clear=True):
            app = create_gateway_app(
                str(self.upstream.make_url("/")).rstrip("/"),
                "upstream-server-secret",
                rate_limit_db_path=":memory:",
                rag_store=EmptyRAG(),
                skills_manager=skills,
            )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            headers = {"Authorization": "Bearer " + created["api_key"]}
            accepted = await client.get("/rag/documents", headers=headers)
            self.assertEqual(accepted.status, 200)
            self.assertEqual((await accepted.json())["documents"], [{"tenant": "tenant_registry"}])
            invalid = await client.post(
                "/rag/documents", json={"name": "missing-content.txt"},
                headers={"Authorization": "Bearer " + created["api_key"]},
            )
            self.assertEqual(invalid.status, 400)

            admin = TenantCredentialStore(db_path, hmac_key)
            try:
                usage = admin.usage_summary("tenant_registry")
                self.assertEqual(len(usage), 1)
                self.assertEqual(usage[0]["category"], "rag")
                self.assertEqual(usage[0]["request_count"], 2)
                audit = admin.list_audit_events("tenant_registry")
                self.assertEqual(len(audit), 2)
                self.assertEqual(audit[0]["category"], "rag")
                self.assertEqual(audit[0]["method"], "POST")
                self.assertEqual(audit[0]["status_code"], 400)
                self.assertEqual(audit[1]["status_code"], 200)
                self.assertTrue(admin.revoke(created["credential_id"]))
            finally:
                admin.close()

            rejected = await client.get("/rag/documents", headers=headers)
            self.assertEqual(rejected.status, 401)
        finally:
            await client.close()
            temp.cleanup()

    async def test_persistent_registry_and_static_tenant_map_cannot_be_enabled_together(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {
                "TENANT_CREDENTIAL_DB_PATH": str(Path(directory) / "credentials.sqlite3"),
                "TENANT_CREDENTIAL_HMAC_KEY": "credential-hmac-secret-at-least-32-characters",
                "TENANT_API_KEYS_JSON": '{"tenant-secret-0123456789abcdef0123456789abcdef":"tenant_a"}',
            }, clear=True):
                with self.assertRaises(ValueError):
                    create_gateway_app(
                        str(self.upstream.make_url("/")).rstrip("/"),
                        "upstream-server-secret",
                        rate_limit_db_path=":memory:",
                    )

    async def test_tenant_credentials_load_from_environment_and_replace_legacy_key(self):
        class EmptyRAG:
            def list_documents(self, *, tenant_id="legacy"):
                return [{"tenant": tenant_id}]

        with patch.dict(os.environ, {
            "TENANT_API_KEYS_JSON": '{"tenant-secret-0123456789abcdef0123456789abcdef":"tenant-a"}'
        }):
            app = create_gateway_app(
                str(self.upstream.make_url("/")).rstrip("/"),
                "rate-limit-secret",
                rate_limit_db_path=":memory:",
                rag_store=EmptyRAG(),
            )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            accepted = await client.get(
                "/rag/documents", headers={"Authorization": "Bearer tenant-secret-0123456789abcdef0123456789abcdef"},
            )
            self.assertEqual(accepted.status, 200)
            self.assertEqual((await accepted.json())["documents"], [{"tenant": "tenant-a"}])
            rejected = await client.get(
                "/rag/documents", headers={"Authorization": "Bearer test-secret"},
            )
            self.assertEqual(rejected.status, 401)
        finally:
            await client.close()

    async def test_tenant_credentials_cannot_claim_reserved_legacy_identity(self):
        with self.assertRaises(ValueError):
            create_gateway_app(
                str(self.upstream.make_url("/")).rstrip("/"),
                "rate-limit-secret",
                rate_limit_db_path=":memory:",
                tenant_api_keys={
                    "reserved-legacy-secret-0123456789abcdef": "legacy",
                },
            )

    async def test_health_is_available_without_api_key(self):
        response = await self.gateway.get("/health")
        self.assertEqual(response.status, 200)

    async def test_internal_llama_endpoints_are_not_public(self):
        for path in ("/completion", "/props", "/slots"):
            response = await self.gateway.get(path)
            self.assertEqual(response.status, 404, path)

    async def test_monitoring_endpoints_require_authentication(self):
        for path in ("/metrics", "/monitoring"):
            response = await self.gateway.get(path)
            self.assertEqual(response.status, 401, path)

    async def test_oversized_body_is_rejected(self):
        response = await self.gateway.post("/echo", data=b"123456789")
        self.assertEqual(response.status, 413)

    async def test_stream_is_forwarded_in_chunks(self):
        response = await self.gateway.get("/v1/stream", headers={"Authorization": "Bearer test-secret"})
        try:
            first = await asyncio.wait_for(response.content.read(5), timeout=0.5)
            self.assertEqual(first, b"first")
        finally:
            self.release_stream.set()
        rest = await response.read()
        self.assertEqual(rest, b"second")

    async def test_rag_rejects_invalid_base64_upload(self):
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "test-secret",
            rate_limit_db_path=":memory:",
            max_body_bytes=1024,
        )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            response = await client.post(
                "/rag/documents",
                json={"name": "notes.txt", "content_base64": "not-valid-base64!"},
                headers={"Authorization": "Bearer test-secret"},
            )
            self.assertEqual(response.status, 400)
            self.assertIn("base64", (await response.json())["error"])
        finally:
            await client.close()

    async def test_rag_accepts_binary_upload_payload_and_extracts_text(self):
        class FakeRAG:
            def __init__(self):
                self.added = None

            def add_document(self, name, text, *, tenant_id="legacy"):
                self.added = (name, text, tenant_id)
                return {"document_id": "a" * 32, "name": name, "chunks": 1, "duplicate": False}

            def list_documents(self):
                return []

        fake = FakeRAG()
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "test-secret",
            rate_limit_db_path=":memory:",
            rag_store=fake,
        )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            response = await client.post(
                "/rag/documents",
                json={"name": "notes.md", "content_base64": "U2FsYW0gZHVueWE="},
                headers={"Authorization": "Bearer test-secret"},
            )
            self.assertEqual(response.status, 201)
            self.assertEqual(fake.added, ("notes.md", "Salam dunya", "legacy"))
        finally:
            await client.close()

    async def test_rag_indexes_supported_documents_from_zip_upload(self):
        class FakeRAG:
            def __init__(self):
                self.added = []

            def add_document(self, name, text, *, tenant_id="legacy"):
                self.added.append((name, text, tenant_id))
                return {"document_id": str(len(self.added)).zfill(32),
                        "name": name, "chunks": 1, "duplicate": False}

            def list_documents(self):
                return []

        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as bundle:
            bundle.writestr("docs/readme.txt", "ZIP salam")
            bundle.writestr("data.csv", "city\\nBaku")
            bundle.writestr("ignored.bin", b"ignored")
        fake = FakeRAG()
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "test-secret",
            rate_limit_db_path=":memory:",
            rag_store=fake,
        )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            response = await client.post(
                "/rag/documents",
                json={"name": "bundle.zip",
                      "content_base64": base64.b64encode(archive.getvalue()).decode("ascii")},
                headers={"Authorization": "Bearer test-secret"},
            )
            payload = await response.json()
            self.assertEqual(response.status, 201)
            self.assertEqual(payload["indexed"], 2)
            self.assertEqual(fake.added, [
                ("bundle.zip/docs/readme.txt", "ZIP salam", "legacy"),
                ("bundle.zip/data.csv", "city\\nBaku", "legacy"),
            ])
        finally:
            await client.close()

    async def test_rate_limit_returns_429_and_retry_after(self):
        app = create_gateway_app(
            str(self.upstream.make_url("/")).rstrip("/"),
            "test-secret",
            rate_limit_db_path=":memory:",
            rate_capacity=1,
            rate_period=60,
        )
        limited = TestClient(TestServer(app))
        await limited.start_server()
        try:
            headers = {"Authorization": "Bearer test-secret", "CF-Connecting-IP": "203.0.113.8"}
            first = await limited.get("/v1/models", headers=headers)
            self.assertEqual(first.status, 200)
            second = await limited.get("/v1/models", headers=headers)
            self.assertEqual(second.status, 429)
            self.assertGreaterEqual(int(second.headers["Retry-After"]), 1)
        finally:
            await limited.close()


if __name__ == "__main__":
    unittest.main()
