"""Authenticated, rate-limited streaming gateway for the public tunnel."""
from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import ipaddress
import logging
import json
import os
import re
import threading
from pathlib import Path
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout, web
from tool_executor import ToolExecutionError, execute_tool_call
from rag_store import RAGError, RAGStore
from document_parser import DocumentParseError, extract_document_text, extract_zip_documents
from monitoring import monitoring_snapshot
from skills_manager import SkillError, SkillsManager
from rate_limiter import SQLiteTokenBucketLimiter
from tenant_credentials import CredentialError, TenantCredentialStore

_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}
_ALLOWED_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")


class TokenBucketLimiter:
    """Bounded in-memory token buckets; one bucket per normalized client address."""

    def __init__(self, capacity: int = 20, refill_period: float = 60.0,
                 max_clients: int = 4096, clock=time.monotonic):
        if capacity < 1 or refill_period <= 0 or max_clients < 1:
            raise ValueError("Rate-limit settings must be positive.")
        self.capacity = float(capacity)
        self.refill_rate = self.capacity / float(refill_period)
        self.refill_period = float(refill_period)
        self.max_clients = int(max_clients)
        self.clock = clock
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def allow(self, key: str) -> tuple[bool, float]:
        now = self.clock()
        tokens, updated = self._buckets.pop(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + max(0.0, now - updated) * self.refill_rate)
        if tokens >= 1.0:
            tokens -= 1.0
            self._buckets[key] = (tokens, now)
            allowed, retry = True, 0.0
        else:
            retry = (1.0 - tokens) / self.refill_rate
            self._buckets[key] = (tokens, now)
            allowed = False
        while len(self._buckets) > self.max_clients:
            self._buckets.popitem(last=False)
        return allowed, retry


def _client_identity(request: web.Request) -> str:
    """Trust tunnel-injected client IP headers only on the loopback tunnel hop."""
    peer = request.remote or "unknown"
    try:
        is_loopback_peer = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        is_loopback_peer = False
    if is_loopback_peer:
        candidates = [request.headers.get("CF-Connecting-IP", "")]
        # ngrok appends the connecting client to X-Forwarded-For; use its last hop.
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            candidates.append(forwarded.split(",")[-1].strip())
        for candidate in candidates:
            try:
                return str(ipaddress.ip_address(candidate.strip()))
            except ValueError:
                continue
    try:
        return str(ipaddress.ip_address(peer))
    except ValueError:
        return "unknown"


def _filtered_headers(headers, *, request: bool = False) -> dict[str, str]:
    connection_tokens = {
        token.strip().lower()
        for token in headers.get("Connection", "").split(",")
        if token.strip()
    }
    blocked = _HOP_BY_HOP | connection_tokens
    blocked |= {"host", "content-length", "expect"} if request else {
        "content-length", "server", "date",
    }
    return {key: value for key, value in headers.items() if key.lower() not in blocked}


