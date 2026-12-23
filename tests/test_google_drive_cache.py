import hashlib
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from google_drive_cache import DriveCache, DriveCacheError, _RangeUnsupported


class FakeResponse:
    def __init__(self, status_code, body=b"", headers=None):
        self.status_code = status_code
        self.body = body
        self.headers = headers or {}
        self.closed = False
        self.text = "fake response"

    def iter_content(self, chunk_size=1):
        for offset in range(0, len(self.body), chunk_size):
            yield self.body[offset:offset + chunk_size]

    def close(self):
        self.closed = True


class FakeSession:
    response = None
    last_headers = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, **kwargs):
        type(self).last_headers = kwargs["headers"]
        return type(self).response


class DriveRangeDownloadTests(unittest.TestCase):
    def setUp(self):
        self.client = DriveCache.__new__(DriveCache)
        self.client._token = lambda force=False: "test-token"

    def test_range_segments_cover_file_without_gaps_or_overlap(self):
        segments = DriveCache._range_segments(25, 8)
        self.assertEqual(segments, [(0, 7), (8, 15), (16, 23), (24, 24)])
        flattened = [byte for start, end in segments for byte in range(start, end + 1)]
        self.assertEqual(flattened, list(range(25)))

    def test_range_segments_reject_invalid_inputs(self):
        with self.assertRaises(ValueError):
            DriveCache._range_segments(-1, 8)
        with self.assertRaises(ValueError):
            DriveCache._range_segments(10, 0)

    def test_content_range_parser_requires_exact_byte_range_shape(self):
        self.assertEqual(DriveCache._parse_content_range("bytes 8-15/25"), (8, 15, 25))
        for value in ("", "bytes */25", "bytes 15-8/25", "bytes 0-25/25"):
            with self.subTest(value=value):
                with self.assertRaises(DriveCacheError):
                    DriveCache._parse_content_range(value)

    def test_parallel_range_download_checks_headers_and_exact_body_size(self):
        payload = b"abcdefgh"
        FakeSession.response = FakeResponse(
            206, payload,
            {"Content-Range": "bytes 8-15/25", "Content-Length": "8"},
        )
        progress = []
        with tempfile.TemporaryDirectory() as directory:
            part = Path(directory) / "part.bin"
            with patch("google_drive_cache.requests.Session", FakeSession):
                self.client._download_range(
                    "file-id", 8, 15, 25, '"immutable-etag"', part,
                    progress.append,
                )
            self.assertEqual(part.read_bytes(), payload)
        self.assertEqual(FakeSession.last_headers["Range"], "bytes=8-15")
        self.assertEqual(FakeSession.last_headers["If-Match"], '"immutable-etag"')
        self.assertEqual(FakeSession.last_headers["Authorization"], "Bearer test-token")
        self.assertEqual(sum(progress), len(payload))

    def test_range_ignored_by_drive_is_reported_for_safe_fallback(self):
        FakeSession.response = FakeResponse(200, b"full-file")
        with tempfile.TemporaryDirectory() as directory:
            part = Path(directory) / "part.bin"
            with patch("google_drive_cache.requests.Session", FakeSession):
                with self.assertRaises(_RangeUnsupported):
                    self.client._download_range(
                        "file-id", 0, 7, 8, None, part, lambda amount: None,
                    )
            self.assertFalse(part.exists())

    def test_truncated_range_is_rejected_and_not_promoted(self):
        FakeSession.response = FakeResponse(
            206, b"short",
            {"Content-Range": "bytes 0-7/8", "Content-Length": "8"},
        )
        with tempfile.TemporaryDirectory() as directory:
            part = Path(directory) / "part.bin"
            with patch("google_drive_cache.requests.Session", FakeSession):
                with self.assertRaises(DriveCacheError):
                    self.client._download_range(
                        "file-id", 0, 7, 8, None, part, lambda amount: None,
                    )
            self.assertFalse(part.exists())

    def test_parallel_download_assembles_ranges_in_order_and_promotes_only_verified_file(self):
        payload = b"0123456789"
        self.client.list_named = lambda name, parent: [{
            "id": "file-id", "size": len(payload), "md5Checksum": hashlib.md5(payload).hexdigest()
        }]
        self.client._probe_range = lambda file_id, total: '"stable-etag"'

        def fake_range(file_id, start, end, total, etag, part_path, progress):
            part_path.write_bytes(payload[start:end + 1])
            progress(end - start + 1)

        self.client._download_range = fake_range
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "runtime.tar"
            self.assertTrue(self.client.download_named(
                "runtime.tar", "folder-id", destination, workers=2, chunk_size=4
            ))
            self.assertEqual(destination.read_bytes(), payload)
            self.assertFalse(destination.with_suffix(".tar.partial").exists())

    def test_probe_range_unsupported_falls_back_to_sequential(self):
        payload = b"sequential-runtime"
        self.client.list_named = lambda name, parent: [{
            "id": "file-id", "size": len(payload), "md5Checksum": hashlib.md5(payload).hexdigest()
        }]
        self.client._probe_range = lambda file_id, total: (_ for _ in ()).throw(
            _RangeUnsupported("Range not supported")
        )

        def sequential(file_id, destination, total, expected_md5, name, expected_sha256=None):
            destination.write_bytes(payload)

        self.client._download_sequential = sequential
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "runtime.tar"
            self.assertTrue(self.client.download_named(
                "runtime.tar", "folder-id", destination, workers=2, chunk_size=4
            ))
            self.assertEqual(destination.read_bytes(), payload)

    def test_parallel_failure_discards_parts_and_falls_back_to_sequential(self):
        payload = b"sequential-recovery"
        self.client.list_named = lambda name, parent: [{
            "id": "file-id", "size": len(payload), "md5Checksum": hashlib.md5(payload).hexdigest()
        }]
        self.client._probe_range = lambda file_id, total: None

        def fail_range(*args, **kwargs):
            raise DriveCacheError("simulated range failure")

        def sequential(file_id, destination, total, expected_md5, name, expected_sha256=None):
            destination.write_bytes(payload)

        self.client._download_range = fail_range
        self.client._download_sequential = sequential
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "runtime.tar"
            self.assertTrue(self.client.download_named(
                "runtime.tar", "folder-id", destination, workers=2, chunk_size=4
            ))
            self.assertEqual(destination.read_bytes(), payload)
            self.assertFalse(destination.with_name(destination.name + ".parts").exists())

    def test_final_file_size_and_drive_md5_are_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "archive.tar"
            path.write_bytes(b"runtime-cache")
            digest = hashlib.md5(b"runtime-cache").hexdigest()
            sha256 = hashlib.sha256(b"runtime-cache").hexdigest()
            DriveCache._verify_download(path, len(b"runtime-cache"), digest, sha256)
            with self.assertRaises(DriveCacheError):
                DriveCache._verify_download(path, len(b"runtime-cache") + 1, digest)
            with self.assertRaises(DriveCacheError):
                DriveCache._verify_download(path, len(b"runtime-cache"), "0" * 32)
            with self.assertRaises(DriveCacheError):
                DriveCache._verify_download(path, len(b"runtime-cache"), digest, "0" * 64)


if __name__ == "__main__":
    unittest.main()
