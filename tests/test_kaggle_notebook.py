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

    def test_model_loading_never_uses_google_drive(self):
        model = self.data["cells"][5]["source"]
        model = "".join(model) if isinstance(model, list) else model
        self.assertIn('ru.find_model_candidates("/kaggle/input", MODEL_FILE)', model)
        self.assertIn("hf_hub_download(", model)
        self.assertIn("Model storage: Kaggle Input / Hugging Face only", model)
        self.assertNotIn("DRIVE", model)
        self.assertNotIn("model_folder_id", model)
        self.assertNotIn("upload_file", model)
        self.assertNotIn("download_named", model)

    def test_kaggle_input_model_fast_path_precedes_hugging_face_metadata(self):
        model = self.data["cells"][5]["source"]
        model = "".join(model) if isinstance(model, list) else model
        self.assertLess(model.index('ru.find_model_candidates("/kaggle/input", MODEL_FILE)'),
                        model.index('HfApi().model_info'))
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

    def test_cloudflare_tunnel_requires_api_key_and_checks_public_api(self):
        sources = [
            "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
            for cell in self.data["cells"] if cell["cell_type"] == "code"
        ]
        tunnel = next(source for source in sources if "CLOUDFLARED = Path(" in source)
        self.assertIn('if not API_KEY or not str(API_KEY).strip():', tunnel)
        self.assertIn('"--url", BASE_URL', tunnel)
        self.assertIn('"--protocol", "http2"', tunnel)
        self.assertIn('candidate_url + "/v1/models"', tunnel)
        self.assertIn('headers=auth_headers', tunnel)
        self.assertIn('unauthenticated_local.status_code != 401', tunnel)
        self.assertIn('unauthenticated_remote.status_code != 401', tunnel)
        server_cell = next(
            "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
            for cell in self.data["cells"]
            if "SERVER_PROC = subprocess.Popen(args" in
            ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"])
        )
        self.assertIn('args += ["--api-key-file", str(API_KEY_FILE)]', server_cell)
        self.assertIn('API_KEY_FILE.chmod(0o600)', server_cell)
        self.assertIn('API_KEY_FILE.unlink(missing_ok=True)', server_cell)
        self.assertNotIn('args += ["--api-key", API_KEY]', server_cell)
        self.assertIn("def stop_tunnel():", tunnel)
        self.assertIn("_BASE_STOP_SERVER = stop_server", tunnel)
        self.assertNotIn("print(API_KEY)", tunnel)
        self.assertNotIn("print(str(API_KEY))", tunnel)


    def test_openai_compatibility_checks_run_before_tunnel(self):
        cells = self.data["cells"]
        smoke_index = next(i for i, cell in enumerate(cells)
                           if "openai_compat_check.py" in
                           ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        tunnel_index = next(i for i, cell in enumerate(cells)
                            if "CLOUDFLARED = Path(" in
                            ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        smoke = "".join(cells[smoke_index]["source"])
        self.assertLess(smoke_index, tunnel_index)
        self.assertIn('"--base-url", BASE_URL', smoke)
        self.assertIn('"--model", CFG["model_name"]', smoke)
        self.assertIn('compat_env["OPENAI_COMPAT_API_KEY"] = str(API_KEY)', smoke)
        self.assertIn("check=True", smoke)

    def test_cloudflare_tunnel_cell_follows_api_smoke_test(self):
        cells = self.data["cells"]
        smoke_index = next(i for i, cell in enumerate(cells)
                           if "OpenAI-compatible API checks: BAŞLADI" in
                           ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        tunnel_index = next(i for i, cell in enumerate(cells)
                            if "CLOUDFLARED = Path(" in
                            ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        shutdown_index = next(i for i, cell in enumerate(cells)
                              if "## 7. Dayandırma və saxlanma" in
                              ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        self.assertLess(smoke_index, tunnel_index)
        self.assertLess(tunnel_index, shutdown_index)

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
