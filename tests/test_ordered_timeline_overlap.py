from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


portfolio_rules = load_module("portfolio_rules", ROOT / "scripts" / "portfolio_rules.py")


def segments(*items: dict[str, str]) -> list[dict[str, str]]:
    return list(items)


class OrderedTimelineOverlapTests(unittest.TestCase):
    def test_same_order_keeps_full_overlap(self):
        left = portfolio_rules.core_durations(
            segments(
                {"role": "hook", "material_id": "H-1"},
                {"role": "hook", "material_id": "H-2"},
                {"role": "product", "material_id": "P-1"},
                {"role": "cta", "material_id": "C-1"},
                {"role": "bridge", "material_id": "B-1"},
            ),
            {"H-1": 1000, "H-2": 1000, "P-1": 1000, "C-1": 1000},
        )
        right = portfolio_rules.core_durations(
            segments(
                {"role": "hook", "material_id": "H-1"},
                {"role": "hook", "material_id": "H-2"},
                {"role": "product", "material_id": "P-1"},
                {"role": "cta", "material_id": "C-1"},
            ),
            {"H-1": 1000, "H-2": 1000, "P-1": 1000, "C-1": 1000},
        )

        self.assertEqual(
            list(left),
            ["hook:01:H-1", "hook:02:H-2", "product:01:P-1", "cta:01:C-1"],
        )
        self.assertAlmostEqual(portfolio_rules.duration_overlap(left, right), 1.0)

    def test_reversed_hooks_only_share_product_and_cta(self):
        left = portfolio_rules.core_durations(
            segments(
                {"role": "hook", "material_id": "H-1"},
                {"role": "hook", "material_id": "H-2"},
                {"role": "product", "material_id": "P-1"},
                {"role": "cta", "material_id": "C-1"},
            ),
            {"H-1": 1000, "H-2": 1000, "P-1": 1000, "C-1": 1000},
        )
        right = portfolio_rules.core_durations(
            segments(
                {"role": "hook", "material_id": "H-2"},
                {"role": "hook", "material_id": "H-1"},
                {"role": "product", "material_id": "P-1"},
                {"role": "cta", "material_id": "C-1"},
            ),
            {"H-1": 1000, "H-2": 1000, "P-1": 1000, "C-1": 1000},
        )

        self.assertAlmostEqual(portfolio_rules.duration_overlap(left, right), 0.5)
        self.assertLess(portfolio_rules.duration_overlap(left, right), portfolio_rules.MAX_CORE_OVERLAP)

    def test_boundary_59_9_and_60_percent(self):
        below = portfolio_rules.duration_overlap(
            {"hook:01:H-1": 599, "product:01:P-1": 401},
            {"hook:01:H-1": 599, "product:01:P-2": 401},
        )
        at = portfolio_rules.duration_overlap(
            {"hook:01:H-1": 600, "product:01:P-1": 400},
            {"hook:01:H-1": 600, "product:01:P-2": 400},
        )

        self.assertAlmostEqual(below, 0.599)
        self.assertAlmostEqual(at, 0.6)
        self.assertLess(below, portfolio_rules.MAX_CORE_OVERLAP)
        self.assertGreaterEqual(at, portfolio_rules.MAX_CORE_OVERLAP)

    def test_single_hook_keeps_role_sequence_identity(self):
        core = portfolio_rules.core_durations(
            segments(
                {"role": "bridge", "material_id": "B-1"},
                {"role": "hook", "material_id": "H-1"},
                {"role": "bgm", "material_id": "M-1"},
                {"role": "cta", "material_id": "C-1"},
            ),
            {"H-1": 1000, "C-1": 1000},
        )

        self.assertEqual(core, {"hook:01:H-1": 1000, "cta:01:C-1": 1000})


if __name__ == "__main__":
    unittest.main()
