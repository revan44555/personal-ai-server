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

    def test_drive_model_cache_hit_skips_reupload(self):
        cell = self.data["cells"][5]
        source = cell["source"]
        if isinstance(source, list):
            source = "".join(source)
        self.assertIn("drive_model_cache_hit = False", source)
        self.assertIn("drive_model_cache_hit = True", source)
        self.assertIn("if DRIVE is not None and not drive_model_cache_hit:", source)
        self.assertIn("Google Drive HIT; skipping model and metadata re-upload", source)
        self.assertIn('source_info.get("source") != "kaggle-input"', source)
        self.assertIn("skipping duplicate model upload to Google Drive", source)

    def test_kaggle_input_is_preferred_over_drive_cache(self):
        model = self.data["cells"][5]["source"]
        model = "".join(model) if isinstance(model, list) else model
        self.assertLess(model.index('ru.find_model_candidates("/kaggle/input", MODEL_FILE)'),
                        model.index("if LOCAL_MODEL is None and DRIVE is not None"))
        runtime = self.data["cells"][7]["source"]
        runtime = "".join(runtime) if isinstance(runtime, list) else runtime
        self.assertLess(runtime.index('Path("/kaggle/input").rglob("build-info.json")'),
                        runtime.index("if DRIVE is not None and valid_runtime is None"))

    def test_progress_updates_in_place(self):
        cache = (ROOT / "scripts" / "google_drive_cache.py").read_text(encoding="utf-8")
        self.assertIn("sys.stdout.write(line)", cache)
        self.assertIn("MiB/s", cache)
        self.assertIn("ETA", cache)
        runtime = (ROOT / "scripts" / "runtime_utils.py").read_text(encoding="utf-8")
        self.assertIn("sys.stdout.write(", runtime)
        self.assertIn("MiB/s", runtime)

    def test_cuda_build_progress_uses_single_live_display(self):
        cell = self.data["cells"][7]
        source = cell["source"]
        source = "".join(source) if isinstance(source, list) else source
        self.assertIn("display(render_build_progress(), display_id=True)", source)
        self.assertIn("progress_view.update(render_build_progress())", source)
        self.assertIn("cuda-stripes", source)
        self.assertIn("build_log.read_text(errors=\"ignore\")[-20000:]", source)
        self.assertNotIn("print(fresh", source)
        self.assertNotIn("son build logları yuxarıda", source)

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
