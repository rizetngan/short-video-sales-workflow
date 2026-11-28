from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


library = load_module("ordered_history_library", ROOT / "scripts" / "cumulative_material_library.py")


class OrderedHistoryMigrationTests(unittest.TestCase):
    def make_registry(self, root: Path) -> None:
        registry = library.empty_registry()
        for material_id, role in (("K-old", "hook"), ("P-old", "product"), ("CTA-old", "cta")):
            registry["materials"][material_id] = {"material_id": material_id, "role": role}
        library.save_registry(root, registry)

    def test_legacy_single_hook_history_is_upgraded_in_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_registry(root)
            item = {
                "core_material_ids": ["CTA-old", "K-old", "P-old"],
                "core_durations_ms": {"K-old": 1000, "P-old": 2000, "CTA-old": 500},
            }

            self.assertEqual(
                library._normalized_history_core(root, item),
                {
                    "hook:01:K-old": 1000,
                    "product:01:P-old": 2000,
                    "cta:01:CTA-old": 500,
                },
            )

    def test_unknown_legacy_multi_hook_order_is_not_guessed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_registry(root)
            registry = library.load_registry(root)
            registry["materials"]["K-other"] = {"material_id": "K-other", "role": "hook"}
            library.save_registry(root, registry)
            item = {
                "core_material_ids": ["K-old", "K-other", "P-old", "CTA-old"],
                "core_durations_ms": {"K-old": 1000, "K-other": 1000, "P-old": 2000, "CTA-old": 500},
            }

            with self.assertRaisesRegex(RuntimeError, "没有时间线顺序"):
                library._normalized_history_core(root, item)


if __name__ == "__main__":
    unittest.main()
