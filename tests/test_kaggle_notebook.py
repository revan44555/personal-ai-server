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
        tunnel = next(source for source in sources if "open_tunnel(" in source)
        self.assertIn("open_tunnel(PUBLIC_BASE_URL, CLIENT_API_KEY", tunnel)
        self.assertIn("LLAMA.on_stop.append(TUNNEL.stop)", tunnel)
        self.assertIn("LLAMA.on_stop.append(GATEWAY.stop)", next(source for source in sources if "GatewayProxy(" in source))
        # A missing Worker secret must not take down a working tunnel.
        self.assertNotIn("raise RuntimeError(\"TUNNEL_UPDATE_SECRET", tunnel)
        self.assertNotIn("print(API_KEY)", tunnel)
        self.assertNotIn("print(str(API_KEY))", tunnel)

    def test_cloudflare_tunnel_cell_follows_api_smoke_test(self):
        cells = self.data["cells"]
        smoke_index = next(i for i, cell in enumerate(cells)
                           if "API smoke test: BAŞLADI" in
                           ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        tunnel_index = next(i for i, cell in enumerate(cells)
                            if "open_tunnel(" in
                            ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        shutdown_index = next(i for i, cell in enumerate(cells)
                              if "## 7. Dayandırma və saxlanma" in
                              ("".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]))
        self.assertLess(smoke_index, tunnel_index)
        self.assertLess(tunnel_index, shutdown_index)

    def test_authenticated_gateway_routes_public_traffic_and_tool_calls(self):
        sources = [
            "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
            for cell in self.data["cells"] if cell["cell_type"] == "code"
        ]
        gateway = next(source for source in sources if "GatewayProxy(" in source)
        tunnel = next(source for source in sources if "open_tunnel(" in source)
        self.assertIn("BASE_URL = GATEWAY.base_url", gateway)
        self.assertIn("LLAMA.on_stop.append(GATEWAY.stop)", gateway)
        self.assertIn("open_tunnel(PUBLIC_BASE_URL", tunnel)

    def test_runtime_cache_requires_out_of_band_manifest_key(self):
        sources = [
            "".join(cell["source"]) if isinstance(cell["source"], list) else cell["source"]
            for cell in self.data["cells"] if cell["cell_type"] == "code"
        ]
        setup = next(source for source in sources if "RUNTIME_MANIFEST_HMAC_KEY" in source)
        runtime = next(source for source in sources if "def validate_runtime(" in source)
        self.assertIn("UserSecretsClient().get_secret", setup)
        self.assertIn("sign_runtime_manifest", runtime)
        self.assertIn("require_signature=require_signature", runtime)
        self.assertIn("and RUNTIME_MANIFEST_KEY", runtime)

    def test_kaggle_safety_and_reproducibility_guards(self):
        source = "\n".join(
            "".join(c["source"]) if isinstance(c["source"], list) else c["source"]
            for c in self.data["cells"] if c["cell_type"] == "code"
        )
        self.assertIn("ru.verify_model", source)
        self.assertIn("ru.bin_backup_status", source)
        self.assertIn("start_with_fallback(", source)
        self.assertIn("LLAMA.stop_after(", source)
        self.assertIn("HF_RESOLVED_REVISION", source)
        self.assertIn("stage_runtime", source)
        self.assertIn("TOTAL_FREE_MIB", source)
        self.assertIn("REMOTE_SHA256", source)
        self.assertIn("saved_manifests", source)
        self.assertIn("temp_free", source)
        self.assertIn("ldconfig", source)
        self.assertIn("libcuda.so.1", source)
        self.assertIn("driver_dirs", source)
        self.assertIn("LLAMA.stop()", source)
        self.assertNotIn("CUDA_VISIBLE_DEVICES'] = '0'", source)
        self.assertNotIn("DRIVE_FILE_ID", source)
        self.assertNotIn("temp_model.unlink", source)


if __name__ == "__main__":
    unittest.main()
