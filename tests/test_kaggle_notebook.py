import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "kaggle" / "kaggle-launcher.ipynb"


class KaggleNotebookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(NOTEBOOK.read_text(encoding="utf-8"))

    def test_notebook_schema(self):
        self.assertEqual(self.data["nbformat"], 4)
        self.assertGreaterEqual(len(self.data["cells"]), 10)

    def test_every_code_cell_parses(self):
        for index, cell in enumerate(self.data["cells"]):
            if cell["cell_type"] == "code":
                source = cell["source"]
                if isinstance(source, list):
                    source = "".join(source)
                with self.subTest(cell=index):
                    ast.parse(source)

    def test_kaggle_safety_and_reproducibility_guards(self):
        source = "\n".join(
            "".join(c["source"]) if isinstance(c["source"], list) else c["source"]
            for c in self.data["cells"] if c["cell_type"] == "code"
        )
        self.assertIn("ru.verify_model", source)
        self.assertIn("ru.bin_backup_status", source)
        self.assertIn("startup_deadline", source)
        self.assertIn("SERVICE_TTL_SECONDS", source)
        self.assertIn("HF_RESOLVED_REVISION", source)
        self.assertIn("stage_runtime", source)
        self.assertIn("TOTAL_FREE_MIB", source)
        self.assertIn("REMOTE_SHA256", source)
        self.assertIn("saved_manifests", source)
        self.assertIn("temp_free", source)
        self.assertIn("ldconfig", source)
        self.assertIn("libcuda.so.1", source)
        self.assertIn("driver_dirs", source)
        self.assertIn("stop_server()", source)
        self.assertNotIn("CUDA_VISIBLE_DEVICES'] = '0'", source)
        self.assertNotIn("DRIVE_FILE_ID", source)
        self.assertNotIn("temp_model.unlink", source)


if __name__ == "__main__":
    unittest.main()
