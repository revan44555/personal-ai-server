import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from runtime_manifest import _atomic_write, sign_runtime_manifest, verify_runtime_manifest


class RuntimeManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "build-info.json").write_text(json.dumps({
            "llama_cpp_commit": "a" * 40,
            "cuda_architectures": ["75"],
            "sha256": {"llama-server": "b" * 64},
        }), encoding="utf-8")
        self.key = "test-runtime-key-" + ("x" * 40)
        self.now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_atomic_write_replaces_file_without_predictable_temp_path(self):
        target = self.root / "build-info.json"
        target.write_bytes(b"old")
        _atomic_write(target, b"new payload")
        self.assertEqual(target.read_bytes(), b"new payload")
        self.assertEqual(list(self.root.glob(".build-info.json.*.tmp")), [])

    def test_sign_and_verify(self):
        sign_runtime_manifest(self.root, self.key, now=self.now)
        ok, reason = verify_runtime_manifest(self.root, self.key, now=self.now)
        self.assertTrue(ok, reason)
        self.assertTrue((self.root / "build-info.sig.json").is_file())

    def test_wrong_key_is_rejected(self):
        sign_runtime_manifest(self.root, self.key, now=self.now)
        ok, reason = verify_runtime_manifest(self.root, "different-key-" + ("y" * 40), now=self.now)
        self.assertFalse(ok)
        self.assertIn("different key", reason)

    def test_manifest_tampering_is_rejected(self):
        sign_runtime_manifest(self.root, self.key, now=self.now)
        with (self.root / "build-info.json").open("ab") as handle:
            handle.write(b" ")
        ok, reason = verify_runtime_manifest(self.root, self.key, now=self.now)
        self.assertFalse(ok)
        self.assertIn("SHA-256", reason)

    def test_signature_tampering_is_rejected(self):
        sign_runtime_manifest(self.root, self.key, now=self.now)
        sidecar_path = self.root / "build-info.sig.json"
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        sidecar["signature"] = "0" * 64
        sidecar_path.write_text(json.dumps(sidecar), encoding="utf-8")
        ok, reason = verify_runtime_manifest(self.root, self.key, now=self.now)
        self.assertFalse(ok)
        self.assertIn("authentication failed", reason)

    def test_expired_manifest_is_rejected(self):
        sign_runtime_manifest(self.root, self.key, validity_days=1, now=self.now)
        ok, reason = verify_runtime_manifest(
            self.root, self.key, now=self.now + timedelta(days=2)
        )
        self.assertFalse(ok)
        self.assertIn("expired", reason)

    def test_missing_signature_is_rejected(self):
        ok, reason = verify_runtime_manifest(self.root, self.key, now=self.now)
        self.assertFalse(ok)
        self.assertIn("signature file is missing", reason)

    def test_short_key_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "at least 32 bytes"):
            sign_runtime_manifest(self.root, "short")


if __name__ == "__main__":
    unittest.main()
