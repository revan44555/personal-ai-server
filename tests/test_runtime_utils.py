import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import runtime_utils as ru  # noqa: E402

COMMIT = "45b8962622cd60fd84454822e4ceb8744eb6a875"


def make_backup(directory, arch="75", commit=COMMIT, with_info=True):
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    for name in ru.REQUIRED_BIN_FILES:
        (d / name).write_bytes(b"x")
    if with_info:
        (d / ru.BUILD_INFO_NAME).write_text(json.dumps({"cuda_arch": arch, "llama_cpp_commit": commit}))
    return d


class ArchTests(unittest.TestCase):
    def test_conversion(self):
        self.assertEqual(ru.arch_from_compute_cap("7.5"), "75")
        self.assertEqual(ru.arch_from_compute_cap("8.6"), "86")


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

    def test_missing_marker_means_incomplete(self):
        d = make_backup(self.root / "b", with_info=False)
        ok, reason = ru.bin_backup_status(d, "75", COMMIT)
        self.assertFalse(ok)
        self.assertIn("build-info.json", reason)

    def test_wrong_gpu_architecture_rejected(self):
        d = make_backup(self.root / "b", arch="75")
        ok, reason = ru.bin_backup_status(d, "80", COMMIT)
        self.assertFalse(ok)
        self.assertIn("sm_80", reason)

    def test_wrong_commit_rejected(self):
        d = make_backup(self.root / "b", commit="0" * 40)
        ok, _ = ru.bin_backup_status(d, "75", COMMIT)
        self.assertFalse(ok)

    def test_valid_backup_accepted(self):
        d = make_backup(self.root / "b")
        ok, _ = ru.bin_backup_status(d, "75", COMMIT)
        self.assertTrue(ok)


class VerifyModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.model = Path(self.tmp.name) / "m.gguf"
        self.model.write_bytes(b"A" * 100)
        self.digest = ru.sha256_file(self.model)

    def tearDown(self):
        self.tmp.cleanup()

    def test_too_small_rejected(self):
        with self.assertRaises(ValueError):
            ru.verify_model(self.model, min_bytes=1000)

    def test_pinned_hash_accepted_and_rejected(self):
        digest, note = ru.verify_model(self.model, 10, self.digest)
        self.assertEqual(digest, self.digest)
        self.assertIn("expected_sha256", note)
        with self.assertRaises(ValueError):
            ru.verify_model(self.model, 10, "0" * 64)

    def test_first_use_records_and_later_mismatch_is_rejected(self):
        ru.verify_model(self.model, 10, None)
        sidecar = self.model.with_name("m.gguf.sha256")
        self.assertTrue(sidecar.is_file())
        ru.verify_model(self.model, 10, None)  # same file: accepted
        self.model.write_bytes(b"B" * 100)  # changed file: rejected
        with self.assertRaises(ValueError):
            ru.verify_model(self.model, 10, None)


class FindBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_legacy_flat_bin_used_on_t4(self):
        make_backup(self.root / "bin", with_info=False)
        found, reason = ru.find_runtime_backup(self.root, "75", COMMIT)
        self.assertEqual(found, self.root / "bin")
        self.assertIn("existing bin/", reason)

    def test_legacy_flat_bin_not_used_on_other_gpu(self):
        make_backup(self.root / "bin", with_info=False)
        found, _ = ru.find_runtime_backup(self.root, "80", COMMIT)
        self.assertIsNone(found)

    def test_legacy_incomplete_not_used(self):
        d = make_backup(self.root / "bin", with_info=False)
        (d / "libmtmd.so.1").unlink()
        found, _ = ru.find_runtime_backup(self.root, "75", COMMIT)
        self.assertIsNone(found)

    def test_valid_sm_directory_preferred(self):
        make_backup(self.root / "bin", with_info=False)
        make_backup(self.root / "bin" / "sm75")
        found, _ = ru.find_runtime_backup(self.root, "75", COMMIT)
        self.assertEqual(found, self.root / "bin" / "sm75")

    def test_nothing_usable(self):
        found, reason = ru.find_runtime_backup(self.root, "75", COMMIT)
        self.assertIsNone(found)
        self.assertIn("no usable backup", reason)


class ExecutableTests(unittest.TestCase):
    def test_binaries_get_execute_bit_and_libraries_do_not(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "llama-server").write_bytes(b"x")
            (d / "libggml.so.1").write_bytes(b"x")
            os.chmod(d / "llama-server", 0o644)
            os.chmod(d / "libggml.so.1", 0o644)
            changed = ru.ensure_executables(d)
            self.assertEqual(changed, ["llama-server"])
            self.assertTrue(os.stat(d / "llama-server").st_mode & 0o111)
            self.assertFalse(os.stat(d / "libggml.so.1").st_mode & 0o111)


class ConfigTests(unittest.TestCase):
    def test_repository_config_loads(self):
        cfg = ru.load_config(Path(__file__).resolve().parents[1] / "config" / "model-config.json")
        self.assertEqual(cfg["llama_cpp_commit"], COMMIT)
        self.assertEqual(cfg["model_file"], "gemma-4-E4B-it-Q4_K_M.gguf")


if __name__ == "__main__":
    unittest.main()
