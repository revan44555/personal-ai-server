import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "smoke_test.py"


def make_handler(content, seen):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen.append(("GET", self.path, self.headers.get("Authorization")))
            if self.path == "/health":
                self._send({"status": "ok"})
            elif self.path == "/v1/models":
                self._send({"data": [{"id": "gemma-4-E4B-it"}]})
            else:
                self.send_error(404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            self.rfile.read(length)
            seen.append(("POST", self.path, self.headers.get("Authorization")))
            self._send({"choices": [{"message": {"content": content}}]})

    return Handler


class SmokeTestScript(unittest.TestCase):
    def run_against(self, content, api_key=""):
        seen = []
        server = HTTPServer(("127.0.0.1", 0), make_handler(content, seen))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = dict(os.environ, BASE_URL=f"http://127.0.0.1:{server.server_port}", LLAMA_API_KEY=api_key)
            proc = subprocess.run([sys.executable, str(SCRIPT)], env=env, text=True, capture_output=True, timeout=60)
        finally:
            server.shutdown()
            server.server_close()
        return proc, seen

    def test_passes_with_non_empty_reply(self):
        proc, _ = self.run_against("hello")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Chat Completions: OK", proc.stdout)

    def test_fails_on_empty_reply(self):
        proc, _ = self.run_against("   ")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("empty completion", proc.stderr)

    def test_sends_bearer_token_when_configured(self):
        proc, seen = self.run_against("hi", api_key="secret123")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        protected = [auth for _, path, auth in seen if path != "/health"]
        self.assertEqual(len(protected), 2)
        self.assertTrue(all(auth == "Bearer secret123" for auth in protected))


if __name__ == "__main__":
    unittest.main()