def create_gateway_app(
    upstream_url: str,
    api_key: str,
    *,
    rate_capacity: int = 20,
    rate_period: float = 60.0,
    max_body_bytes: int = 2 * 1024 * 1024,
    max_concurrent: int = 2,
    rag_db_path: str | None = None,
    rag_store: RAGStore | None = None,
    skills_manager: SkillsManager | None = None,
    rate_limit_db_path: str | None = None,
    tenant_api_keys: dict[str, str] | None = None,
) -> web.Application:
    """Build a same-origin reverse proxy that preserves streaming responses."""
    if not upstream_url.startswith("http://127.0.0.1:"):
        raise ValueError("Gateway upstream must be a loopback HTTP URL.")
    if not api_key or not api_key.strip():
        raise ValueError("A non-empty API key is required for gateway rate-limit identity.")
    if tenant_api_keys is None and os.environ.get("TENANT_API_KEYS_JSON"):
        try:
            configured_keys = json.loads(os.environ["TENANT_API_KEYS_JSON"])
        except (TypeError, ValueError) as exc:
            raise ValueError("TENANT_API_KEYS_JSON must contain a valid JSON object.") from exc
        if not isinstance(configured_keys, dict):
            raise ValueError("TENANT_API_KEYS_JSON must contain a JSON object.")
        tenant_api_keys = configured_keys
    if tenant_api_keys is not None:
        if (not isinstance(tenant_api_keys, dict) or not tenant_api_keys
                or any(not isinstance(key, str) or len(key) < 32 or not key.strip() for key in tenant_api_keys)
                or any(not isinstance(tenant, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant)
                       or tenant.lower() == "legacy"
                       for tenant in tenant_api_keys.values())
                or len(set(tenant_api_keys.values())) != len(tenant_api_keys)):
            raise ValueError("Tenant API keys must map unique valid tenant IDs to non-empty keys.")
    credential_store = None
    credential_db_path = os.environ.get("TENANT_CREDENTIAL_DB_PATH", "")
    if credential_db_path:
        if tenant_api_keys is not None:
            raise ValueError("Configure either TENANT_CREDENTIAL_DB_PATH or TENANT_API_KEYS_JSON, not both.")
        try:
            credential_store = TenantCredentialStore(
                credential_db_path, os.environ.get("TENANT_CREDENTIAL_HMAC_KEY", "")
            )
        except CredentialError as exc:
            raise ValueError(str(exc)) from exc
    tenant_mode = tenant_api_keys is not None or credential_store is not None
    if max_body_bytes < 1 or max_concurrent < 1:
        raise ValueError("Body and concurrency limits must be positive.")

    limiter_path = rate_limit_db_path or os.environ.get(
        "RATE_LIMIT_DB_PATH", str(Path.cwd() / "data" / "rate_limits.sqlite3")
    )
    limiter = SQLiteTokenBucketLimiter(
        limiter_path, api_key, rate_capacity, rate_period
    )
    concurrency = asyncio.Semaphore(max_concurrent)
    tool_concurrency = asyncio.Semaphore(2)
    rag_store = rag_store or RAGStore(
        rag_db_path or os.environ.get(
            "RAG_DB_PATH", str(Path.cwd() / "data" / "knowledge.sqlite3")
        )
    )
    upstream = upstream_url.rstrip("/")
    skills_manager = skills_manager or SkillsManager(
        os.environ.get("SKILLS_DIR", str(Path(__file__).resolve().parents[1] / "data" / "skills"))
    )

    async def session_context(app: web.Application):
        timeout = ClientTimeout(total=None, connect=10, sock_connect=10, sock_read=None)
        app["upstream_session"] = ClientSession(timeout=timeout, auto_decompress=False)
        app["tool_session"] = ClientSession(
            timeout=ClientTimeout(total=10), trust_env=False,
        )
        yield
        await app["upstream_session"].close()
        await app["tool_session"].close()
        limiter.close()
        if credential_store is not None:
            credential_store.close()

    @web.middleware
    async def security_middleware(request: web.Request, handler):
        body_limit = max_body_bytes
        if request.content_length is not None and request.content_length > body_limit:
            raise web.HTTPRequestEntityTooLarge(max_size=body_limit,
                                                actual_size=request.content_length)
        if request.path == "/health":
            return await handler(request)
        is_api = request.path == "/v1" or request.path.startswith("/v1/")
        is_tool = request.path == "/tools/execute"
        is_skills = request.path == "/skills" or request.path.startswith("/skills/")
        is_rag = (
            request.path in {"/rag/documents", "/rag/search"}
            or request.path.startswith("/rag/documents/")
        )
        is_monitoring = request.path in {"/metrics", "/monitoring"}
        if not is_api and not is_tool and not is_rag and not is_monitoring and not is_skills and request.path not in {"/", "/index.html", "/sse.js", "/sse-module.js", "/app.js", "/api.js", "/style.css"}:
            raise web.HTTPNotFound()
        if is_api or is_tool or is_rag or is_monitoring or is_skills:
            supplied = request.headers.get("Authorization", "")
            tenant_id = "legacy"
            if credential_store is not None:
                resolved_tenant = await asyncio.to_thread(
                    credential_store.authenticate, supplied,
                )
                authenticated = resolved_tenant is not None
                if authenticated:
                    tenant_id = resolved_tenant
            elif tenant_api_keys is None:
                expected = "Bearer " + api_key
                authenticated = hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))
            else:
                authenticated = False
                for candidate_key, candidate_tenant in tenant_api_keys.items():
                    candidate = "Bearer " + candidate_key
                    if hmac.compare_digest(supplied.encode("utf-8"), candidate.encode("utf-8")):
                        tenant_id = candidate_tenant
                        authenticated = True
            if not authenticated:
                raise web.HTTPUnauthorized(
                    text='{"error":"unauthorized"}',
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                )
            if tenant_mode and is_monitoring:
                raise web.HTTPForbidden(
                    text='{"error":"global monitoring is unavailable in tenant mode"}',
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                )
            request["tenant_id"] = tenant_id
            client_key = tenant_id + ":" + _client_identity(request)
            rate_keys = (["tenant:" + tenant_id] if tenant_mode else []) + [client_key]
            for rate_key in rate_keys:
                allowed, retry_after = await asyncio.to_thread(limiter.allow, rate_key)
                if not allowed:
                    raise web.HTTPTooManyRequests(
                        text='{"error":"rate limit exceeded"}',
                        content_type="application/json",
                        headers={
                            "Retry-After": str(max(1, int(retry_after + 0.999))),
                            "Cache-Control": "no-store",
                        },
                    )
            if credential_store is not None:
                category = (
                    "inference" if is_api else
                    "tools" if is_tool else
                    "rag" if is_rag else
                    "skills"
                )
                request["tenant_category"] = category
                try:
                    await asyncio.to_thread(
                        credential_store.record_usage, tenant_id, category,
                    )
                except Exception as exc:
                    raise web.HTTPServiceUnavailable(
                        text='{"error":"tenant usage accounting unavailable"}',
                        content_type="application/json",
                        headers={"Cache-Control": "no-store"},
                    ) from exc

        async def audit_response(status_code: int) -> None:
            if credential_store is None or "tenant_id" not in request:
                return
            try:
                await asyncio.to_thread(
                    credential_store.record_audit_event,
                    request["tenant_id"], request["tenant_category"],
                    request.method, status_code,
                )
            except Exception:
                logging.getLogger(__name__).exception("Tenant audit event could not be persisted.")

        try:
            response = await handler(request)
        except web.HTTPException as exc:
            await audit_response(exc.status)
            raise
        except Exception:
            await audit_response(500)
            raise
        await audit_response(response.status)
        return response

    async def proxy(request: web.Request) -> web.StreamResponse:
        tenant_id = request.get("tenant_id", "legacy")
        if tenant_mode:
            tenant_skills_root = skills_manager.root / "tenants"
            if tenant_skills_root.is_symlink():
                raise web.HTTPInternalServerError(text="Tenant Skills storage path is unsafe.")
            tenant_skills_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            if tenant_skills_root.is_symlink():
                raise web.HTTPInternalServerError(text="Tenant Skills storage path is unsafe.")
            os.chmod(tenant_skills_root, 0o700)
            active_skills_manager = SkillsManager(
                tenant_skills_root / tenant_id, private=True,
            )
        else:
            active_skills_manager = skills_manager
        if request.path == "/skills":
            if request.method != "GET":
                raise web.HTTPMethodNotAllowed(request.method, ["GET"])
            return web.json_response(
                {"skills": active_skills_manager.list_skills()},
                headers={"Cache-Control": "no-store"},
            )


        if request.path == "/skills/install-recommended":
            if request.method != "POST":
                raise web.HTTPMethodNotAllowed(request.method, ["POST"])
            try:
                payload = await request.json()
            except (ValueError, web.HTTPException) as exc:
                raise web.HTTPBadRequest(text='{"error":"invalid JSON body"}', content_type="application/json") from exc
            if not isinstance(payload, dict) or set(payload) - {"repo", "ref"}:
                raise web.HTTPBadRequest(text='{"error":"expected optional repo and ref"}', content_type="application/json")
            repo, ref = payload.get("repo", "anthropics/skills"), payload.get("ref", "main")
            if not isinstance(repo, str) or not isinstance(ref, str):
                raise web.HTTPBadRequest(text='{"error":"repo and ref must be strings"}', content_type="application/json")
            try:
                result = await asyncio.to_thread(active_skills_manager.install_recommended, repo, ref)
            except SkillError as exc:
                raise web.HTTPBadRequest(text=json.dumps({"error": str(exc)}), content_type="application/json") from exc
            return web.json_response(result, headers={"Cache-Control": "no-store"})

        if request.path == "/skills/export.zip":
            if request.method != "GET":
                raise web.HTTPMethodNotAllowed(request.method, ["GET"])
            try:
                archive = await asyncio.to_thread(active_skills_manager.export_zip)
            except SkillError as exc:
                raise web.HTTPBadRequest(text=json.dumps({"error": str(exc)}), content_type="application/json") from exc
            return web.Response(body=archive, content_type="application/zip",
                                headers={"Content-Disposition": 'attachment; filename="agent-skills.zip"',
                                         "Cache-Control": "no-store"})

        if request.path == "/skills/import-zip":
            if request.method != "POST":
                raise web.HTTPMethodNotAllowed(request.method, ["POST"])
            try:
                archive = await request.read()
                result = await asyncio.to_thread(active_skills_manager.import_zip, archive)
            except SkillError as exc:
                raise web.HTTPBadRequest(text=json.dumps({"error": str(exc)[:300]}), content_type="application/json") from exc
            return web.json_response(result, status=201, headers={"Cache-Control": "no-store"})

        if request.path == "/skills/import":
            if request.method != "POST":
                raise web.HTTPMethodNotAllowed(request.method, ["POST"])
            try:
                payload = await request.json()
            except (ValueError, web.HTTPException) as exc:
                raise web.HTTPBadRequest(text='{"error":"invalid JSON body"}',
                                          content_type="application/json") from exc
            if (not isinstance(payload, dict)
                    or set(payload) - {"repo", "path", "ref"}
                    or not {"repo", "path"} <= set(payload)
                    or not isinstance(payload["repo"], str)
                    or not isinstance(payload["path"], str)
                    or ("ref" in payload and not isinstance(payload["ref"], str))):
                raise web.HTTPBadRequest(text='{"error":"expected string repo, path and optional ref"}',
                                          content_type="application/json")
            try:
                result = await asyncio.to_thread(
                    active_skills_manager.import_github, payload["repo"], payload["path"],
                    payload.get("ref", "main"),
                )
            except SkillError as exc:
                raise web.HTTPBadRequest(
                    text=json.dumps({"error": str(exc)[:300]}),
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                ) from exc
            return web.json_response(result, status=201,
                                     headers={"Cache-Control": "no-store"})

        if request.path == "/skills/activate":
            if request.method != "GET":
                raise web.HTTPMethodNotAllowed(request.method, ["GET"])
            result = await asyncio.to_thread(
                active_skills_manager.activate, request.query.get("query", "")
            )
            return web.json_response(result, headers={"Cache-Control": "no-store"})

        if request.path.startswith("/skills/"):
            name = request.path.rsplit("/", 1)[-1]
            if request.method == "PATCH":
                try:
                    payload = await request.json()
                except (ValueError, web.HTTPException) as exc:
                    raise web.HTTPBadRequest(text='{"error":"invalid JSON body"}',
                                              content_type="application/json") from exc
                if not isinstance(payload, dict) or set(payload) != {"enabled"} or not isinstance(payload["enabled"], bool):
                    raise web.HTTPBadRequest(text='{"error":"expected boolean enabled"}',
                                              content_type="application/json")
                try:
                    result = await asyncio.to_thread(
                        active_skills_manager.set_enabled, name, payload["enabled"]
                    )
                except SkillError as exc:
                    raise web.HTTPBadRequest(text=json.dumps({"error": str(exc)}),
                                              content_type="application/json") from exc
                return web.json_response(result, headers={"Cache-Control": "no-store"})
            if request.method == "DELETE":
                try:
                    deleted = await asyncio.to_thread(active_skills_manager.remove, name)
                except SkillError as exc:
                    raise web.HTTPBadRequest(text=json.dumps({"error": str(exc)}),
                                              content_type="application/json") from exc
                if not deleted:
                    raise web.HTTPNotFound(text='{"error":"skill not found"}',
                                            content_type="application/json")
                return web.json_response({"deleted": True},
                                         headers={"Cache-Control": "no-store"})
            raise web.HTTPMethodNotAllowed(request.method, ["PATCH", "DELETE"])

        if request.path == "/metrics":
            if request.method != "GET":
                raise web.HTTPMethodNotAllowed(request.method, ["GET"])
            try:
                async with request.app["upstream_session"].get(
                    upstream + "/metrics", timeout=ClientTimeout(total=5)
                ) as response:
                    body = await response.content.read(1024 * 1024 + 1)
                    if len(body) > 1024 * 1024:
                        raise web.HTTPBadGateway(text="metrics response exceeded 1 MiB")
                    return web.Response(
                        body=body, status=response.status,
                        headers={
                            "Content-Type": response.headers.get(
                                "Content-Type", "text/plain; version=0.0.4; charset=utf-8"
                            ),
                            "Cache-Control": "no-store",
                        },
                    )
            except (ClientError, asyncio.TimeoutError) as exc:
                raise web.HTTPBadGateway(text="llama-server metrics unavailable") from exc

        if request.path == "/monitoring":
            if request.method != "GET":
                raise web.HTTPMethodNotAllowed(request.method, ["GET"])
            metrics_text = None
            try:
                async with request.app["upstream_session"].get(
                    upstream + "/metrics", timeout=ClientTimeout(total=5)
                ) as response:
                    if response.status == 200:
                        raw_metrics = await response.content.read(1024 * 1024 + 1)
                        if len(raw_metrics) <= 1024 * 1024:
                            metrics_text = raw_metrics.decode("utf-8", "replace")
            except (ClientError, asyncio.TimeoutError):
                pass
            snapshot = await asyncio.to_thread(monitoring_snapshot, metrics_text)
            return web.json_response(snapshot, headers={"Cache-Control": "no-store"})

        if request.path == "/rag/documents":
            if request.method == "GET":
                documents = await asyncio.to_thread(rag_store.list_documents, tenant_id=tenant_id)
                return web.json_response(
                    {"documents": documents}, headers={"Cache-Control": "no-store"}
                )
            if request.method != "POST":
                raise web.HTTPMethodNotAllowed(request.method, ["GET", "POST"])
            try:
                payload = await request.json()
            except (ValueError, web.HTTPException) as exc:
                raise web.HTTPBadRequest(
                    text='{"error":"invalid JSON body"}',
                    content_type="application/json",
                ) from exc
            if (not isinstance(payload, dict)
                    or not isinstance(payload.get("name"), str)
                    or (set(payload) == {"name", "text"} and not isinstance(payload.get("text"), str))
                    or (set(payload) == {"name", "content_base64"} and not isinstance(payload.get("content_base64"), str))
                    or set(payload) not in ({"name", "text"}, {"name", "content_base64"})):
                raise web.HTTPBadRequest(
                    text='{"error":"expected name and either text or content_base64"}',
                    content_type="application/json",
                )
            try:
                if "content_base64" in payload:
                    encoded = payload["content_base64"]
                    if len(encoded) > 1_400_000:
                        raise DocumentParseError("Encoded upload exceeds the size limit.")
                    try:
                        raw = base64.b64decode(encoded, validate=True)
                    except (ValueError, binascii.Error) as exc:
                        raise DocumentParseError("File content is not valid base64.") from exc
                    if Path(payload["name"]).suffix.lower() == ".zip":
                        members = await asyncio.to_thread(
                            extract_zip_documents, payload["name"], raw
                        )
                        extracted_members = []
                        for member_name, member_data in members:
                            member_text = await asyncio.to_thread(
                                extract_document_text, member_name, member_data
                            )
                            extracted_members.append((member_name, member_text))
                        results = []
                        archive_label = Path(payload["name"]).name
                        for member_name, member_text in extracted_members:
                            results.append(await asyncio.to_thread(
                                rag_store.add_document,
                                f"{archive_label}/{member_name}",
                                member_text,
                                tenant_id=tenant_id,
                            ))
                        return web.json_response(
                            {"archive": archive_label, "indexed": len(results),
                             "documents": results},
                            status=201, headers={"Cache-Control": "no-store"},
                        )
                    extracted = await asyncio.to_thread(
                        extract_document_text, payload["name"], raw
                    )
                else:
                    extracted = payload["text"]
                result = await asyncio.to_thread(
                    rag_store.add_document, payload["name"], extracted,
                    tenant_id=tenant_id,
                )
            except (RAGError, DocumentParseError) as exc:
                raise web.HTTPBadRequest(
                    text=json.dumps({"error": str(exc)[:300]}),
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                ) from exc
            except RuntimeError as exc:
                raise web.HTTPServiceUnavailable(
                    text=json.dumps({"error": str(exc)[:300]}),
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                ) from exc
            return web.json_response(result, status=201,
                                     headers={"Cache-Control": "no-store"})

        if request.path == "/rag/search":
            if request.method != "POST":
                raise web.HTTPMethodNotAllowed(request.method, ["POST"])
            try:
                payload = await request.json()
            except (ValueError, web.HTTPException) as exc:
                raise web.HTTPBadRequest(
                    text='{"error":"invalid JSON body"}',
                    content_type="application/json",
                ) from exc
            if not isinstance(payload, dict) or set(payload) - {"query", "limit"} or "query" not in payload:
                raise web.HTTPBadRequest(
                    text='{"error":"expected query and optional limit"}',
                    content_type="application/json",
                )
            try:
                results = await asyncio.to_thread(
                    rag_store.search, payload["query"], payload.get("limit", 5),
                    tenant_id=tenant_id,
                )
            except RAGError as exc:
                raise web.HTTPBadRequest(
                    text=json.dumps({"error": str(exc)[:300]}),
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                ) from exc
            except RuntimeError as exc:
                raise web.HTTPServiceUnavailable(
                    text=json.dumps({"error": str(exc)[:300]}),
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                ) from exc
            return web.json_response(
                {"results": results}, headers={"Cache-Control": "no-store"}
            )

        if request.path.startswith("/rag/documents/"):
            if request.method != "DELETE":
                raise web.HTTPMethodNotAllowed(request.method, ["DELETE"])
            document_id = request.path.rsplit("/", 1)[-1]
            try:
                deleted = await asyncio.to_thread(rag_store.delete_document, document_id, tenant_id=tenant_id)
            except RAGError as exc:
                raise web.HTTPBadRequest(
                    text=json.dumps({"error": str(exc)[:300]}),
                    content_type="application/json",
                ) from exc
            if not deleted:
                raise web.HTTPNotFound(text='{"error":"document not found"}',
                                        content_type="application/json")
            return web.json_response({"deleted": True},
                                     headers={"Cache-Control": "no-store"})

        if request.path == "/tools/execute":
            if request.method != "POST":
                raise web.HTTPMethodNotAllowed(request.method, ["POST"])
            try:
                payload = await request.json()
            except (ValueError, web.HTTPException) as exc:
                raise web.HTTPBadRequest(
                    text='{"error":"invalid JSON body"}',
                    content_type="application/json",
                ) from exc
            if not isinstance(payload, dict) or set(payload) != {
                "tool_call_id", "name", "arguments"
            }:
                raise web.HTTPBadRequest(
                    text='{"error":"expected tool_call_id, name and arguments"}',
                    content_type="application/json",
                )
            call_id, name = payload.get("tool_call_id"), payload.get("name")
            if not isinstance(call_id, str) or not call_id or len(call_id) > 128:
                raise web.HTTPBadRequest(
                    text='{"error":"invalid tool_call_id"}',
                    content_type="application/json",
                )
            if not isinstance(name, str) or len(name) > 80:
                raise web.HTTPBadRequest(
                    text='{"error":"invalid tool name"}',
                    content_type="application/json",
                )
            if tool_concurrency.locked():
                raise web.HTTPTooManyRequests(
                    text='{"error":"tool executor is busy"}',
                    content_type="application/json",
                    headers={"Retry-After": "2", "Cache-Control": "no-store"},
                )
            await tool_concurrency.acquire()
            try:
                result = await execute_tool_call(
                    name, payload.get("arguments"), request.app["tool_session"],
                )
            except ToolExecutionError as exc:
                raise web.HTTPBadRequest(
                    text=json.dumps({"error": str(exc)[:300]}),
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                ) from exc
            finally:
                tool_concurrency.release()
            return web.json_response(
                {"tool_call_id": call_id, "result": result},
                headers={"Cache-Control": "no-store"},
            )
        if request.method not in _ALLOWED_METHODS:
            raise web.HTTPMethodNotAllowed(request.method, _ALLOWED_METHODS)
        if concurrency.locked():
            raise web.HTTPTooManyRequests(
                text='{"error":"server is busy"}',
                content_type="application/json",
                headers={"Retry-After": "5", "Cache-Control": "no-store"},
            )
        await concurrency.acquire()
        try:
            body = await request.read() if request.can_read_body else None
            target = upstream + request.rel_url.raw_path_qs
            headers = _filtered_headers(request.headers, request=True)
            if tenant_mode and (
                request.path == "/v1" or request.path.startswith("/v1/")
            ):
                # The tenant credential authenticates at the gateway boundary.
                # Forward only the server's upstream credential to llama-server.
                headers["Authorization"] = "Bearer " + api_key
            session: ClientSession = request.app["upstream_session"]
            async with session.request(
                request.method, target, headers=headers, data=body,
                allow_redirects=False,
            ) as upstream_response:
                response_headers = _filtered_headers(upstream_response.headers)
                if upstream_response.headers.get("Content-Type", "").lower().startswith("text/event-stream"):
                    response_headers.setdefault("Cache-Control", "no-cache")
                    response_headers["X-Accel-Buffering"] = "no"
                response_headers.setdefault("X-Content-Type-Options", "nosniff")
                response = web.StreamResponse(
                    status=upstream_response.status,
                    headers=response_headers,
                )
                if request.method == "HEAD":
                    await response.prepare(request)
                    await response.write_eof()
                    return response
                await response.prepare(request)
                async for chunk in upstream_response.content.iter_chunked(64 * 1024):
                    await response.write(chunk)
                await response.write_eof()
                return response
        except web.HTTPException:
            raise
        except (ClientError, asyncio.TimeoutError) as exc:
            raise web.HTTPBadGateway(text='{"error":"upstream unavailable"}',
                                     content_type="application/json") from exc
        finally:
            concurrency.release()

    app = web.Application(
        client_max_size=max_body_bytes,
        middlewares=[security_middleware],
    )
    app.cleanup_ctx.append(session_context)
    app["rag_store"] = rag_store
    app.router.add_route("*", "/{tail:.*}", proxy)
    return app


