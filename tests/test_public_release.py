import importlib.util
import json
import os
from unittest import mock
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

cleaner = load_module("public_cleaner", "skills/clean-and-merge-copywriting/scripts/clean_and_merge.py")
workflow = load_module("public_workflow", "scripts/run_workflow.py")


class PublicReleaseTests(unittest.TestCase):
    def test_cleaner_preserves_english_and_unknown_words(self):
        self.assertEqual(cleaner.clean_and_correct_text("Water bottle for travel"), "Water bottle for travel")
        self.assertEqual(cleaner.clean_and_correct_text("便 携 水 杯"), "便携水杯")

    def test_user_rules(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "copy-rules.json"
            path.write_text(json.dumps({"leading_noise": ["Intro music"], "replacements": {"watter": "water"}, "product_categories": [{"name": "Drinkware", "keywords": ["bottle"]}]}), encoding="utf-8")
            rules = cleaner.load_rules(path)
            self.assertEqual(cleaner.clean_and_correct_text("Intro music\nwatter bottle", rules), "water bottle")
            self.assertEqual(cleaner.get_product_name("bottle-demo", rules), "Drinkware")
            self.assertEqual(cleaner.get_product_name("unmatched", rules), "商品文案")

    def test_external_workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(workflow.validate_project_root(Path(folder)), Path(folder).resolve())

    def test_code_root_rejected(self):
        for path in (ROOT, ROOT.parent, ROOT / "scripts"):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                workflow.validate_project_root(path)

    def test_ambiguous_category_rejected(self):
        rules = cleaner.load_rules()
        rules["product_categories"] = [{"name": "A", "keywords": ["same"]}, {"name": "B", "keywords": ["same"]}]
        with self.assertRaises(ValueError):
            cleaner.get_product_name("same", rules)

    @unittest.skipUnless(os.name == 'nt', 'Windows-specific PID liveness')
    def test_windows_pid_probe_never_sends_console_signals(self):
        with mock.patch.object(workflow.os, 'kill', side_effect=AssertionError('unexpected signal')):
            self.assertTrue(workflow.process_is_running(os.getpid()))
            self.assertFalse(workflow.process_is_running(0xffffffff))
