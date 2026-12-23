import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "colab" / "colab-launcher.ipynb"


class ColabNotebookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(NOTEBOOK.read_text(encoding="utf-8"))

    def test_every_code_cell_parses(self):
        for index, cell in enumerate(self.data["cells"]):
            if cell["cell_type"] == "code":
                source = cell["source"]
                if isinstance(source, list):
                    source = "".join(source)
                with self.subTest(cell=index):
                    ast.parse(source)

    def test_runtime_cache_requires_signed_manifest(self):
        source = "\\n".join(
            "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
            for cell in self.data["cells"] if cell["cell_type"] == "code"
        )
        self.assertIn("RUNTIME_MANIFEST_HMAC_KEY", source)
        self.assertIn("find_runtime_backup(DRIVE_ROOT, ARCH, CFG['llama_cpp_commit'], manifest_key=RUNTIME_MANIFEST_KEY)", source)
        self.assertIn("sign_runtime_manifest(runtime_build_dir, RUNTIME_MANIFEST_KEY)", source)
        self.assertIn("PERSIST_BIN_DIR': str(runtime_build_dir)", source)

    def test_authenticated_gateway_enables_safe_tool_execution(self):
        source = "\\n".join(
            "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
            for cell in self.data["cells"] if cell["cell_type"] == "code"
        )
        self.assertIn("GatewayProxy", source)
        self.assertIn("GATEWAY.stop", source)
        self.assertIn("BASE_URL = GATEWAY.base_url", source)

    def test_runtime_searches_for_host_cuda_driver(self):
        source = "\n".join(
            "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
            for cell in self.data["cells"] if cell["cell_type"] == "code"
        )
        self.assertIn("ldconfig", source)
        self.assertIn("libcuda.so.1", source)
        self.assertIn("driver_dirs", source)


if __name__ == "__main__":
    unittest.main()
