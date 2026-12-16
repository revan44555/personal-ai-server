import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import google_drive_cache as gdc


class Response:
    def __init__(self, status, headers=None):
        self.status_code, self.headers, self.text = status, headers or {}, "x"
        self.ok = status < 300

    def json(self):
        return {"id": "done"}


class UploadTests(unittest.TestCase):
    def upload(self, puts):
        client = gdc.DriveCache.__new__(gdc.DriveCache)
        client.list_named = lambda *a: []
        client._request = lambda *a, **k: Response(200, {"Location": "u"})
        client.session = mock.Mock()
        client.session.put.side_effect = puts
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(gdc.time, "sleep"), \
             mock.patch.object(gdc.sys, "stdout"):
            source = Path(tmp) / "f"
            source.write_bytes(b"abc")
            return client.upload_file(source, "f", "p"), client.session.put.call_count

    def test_recovers_after_server_error(self):
        result, _ = self.upload([Response(503), Response(308), Response(200)])
        self.assertEqual(result, {"id": "done"})

    def test_survives_network_error_during_status_query(self):
        error = gdc.requests.ConnectionError()
        result, _ = self.upload([error, error, Response(200)])
        self.assertEqual(result, {"id": "done"})

    def test_gives_up_instead_of_looping_forever(self):
        with self.assertRaises(gdc.DriveCacheError):
            self.upload([Response(308)] * 50)


if __name__ == "__main__":
    unittest.main()
