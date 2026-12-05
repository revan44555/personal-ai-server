import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "scripts" / "cuda_driver_library.sh"


class CudaDriverLibraryTests(unittest.TestCase):
    def run_helper(self, function, cuda_root, extra_env=None):
        env = os.environ.copy()
        env.pop("CUDA_DRIVER_LIBRARY_PATH", None)
        env.pop("CUDA_DRIVER_RUNTIME_LIBRARY_PATH", None)
        env["CUDA_DRIVER_SEARCH_SYSTEM"] = "0"
        if extra_env:
            env.update(extra_env)
        command = f'source "{HELPER}"; {function} "{cuda_root}"'
        return subprocess.run(
            ["bash", "-c", command],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def touch(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test library")
        return path

    def test_prefers_toolkit_stub_for_linking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stub = self.touch(root / "targets/x86_64-linux/lib/stubs/libcuda.so")
            compat = self.touch(root / "compat/libcuda.so")
            result = self.run_helper("resolve_cuda_driver_library", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip()), stub.resolve())
            self.assertNotEqual(Path(result.stdout.strip()), compat.resolve())

    def test_falls_back_to_explicit_driver_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            driver = self.touch(root / "host/libcuda.so")
            result = self.run_helper(
                "resolve_cuda_driver_library",
                root,
                {"CUDA_DRIVER_LIBRARY_PATH": str(driver)},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip()), driver.resolve())

    def test_uses_compat_library_as_last_link_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compat = self.touch(root / "compat/libcuda.so")
            result = self.run_helper("resolve_cuda_driver_library", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip()), compat.resolve())

    def test_runtime_resolution_never_returns_stub_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.touch(root / "targets/x86_64-linux/lib/stubs/libcuda.so")
            runtime = self.touch(root / "compat/libcuda.so.1")
            result = self.run_helper("resolve_cuda_driver_runtime_dir", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip()), runtime.parent.resolve())
            self.assertNotIn("stubs", result.stdout)

    def test_missing_link_library_fails_with_actionable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_helper("resolve_cuda_driver_library", tmp)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("libcuda.so not found", result.stderr)

    def test_missing_runtime_library_fails_with_actionable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_helper("resolve_cuda_driver_runtime_dir", tmp)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("libcuda.so.1 not found", result.stderr)


if __name__ == "__main__":
    unittest.main()
