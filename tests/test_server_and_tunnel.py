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
