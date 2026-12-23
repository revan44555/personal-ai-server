import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import runtime_utils as ru
from runtime_manifest import sign_runtime_manifest  # noqa: E402

COMMIT = "45b8962622cd60fd84454822e4ceb8744eb6a875"


def make_elf(path):
    path.write_bytes(b"\x7fELF" + b"\x00" * 128)
    if path.name == "llama-server":
        path.chmod(0o755)


def make_backup(directory, arch="75", commit=COMMIT, with_info=True):
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    for name in ru.REQUIRED_BIN_FILES:
        make_elf(d / name)
    if with_info:
        import hashlib
        hashes = {n: hashlib.sha256((d / n).read_bytes()).hexdigest() for n in ru.REQUIRED_BIN_FILES}
        (d / ru.BUILD_INFO_NAME).write_text(json.dumps({
            "cuda_arch": arch, "cuda_architectures": [arch],
            "llama_cpp_commit": commit, "sha256": hashes,
        }))
    return d


class ArchTests(unittest.TestCase):
    def test_conversion(self):
        self.assertEqual(ru.arch_from_compute_cap("7.5"), "75")
        self.assertEqual(ru.arch_from_compute_cap("8.6"), "86")

    def test_rejects_malformed_compute_cap(self):
        for value in ("75", "7.50", "x.y", "", "8"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ru.arch_from_compute_cap(value)


class BackupStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_directory(self):
        ok, _ = ru.bin_backup_status(self.root / "nope", "75", COMMIT)
        self.assertFalse(ok)

    def test_missing_library(self):
        d = make_backup(self.root / "b")
        (d / "libggml-cuda.so.1").unlink()
        ok, reason = ru.bin_backup_status(d, "75", COMMIT)
        self.assertFalse(ok)
        self.assertIn("libggml-cuda.so.1", reason)

    def test_non_elf_file_rejected(self):
        d = make_backup(self.root / "b")
        (d / "libggml-cuda.so.1").write_bytes(b"not an ELF")
        ok, reason = ru.bin_backup_status(d, "75", COMMIT)
        self.assertFalse(ok)
        self.assertIn("ELF", reason)

    def test_missing_marker_rejected(self):
        d = make_backup(self.root / "b", with_info=False)
        ok, reason = ru.bin_backup_status(d, "75", COMMIT)
        self.assertFalse(ok)
        self.assertIn("build-info.json", reason)

    def test_wrong_arch_and_commit_rejected(self):
        d = make_backup(self.root / "b", arch="75")
        self.assertFalse(ru.bin_backup_status(d, "80", COMMIT)[0])
        self.assertFalse(ru.bin_backup_status(d, "75", "0" * 40)[0])

    def test_manifest_hash_mismatch_rejected(self):
        d = make_backup(self.root / "b")
        (d / "llama-server").write_bytes(b"\x7fELF" + b"changed")
        ok, reason = ru.bin_backup_status(d, "75", COMMIT)
        self.assertFalse(ok)
        self.assertIn("hash mismatch", reason)

    def test_multi_arch_manifest(self):
        d = make_backup(self.root / "b")
        info = json.loads((d / "build-info.json").read_text())
        info["cuda_architectures"] = ["75", "86"]
        (d / "build-info.json").write_text(json.dumps(info))
        self.assertTrue(ru.bin_backup_status(d, "86", COMMIT)[0])

    def test_signed_runtime_manifest_is_required_and_verified(self):
        d = make_backup(self.root / "signed")
        key = "k" * 43
        sign_runtime_manifest(d, key)
        self.assertTrue(ru.bin_backup_status(
            d, "75", COMMIT, require_hashes=True,
            require_signature=True, manifest_key=key,
        )[0])
        self.assertFalse(ru.bin_backup_status(
            d, "75", COMMIT, require_hashes=True,
            require_signature=True, manifest_key="x" * 43,
        )[0])

    def test_unsigned_runtime_manifest_is_rejected_when_signature_required(self):
        d = make_backup(self.root / "unsigned")
        ok, reason = ru.bin_backup_status(
            d, "75", COMMIT, require_hashes=True,
            require_signature=True, manifest_key="k" * 43,
        )
        self.assertFalse(ok)
        self.assertIn("signature file is missing", reason)

    def test_missing_hash_manifest_rejected_when_required(self):
        d = make_backup(self.root / "b")
        info = json.loads((d / "build-info.json").read_text())
        info.pop("sha256")
        (d / "build-info.json").write_text(json.dumps(info))
        ok, reason = ru.bin_backup_status(d, "75", COMMIT, require_hashes=True)
        self.assertFalse(ok)
        self.assertIn("SHA-256", reason)

    def test_read_only_runtime_file_can_be_validated_before_staging(self):
        d = make_backup(self.root / "b")
        os.chmod(d / "llama-server", 0o444)
        self.assertTrue(ru.bin_backup_status(d, "75", COMMIT, require_hashes=True)[0])

    def test_valid_backup_accepted(self):
        d = make_backup(self.root / "b")
        self.assertTrue(ru.bin_backup_status(d, "75", COMMIT, require_hashes=True)[0])


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.model = self.root / "m.gguf"
        self.model.write_bytes(b"GGUF" + b"A" * 100)
        self.digest = ru.sha256_file(self.model)

    def tearDown(self):
        self.tmp.cleanup()

    def test_too_small_rejected(self):
        with self.assertRaises(ValueError):
            ru.verify_model(self.model, min_bytes=1000)

    def test_invalid_magic_rejected(self):
        self.model.write_bytes(b"NOPE" + b"A" * 100)
        with self.assertRaisesRegex(ValueError, "GGUF"):
            ru.verify_model(self.model, 10, self.digest)

    def test_pinned_hash_accepted_and_rejected(self):
        digest, _ = ru.verify_model(self.model, 10, self.digest)
        self.assertEqual(digest, self.digest)
        with self.assertRaisesRegex(ValueError, "sha256 mismatch"):
            ru.verify_model(self.model, 10, "0" * 64)

    def test_manifest_can_be_outside_read_only_model_dir(self):
        manifest = self.root / "writable" / "model.sha256"
        ru.verify_model(self.model, 10, manifest_path=manifest)
        self.assertTrue(manifest.is_file())
        ru.verify_model(self.model, 10, manifest_path=manifest)

    def test_first_use_mismatch_rejected(self):
        manifest = self.root / "manifest.sha256"
        ru.verify_model(self.model, 10, manifest_path=manifest)
        self.model.write_bytes(b"GGUF" + b"B" * 100)
        with self.assertRaises(ValueError):
            ru.verify_model(self.model, 10, manifest_path=manifest)


class DiscoveryTests(unittest.TestCase):
    def test_model_candidates_are_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "z").mkdir()
            (root / "a").mkdir()
            (root / "z" / "m.gguf").touch()
            (root / "a" / "m.gguf").touch()
            found = ru.find_model_candidates(root, "m.gguf")
            self.assertEqual(found, sorted(found, key=lambda p: (len(p.parts), str(p).lower())))

    def test_disk_space_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok, free = ru.check_disk_space(tmp, 1)
            self.assertTrue(ok)
            self.assertGreater(free, 0)



