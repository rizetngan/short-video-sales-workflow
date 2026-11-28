from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import environment_onboarding_gate as gate

class EnvironmentGateReceiptTests(unittest.TestCase):
    def test_local_api_is_revalidated_on_each_call(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(gate, "_probe", return_value={"status": "passed"}) as probe:
                for _ in range(2):
                    self.assertEqual(gate.enforce_environment_onboarding_gate(folder, "http://127.0.0.1:7860", sys.executable)["probe"]["status"], "passed")
                self.assertEqual(probe.call_count, 2)

    def test_non_local_api_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(gate, "_probe") as probe:
                with self.assertRaises(RuntimeError):
                    gate.enforce_environment_onboarding_gate(folder, "http://example.com:7860", sys.executable)
                probe.assert_not_called()

if __name__ == "__main__":
    unittest.main()