class GatewayProxy:
    """Run the aiohttp gateway in a managed background thread for notebooks."""

    def __init__(self, upstream_url: str, api_key: str, *, host: str = "127.0.0.1",
                 port: int = 8001, **limits: Any):
        self.upstream_url, self.api_key = upstream_url, api_key
        self.host, self.port, self.limits = host, int(port), limits
        self.base_url = f"http://{self.host}:{self.port}"
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runner: web.AppRunner | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None

    def start(self, timeout: float = 10.0) -> "GatewayProxy":
        if self._thread and self._thread.is_alive():
            return self
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="api-gateway", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            self.stop()
            raise TimeoutError("API gateway did not start in time.")
        if self._error:
            raise RuntimeError("API gateway failed to start.") from self._error
        return self

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)

        async def setup():
            self._runner = web.AppRunner(
                create_gateway_app(self.upstream_url, self.api_key, **self.limits),
                access_log=None,
            )
            await self._runner.setup()
            site = web.TCPSite(self._runner, self.host, self.port)
            await site.start()

        try:
            loop.run_until_complete(setup())
        except BaseException as exc:
            self._error = exc
            # AppRunner.setup may have started cleanup contexts before the
            # TCP site fails to bind. Always unwind those resources first.
            if self._runner is not None:
                try:
                    loop.run_until_complete(self._runner.cleanup())
                except BaseException:
                    pass
            self._ready.set()
            loop.close()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            if self._runner is not None:
                loop.run_until_complete(self._runner.cleanup())
            loop.close()

    def stop(self) -> None:
        loop, thread = self._loop, self._thread
        if loop is None or thread is None or not thread.is_alive():
            return
        if self._runner is not None and loop.is_running():
            future = asyncio.run_coroutine_threadsafe(self._runner.cleanup(), loop)
            try:
                future.result(timeout=10)
            except Exception:
                pass
            loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=12)
        self._thread = None
        self._runner = None
        self._loop = None