class RuntimeStagingTests(unittest.TestCase):
    def test_stage_runtime_replaces_stale_destination_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = make_backup(root / "source")
            destination = root / "active"
            destination.mkdir()
            (destination / "stale.so").write_text("stale")
            ru.stage_runtime(source, destination)
            self.assertTrue((destination / "build-info.json").is_file())
            self.assertFalse((destination / "stale.so").exists())
            self.assertFalse(destination.with_name("active.old").exists())

    def test_ensure_executables_restores_server_permission_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_elf(root / "llama-server")
            os.chmod(root / "llama-server", 0o444)
            metadata = root / "build-info.json"
            metadata.write_text("{}")
            os.chmod(metadata, 0o444)
            signature = root / "runtime-manifest.json"
            signature.write_text("{}")
            os.chmod(signature, 0o444)
            changed = ru.ensure_executables(root)
            self.assertEqual(changed, ["llama-server"])
            self.assertTrue(os.access(root / "llama-server", os.X_OK))
            self.assertFalse(os.access(metadata, os.X_OK))
            self.assertFalse(os.access(signature, os.X_OK))


class ConfigTests(unittest.TestCase):
    def test_repository_config_loads(self):
        cfg = ru.load_config(Path(__file__).resolve().parents[1] / "config" / "model-config.json")
        self.assertEqual(cfg["llama_cpp_commit"], COMMIT)
        self.assertEqual(cfg["model_file"], "gemma-4-E4B-it-Q4_K_M.gguf")


    def test_rejects_invalid_context_fallback(self):
        base = {
            "model_name": "m", "hf_repo_id": "a/b", "hf_revision": "a" * 40,
            "model_file": "m.gguf", "min_model_bytes": 1, "context_length": 4096,
            "context_fallback": 4096, "port": 8000, "llama_cpp_commit": COMMIT,
            "repo_ref": "main", "drive_root": "x",
        }
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            for value in (True, 255, 4096, "2048"):
                cfg = {**base, "context_fallback": value}
                p.write_text(json.dumps(cfg))
                with self.subTest(value=value), self.assertRaises(ValueError):
                    ru.load_config(p)

    def test_accepts_valid_context_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {
                "model_name": "m", "hf_repo_id": "a/b", "hf_revision": "a" * 40,
                "model_file": "m.gguf", "min_model_bytes": 1, "context_length": 4096,
                "context_fallback": 2048, "port": 8000, "llama_cpp_commit": COMMIT,
                "repo_ref": "main", "drive_root": "x", "service_ttl_minutes": 55,
            }
            p = Path(tmp) / "config.json"
            p.write_text(json.dumps(cfg))
            self.assertEqual(ru.load_config(p)["context_fallback"], 2048)

    def test_rejects_invalid_service_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {
                "model_name": "m", "hf_repo_id": "a/b", "hf_revision": "a" * 40,
                "model_file": "m.gguf", "min_model_bytes": 1, "context_length": 4096,
                "port": 8000, "llama_cpp_commit": COMMIT, "repo_ref": "main", "drive_root": "x",
                "service_ttl_minutes": 0,
            }
            p = Path(tmp) / "config.json"
            p.write_text(json.dumps(cfg))
            with self.assertRaisesRegex(ValueError, "service_ttl_minutes"):
                ru.load_config(p)

    def test_rejects_invalid_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {
                "model_name": "m", "hf_repo_id": "a/b", "hf_revision": "main",
                "model_file": "m.gguf", "min_model_bytes": 1, "context_length": 4096,
                "port": 8000, "llama_cpp_commit": "main", "repo_ref": "main", "drive_root": "x",
            }
            p = Path(tmp) / "config.json"
            p.write_text(json.dumps(cfg))
            with self.assertRaises(ValueError):
                ru.load_config(p)


if __name__ == "__main__":
    unittest.main()
