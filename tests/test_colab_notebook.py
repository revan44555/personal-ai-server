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
