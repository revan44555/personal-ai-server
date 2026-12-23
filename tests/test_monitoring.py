import subprocess
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import monitoring


class MonitoringTests(unittest.TestCase):
    def test_parse_prometheus_metrics_keeps_only_scalar_llama_values(self):
        raw = """# HELP llamacpp:prompt_tokens_seconds average prompt rate
# TYPE llamacpp:prompt_tokens_seconds gauge
llamacpp:prompt_tokens_seconds 42.5
llamacpp:predicted_tokens_seconds 18
llamacpp:requests_processing 1
other_metric 123
llamacpp:gpu_metric{device="0"} 70
llamacpp:bad_metric NaN
"""
        metrics = monitoring.parse_prometheus_metrics(raw)
        self.assertEqual(metrics["llamacpp:prompt_tokens_seconds"], 42.5)
        self.assertEqual(metrics["llamacpp:requests_processing"], 1)
        self.assertNotIn("other_metric", metrics)
        self.assertNotIn("llamacpp:gpu_metric", metrics)
        self.assertNotIn("llamacpp:bad_metric", metrics)

    def test_gpu_snapshot_parses_every_visible_device(self):
        output = (
            "0, NVIDIA T4, 72, 40, 15360, 8192, 7168, 64\n"
            "1, NVIDIA T4, 12, 10, 15360, 2048, 13312, 42\n"
        )
        completed = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
        with mock.patch.object(monitoring.subprocess, "run", return_value=completed):
            snapshot = monitoring.gpu_snapshot()
        self.assertTrue(snapshot["available"])
        self.assertEqual(len(snapshot["devices"]), 2)
        self.assertEqual(snapshot["devices"][0]["utilization_gpu_percent"], 72)
        self.assertEqual(snapshot["devices"][1]["memory_free_mib"], 13312)

    def test_gpu_snapshot_handles_missing_nvidia_smi(self):
        with mock.patch.object(monitoring.subprocess, "run", side_effect=FileNotFoundError):
            snapshot = monitoring.gpu_snapshot()
        self.assertFalse(snapshot["available"])
        self.assertEqual(snapshot["devices"], [])

    def test_gpu_snapshot_handles_nvidia_smi_timeout(self):
        with mock.patch.object(
            monitoring.subprocess, "run",
            side_effect=subprocess.TimeoutExpired("nvidia-smi", 5),
        ):
            snapshot = monitoring.gpu_snapshot()
        self.assertFalse(snapshot["available"])
        self.assertIn("timed out", snapshot["error"])

    def test_snapshot_includes_metrics_gpu_and_system(self):
        with mock.patch.object(monitoring, "gpu_snapshot", return_value={
            "available": True, "devices": [], "error": None,
        }), mock.patch.object(monitoring, "system_snapshot", return_value={
            "ram_total_mib": 1000, "ram_available_mib": 500,
            "ram_used_mib": 500, "disk_total_gib": 10, "disk_free_gib": 5,
        }):
            snapshot = monitoring.monitoring_snapshot("llamacpp:predicted_tokens_seconds 20")
        self.assertTrue(snapshot["metrics_available"])
        self.assertEqual(snapshot["llama"]["llamacpp:predicted_tokens_seconds"], 20)
        self.assertEqual(snapshot["system"]["ram_used_mib"], 500)


if __name__ == "__main__":
    unittest.main()
