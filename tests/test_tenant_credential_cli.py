import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "manage_tenant_credentials.py"
sys.path.insert(0, str(ROOT / "scripts"))
from tenant_credentials import TenantCredentialStore


class TenantCredentialCLITests(unittest.TestCase):
    def test_add_list_usage_and_revoke_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "tenant-credentials.sqlite3")
            env = dict(os.environ)
            env["TENANT_CREDENTIAL_HMAC_KEY"] = "cli-hmac-key-that-is-at-least-32-characters"

            def run(*args):
                return subprocess.run(
                    [sys.executable, str(SCRIPT), "--db", db_path, *args],
                    env=env, text=True, capture_output=True, check=False,
                )

            added = run("add", "--tenant", "tenant_cli", "--label", "test client")
            self.assertEqual(added.returncode, 0, added.stderr)
            created = json.loads(added.stdout)
            token = created["api_key"]
            self.assertGreaterEqual(len(token), 32)

            listed = run("list", "--tenant", "tenant_cli")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertNotIn(token, listed.stdout)
            self.assertIn(created["credential_id"], listed.stdout)

            store = TenantCredentialStore(db_path, env["TENANT_CREDENTIAL_HMAC_KEY"])
            try:
                store.record_usage("tenant_cli", "inference")
                store.record_audit_event("tenant_cli", "inference", "POST", 200)
            finally:
                store.close()
            audit = run("audit", "--tenant", "tenant_cli")
            self.assertEqual(audit.returncode, 0, audit.stderr)
            self.assertIn('"status_code": 200', audit.stdout)
            usage = run("usage", "--tenant", "tenant_cli")
            self.assertEqual(usage.returncode, 0, usage.stderr)
            self.assertIn('"request_count": 1', usage.stdout)

            revoked = run("revoke", created["credential_id"])
            self.assertEqual(revoked.returncode, 0, revoked.stderr)
            verify = TenantCredentialStore(db_path, env["TENANT_CREDENTIAL_HMAC_KEY"])
            try:
                self.assertIsNone(verify.authenticate("Bearer " + token))
            finally:
                verify.close()

            imported_token = "existing-static-map-key-0123456789abcdef"
            env["TENANT_API_KEYS_JSON"] = json.dumps({
                imported_token: "tenant_migrated",
            })
            imported = run("import-env")
            self.assertEqual(imported.returncode, 0, imported.stderr)
            self.assertNotIn(imported_token, imported.stdout)
            self.assertIn('"imported_count": 1', imported.stdout)
            repeated = run("import-env")
            self.assertEqual(repeated.returncode, 0, repeated.stderr)
            self.assertIn('"already_present_count": 1', repeated.stdout)
            verify_import = TenantCredentialStore(db_path, env["TENANT_CREDENTIAL_HMAC_KEY"])
            try:
                self.assertEqual(
                    verify_import.authenticate("Bearer " + imported_token),
                    "tenant_migrated",
                )
            finally:
                verify_import.close()


if __name__ == "__main__":
    unittest.main()
