import os
import stat
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tenant_credentials import CredentialError, TenantCredentialStore


class TenantCredentialStoreTests(unittest.TestCase):
    def test_created_token_is_not_stored_and_authenticates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.sqlite3"
            store = TenantCredentialStore(path, "hmac-secret-that-is-at-least-32-characters")
            try:
                created = store.create("tenant_alpha", "laptop")
                self.assertGreaterEqual(len(created["api_key"]), 32)
                self.assertEqual(store.authenticate("Bearer " + created["api_key"]), "tenant_alpha")
                self.assertIsNone(store.authenticate("Bearer " + created["api_key"] + "x"))
                rows = store._db.execute(
                    "SELECT token_digest FROM tenant_credentials"
                ).fetchall()
                self.assertEqual(len(rows), 1)
                self.assertNotIn(created["api_key"], rows[0][0])
                self.assertEqual(len(rows[0][0]), 64)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            finally:
                store.close()

    def test_credentials_persist_across_store_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.sqlite3"
            first = TenantCredentialStore(path, "hmac-secret-that-is-at-least-32-characters")
            created = first.create("tenant_beta")
            first.record_usage("tenant_beta", "inference")
            first.close()
            second = TenantCredentialStore(path, "hmac-secret-that-is-at-least-32-characters")
            try:
                self.assertEqual(second.authenticate("Bearer " + created["api_key"]), "tenant_beta")
                usage = second.usage_summary("tenant_beta")
                self.assertEqual(usage[0]["request_count"], 1)
            finally:
                second.close()

    def test_revoked_credentials_stop_authenticating(self):
        store = TenantCredentialStore(":memory:", "hmac-secret-that-is-at-least-32-characters")
        try:
            created = store.create("tenant_gamma")
            header = "Bearer " + created["api_key"]
            self.assertEqual(store.authenticate(header), "tenant_gamma")
            self.assertTrue(store.revoke(created["credential_id"]))
            self.assertIsNone(store.authenticate(header))
            self.assertFalse(store.revoke(created["credential_id"]))
            listed = store.list_credentials()
            self.assertFalse(listed[0]["active"])
            self.assertIsNotNone(listed[0]["revoked_at"])
        finally:
            store.close()

    def test_invalid_tenant_ids_and_labels_are_rejected(self):
        store = TenantCredentialStore(":memory:", "hmac-secret-that-is-at-least-32-characters")
        try:
            for tenant in ("legacy", "../other", "contains spaces", ""):
                with self.subTest(tenant=tenant), self.assertRaises(CredentialError):
                    store.create(tenant)
            with self.assertRaises(CredentialError):
                store.create("tenant_ok", "x" * 81)
        finally:
            store.close()

    def test_static_credential_import_is_idempotent_and_never_reactivates_revoked_keys(self):
        store = TenantCredentialStore(":memory:", "hmac-secret-that-is-at-least-32-characters")
        token = "existing-static-tenant-key-0123456789abcdef"
        try:
            first = store.import_credential(token, "tenant_import")
            second = store.import_credential(token, "tenant_import")
            self.assertTrue(first["imported"])
            self.assertFalse(second["imported"])
            self.assertEqual(first["credential_id"], second["credential_id"])
            with self.assertRaises(CredentialError):
                store.import_credential(token, "another_tenant")
            self.assertTrue(store.revoke(first["credential_id"]))
            with self.assertRaises(CredentialError):
                store.import_credential(token, "tenant_import")
            self.assertIsNone(store.authenticate("Bearer " + token))
        finally:
            store.close()

    def test_daily_usage_is_aggregated_and_filterable(self):
        store = TenantCredentialStore(":memory:", "hmac-secret-that-is-at-least-32-characters")
        try:
            store.create("tenant_usage")
            store._db.execute(
                "INSERT INTO tenant_usage_daily "
                "(usage_date, tenant_id, category, request_count, last_request_at) "
                "VALUES ('2000-01-01', 'tenant_usage', 'rag', 1, '2000-01-01T00:00:00+00:00')"
            )
            store._db.commit()
            store.record_usage("tenant_usage", "inference")
            self.assertEqual(store.usage_summary(since="2000-01-01", until="2000-01-01"), [])
            store.record_usage("tenant_usage", "inference")
            store.record_usage("tenant_usage", "tools")
            all_rows = store.usage_summary()
            counts = {row["category"]: row["request_count"] for row in all_rows}
            self.assertEqual(counts, {"inference": 2, "tools": 1})
            self.assertEqual(len(store.usage_summary("tenant_usage")), 2)
            self.assertEqual(store.usage_summary("another_tenant"), [])
            with self.assertRaises(CredentialError):
                store.record_usage("tenant_usage", "unknown")
            with self.assertRaises(CredentialError):
                store.usage_summary(since="not-a-date")
        finally:
            store.close()

    def test_audit_events_record_only_route_metadata_and_are_filterable(self):
        store = TenantCredentialStore(":memory:", "hmac-secret-that-is-at-least-32-characters")
        try:
            store.record_audit_event("tenant_audit", "rag", "GET", 200)
            store.record_audit_event("tenant_audit", "rag", "POST", 400)
            events = store.list_audit_events("tenant_audit")
            self.assertEqual(len(events), 2)
            self.assertEqual(events[0]["status_code"], 400)
            self.assertEqual(events[0]["method"], "POST")
            self.assertEqual(events[0]["category"], "rag")
            self.assertNotIn("body", events[0])
            self.assertEqual(store.list_audit_events("other_tenant"), [])
            with self.assertRaises(CredentialError):
                store.record_audit_event("tenant_audit", "rag", "TRACE", 200)
            with self.assertRaises(CredentialError):
                store.list_audit_events(limit=1001)
        finally:
            store.close()

    def test_audit_event_count_is_bounded_per_tenant(self):
        store = TenantCredentialStore(":memory:", "hmac-secret-that-is-at-least-32-characters")
        try:
            with patch("tenant_credentials._MAX_AUDIT_EVENTS_PER_TENANT", 2):
                for method in ("GET", "POST", "DELETE"):
                    store.record_audit_event("tenant_bounded", "rag", method, 200)
            events = store.list_audit_events("tenant_bounded")
            self.assertEqual(len(events), 2)
            self.assertEqual([item["method"] for item in events], ["DELETE", "POST"])
        finally:
            store.close()

    def test_tampered_tenant_identity_fails_closed(self):
        store = TenantCredentialStore(":memory:", "hmac-secret-that-is-at-least-32-characters")
        try:
            created = store.create("tenant_delta")
            digest = store._digest(created["api_key"])
            store._db.execute(
                "UPDATE tenant_credentials SET tenant_id=? WHERE token_digest=?",
                ("../outside", digest),
            )
            store._db.commit()
            self.assertIsNone(store.authenticate("Bearer " + created["api_key"]))
        finally:
            store.close()

    def test_hmac_key_must_be_long(self):
        with self.assertRaises(CredentialError):
            TenantCredentialStore(":memory:", "short")
