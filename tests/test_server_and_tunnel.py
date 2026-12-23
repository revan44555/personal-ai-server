import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import runtime_utils as ru
import server
import tunnel

CFG = {"model_name": "m", "port": 8000, "context_length": 4096}


class FakeProcess:
    pid = 1

    def __init__(self):
        self.alive = True

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.alive = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.alive = False


class ServerTests(unittest.TestCase):
    def make(self, tmp, key="secret-key"):
        return server.LlamaServer(CFG, "bin", "model", Path(tmp) / "s.log", api_key=key,
                                  key_file=Path(tmp) / "key")

    def start(self, instance):
        with mock.patch.object(server, "port_in_use", return_value=False), \
             mock.patch.object(server.subprocess, "Popen", return_value=FakeProcess()) as popen, \
             mock.patch.object(instance, "_wait_healthy"):
            instance.start()
        return popen.call_args[0][0]

    def test_args_bind_loopback_and_never_contain_the_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            instance = self.make(tmp)
            args = self.start(instance)
            self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
            self.assertNotIn("secret-key", " ".join(args))
            self.assertNotIn("--api-key", args)
            self.assertIn("--metrics", args)
            self.assertEqual(Path(args[args.index("--path") + 1]).name, "web")
            self.assertEqual(stat.S_IMODE(os.stat(instance.key_file).st_mode), 0o600)
            instance.stop()
            self.assertFalse(instance.key_file.exists())

    def test_stop_runs_hooks_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            instance = self.make(tmp)
            self.start(instance)
            calls = []
            instance.on_stop.append(lambda: calls.append(1))
            instance.stop()
            instance.stop()
            self.assertEqual(calls, [1])

    def test_failing_stop_hook_does_not_skip_process_or_secret_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            instance = self.make(tmp)
            self.start(instance)
            process = instance.process
            instance.on_stop.append(lambda: (_ for _ in ()).throw(RuntimeError("hook failed")))
            instance.stop()
            self.assertFalse(process.alive)
            self.assertFalse(instance.key_file.exists())
            self.assertTrue(instance._log.closed)

    def test_stopping_cancels_the_timer(self):
        with tempfile.TemporaryDirectory() as tmp:
            instance = self.make(tmp)
            fired = []
            with mock.patch.object(instance, "_expire", lambda: fired.append(1)):
                instance.stop_after(0.05)
                instance.stop()
                time.sleep(0.15)
            self.assertEqual(fired, [])

    def test_busy_port_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(server, "port_in_use", return_value=True):
            with self.assertRaises(RuntimeError):
                self.make(tmp).start()


class TunnelTests(unittest.TestCase):
    def test_wrong_checksum_is_never_installed(self):
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.iter_content.return_value = [b"not cloudflared"]
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(tunnel.requests, "get", return_value=response), \
             mock.patch.object(tunnel, "asset_name", return_value="cloudflared-linux-amd64"):
            with self.assertRaises(RuntimeError):
                tunnel.download_cloudflared(tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_tunnel_refuses_to_open_without_a_key(self):
        with self.assertRaises(RuntimeError):
            tunnel.QuickTunnel("bin", "log").start("http://x", "  ", "m")


class FallbackTests(unittest.TestCase):
    cfg = {"model_name": "m", "port": 8000, "context_length": 16384, "context_fallback": 8192}

    def run_start(self, failures):
        seen = []

        def fake_start(instance, timeout=360):
            seen.append(instance.cfg["context_length"])
            if len(seen) <= failures:
                raise RuntimeError("out of memory")
            return instance

        with mock.patch.object(server.LlamaServer, "start", fake_start), \
             mock.patch.object(server, "port_in_use", return_value=False):
            server.start_with_fallback(self.cfg, "b", "m", "log")
        return seen

    def test_full_context_is_kept_when_it_works(self):
        self.assertEqual(self.run_start(0), [16384])

    def test_smaller_context_after_a_failed_start(self):
        self.assertEqual(self.run_start(1), [16384, 8192])

    def test_second_failure_is_reported(self):
        with self.assertRaises(RuntimeError):
            self.run_start(2)


class NgrokTests(unittest.TestCase):
    def fake_sdk(self):
        sdk = mock.Mock()
        sdk.forward.return_value.url.return_value = "https://x.ngrok-free.dev"
        return sdk

    def test_token_selects_ngrok_and_stop_disconnects(self):
        sdk = self.fake_sdk()
        with mock.patch.object(tunnel.NgrokTunnel, "_load", return_value=sdk), \
             mock.patch.object(tunnel, "require_auth") as guard:
            opened = tunnel.open_tunnel("http://local", "key", "m", "/tmp", ngrok_token="t")
            self.assertEqual(guard.call_count, 2)
            sdk.forward.assert_called_once_with("http://local", authtoken="t")
            opened.stop()
            opened.stop()
        sdk.disconnect.assert_called_once_with("https://x.ngrok-free.dev")

    def test_failed_public_auth_check_closes_the_tunnel(self):
        sdk = self.fake_sdk()
        with mock.patch.object(tunnel.NgrokTunnel, "_load", return_value=sdk), \
             mock.patch.object(tunnel, "require_auth", side_effect=[None, RuntimeError("open")]):
            with self.assertRaises(RuntimeError):
                tunnel.open_tunnel("http://local", "key", "m", "/tmp", ngrok_token="t")
        sdk.disconnect.assert_called_once()

    def test_no_key_means_no_ngrok_tunnel(self):
        with self.assertRaises(RuntimeError):
            tunnel.NgrokTunnel("t").start("http://local", "", "m")


class RuntimeCacheTests(unittest.TestCase):
    def test_unhashed_legacy_runtime_is_not_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "bin"
            legacy.mkdir()
            for name in ru.REQUIRED_BIN_FILES:
                (legacy / name).write_bytes(b"\x7fELF")
            found, _ = ru.find_runtime_backup(tmp, "75", "a" * 40)
            self.assertIsNone(found)


if __name__ == "__main__":
    unittest.main()
