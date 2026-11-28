"""Regression tests for the full-suite runner lock."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_runner():
    spec = importlib.util.spec_from_file_location("run_tests_json_test", ROOT / "scripts" / "run_tests_json.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = load_runner()


class RunTestsJsonLockTests(unittest.TestCase):
    def test_live_owner_blocks_second_runner(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "run-tests-json.lock"
            lock.write_text("4321", encoding="ascii")
            with mock.patch.object(runner, "LOCK_PATH", lock), mock.patch.object(runner, "process_is_alive", return_value=True):
                descriptor, owner = runner.acquire_test_lock()
                self.assertIsNone(descriptor)
                self.assertEqual(owner, 4321)
                self.assertEqual(lock.read_text(encoding="ascii"), "4321")

    def test_stale_owner_is_reclaimed(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "run-tests-json.lock"
            lock.write_text("4321", encoding="ascii")
            with mock.patch.object(runner, "LOCK_PATH", lock), mock.patch.object(runner, "process_is_alive", return_value=False):
                descriptor, owner = runner.acquire_test_lock()
                try:
                    self.assertIsNotNone(descriptor)
                    self.assertIsNone(owner)
                    self.assertTrue(lock.exists())
                finally:
                    if descriptor is not None:
                        runner.release_test_lock(descriptor)

        self.assertFalse(lock.exists())
