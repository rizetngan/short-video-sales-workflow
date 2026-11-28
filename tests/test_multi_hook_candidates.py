from __future__ import annotations

import copy
import importlib.util
import json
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


builder = load_module(
    "copy_tag_recomposer_build_candidates_from_graph",
    ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "build_candidates_from_graph.py",
)
capacity = load_module(
    "copy_tag_recomposer_bridge_capacity",
    ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "bridge_capacity.py",
)
workflow = load_module("run_workflow", ROOT / "scripts" / "run_workflow.py")


def source_texts_from_snapshot(snapshot: dict) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {"hook": {}, "product": {}, "cta": {}}
    for item in snapshot["materials"]:
        if item.get("active"):
            role = str(item["role"])
            result[role][str(item["material_id"])] = str(item["text"])
    return result


def make_graph(*, conflict_pair: tuple[str, str] | None = None) -> dict:
    hook_texts = {
        "K-1": "Hook one alpha",
        "K-2": "Hook two beta",
        "K-3": "Hook three gamma",
    }
    product_text = "Product body"
    cta_text = "CTA close"
    compatible_pairs = [
        ("K-1", "K-2"),
        ("K-1", "K-3"),
        ("K-2", "K-3"),
    ]
    hook_to_hook = []
    for left, right in compatible_pairs:
        decision = "conflict" if conflict_pair and {left, right} == set(conflict_pair) else "compatible"
        hook_to_hook.append(
            {
                "hook_ids": [left, right],
                "decision": decision,
                "reason": f"{left}/{right} compatibility audit",
                "evidence": [hook_texts[left], hook_texts[right]],
            }
        )

    shared_dimensions = ["audience:shared", "pain:shared"]
    graph = {
        "schema_version": "1.0",
        "product_id": "BATCH-001",
        "product_card": {"title": "Batch 001"},
        "source_facts": [{"fact_id": "fact-1", "text": "Product body"}],
        "coverage_audit": {
            "hook_material_ids": ["K-1", "K-2", "K-3"],
            "product_material_ids": ["P-1"],
            "cta_material_ids": ["CTA-1"],
            "hook_to_hook": hook_to_hook,
            "k_to_p": [
                {
                    "hook_id": "K-1",
                    "product_id": "P-1",
                    "score": 1,
                    "reason": "K-1 directly leads to product; the relationship remains authoritative over the auxiliary score",
                    "shared_dimensions": shared_dimensions,
                    "semantic_judgment": {
                        "relationship": "direct",
                        "hook_meaning": hook_texts["K-1"],
                        "product_meaning": product_text,
                        "semantic_gap": "Direct gap is obvious.",
                        "verdict_reason": "K-1 is a direct hook.",
                    },
                    "hook_evidence": hook_texts["K-1"],
                    "product_evidence": product_text,
                },
                {
                    "hook_id": "K-2",
                    "product_id": "P-1",
                    "score": 4,
                    "reason": "K-2 directly leads to product",
                    "shared_dimensions": shared_dimensions,
                    "semantic_judgment": {
                        "relationship": "direct",
                        "hook_meaning": hook_texts["K-2"],
                        "product_meaning": product_text,
                        "semantic_gap": "Direct gap is obvious.",
                        "verdict_reason": "K-2 is a direct hook.",
                    },
                    "hook_evidence": hook_texts["K-2"],
                    "product_evidence": product_text,
                },
                {
                    "hook_id": "K-3",
                    "product_id": "P-1",
                    "score": 3,
                    "reason": "K-3 requires a bridge",
                    "shared_dimensions": shared_dimensions,
                    "semantic_judgment": {
                        "relationship": "bridge",
                        "hook_meaning": hook_texts["K-3"],
                        "product_meaning": product_text,
                        "semantic_gap": "Bridge is needed before product.",
                        "verdict_reason": "K-3 requires bridge wording.",
                    },
                    "hook_evidence": hook_texts["K-3"],
                    "product_evidence": product_text,
                },
            ],
            "p_to_cta": [
                {
                    "product_id": "P-1",
                    "cta_id": "CTA-1",
                    "score": 5,
                    "reason": "Product naturally leads to CTA",
                    "cta_evidence": cta_text,
                }
            ],
            "bridge_reviews": [
                {
                    "hook_id": "K-3",
                    "product_id": "P-1",
                    "bridge": {
                        "bridge_id": "B-1",
                        "text": "Bridge line for K-3",
                        "bridge_gap": "K-3 needs a handoff.",
                        "bridge_target": "P-1",
                        "bridge_fit_reason": "Bridge line matches the transition.",
                        "fact_ids": ["fact-1"],
                        "unsupported_inferences": [],
                    },
                },
            ],
            "blocked_bridge_paths": [],
        },
    }
    return graph


def make_snapshot() -> dict:
    return {
        "materials": [
            {
                "material_id": "K-1",
                "role": "hook",
                "text": "Hook one alpha",
                "active": True,
                "pre_roll_asset_base": "PR-1",
            },
            {
                "material_id": "K-2",
                "role": "hook",
                "text": "Hook two beta",
                "active": True,
                "pre_roll_asset_base": "",
            },
            {
                "material_id": "K-3",
                "role": "hook",
                "text": "Hook three gamma",
                "active": True,
                "pre_roll_asset_base": "",
            },
            {
                "material_id": "P-1",
                "role": "product",
                "text": "Product body",
                "active": True,
                "pre_roll_asset_base": "",
            },
            {
                "material_id": "CTA-1",
                "role": "cta",
                "text": "CTA close",
                "active": True,
                "pre_roll_asset_base": "",
            },
        ]
    }


class MultiHookCandidateTests(unittest.TestCase):
    def test_build_validate_and_finalize_multi_hook_candidates(self):
        snapshot = make_snapshot()
        graph = make_graph()
        plan = builder.build(copy.deepcopy(graph), copy.deepcopy(snapshot))
        source_texts = source_texts_from_snapshot(snapshot)

        self.assertEqual(plan["schema_version"], "2.1")
        self.assertEqual(plan["candidate_expansion_mode"], "ordered_hook_permutations")
        self.assertEqual(len(plan["candidates"]), 20)

        workflow.validate_candidate_coverage(plan, source_texts)
        valid_candidates = capacity.validate_plan(plan)
        self.assertEqual(len(valid_candidates), 20)

        hook_sequences = {
            tuple(segment["material_id"] for segment in candidate["segments"] if segment["role"] == "hook")
            for candidate in valid_candidates
        }
        self.assertIn(("K-1", "K-2", "K-3"), hook_sequences)
        self.assertIn(("K-3", "K-1", "K-2"), hook_sequences)

        pre_roll_modes_by_first_hook: dict[str, set[str]] = {}
        for candidate in valid_candidates:
            first_hook_id = candidate["hook_material_ids"][0]
            pre_roll_modes_by_first_hook.setdefault(first_hook_id, set()).add(candidate["pre_roll_mode"])
        self.assertEqual(pre_roll_modes_by_first_hook["K-1"], {"matched", "none"})
        self.assertEqual(pre_roll_modes_by_first_hook["K-2"], {"none"})
        self.assertEqual(pre_roll_modes_by_first_hook["K-3"], {"none"})

        bridge_by_hook_sequence = {
            tuple(segment["material_id"] for segment in candidate["segments"] if segment["role"] == "hook"): any(
                segment["role"] == "bridge" for segment in candidate["segments"]
            )
            for candidate in valid_candidates
        }
        self.assertTrue(bridge_by_hook_sequence[("K-1", "K-2", "K-3")])
        self.assertFalse(bridge_by_hook_sequence[("K-3", "K-1", "K-2")])

        selected = [
            next(
                candidate
                for candidate in valid_candidates
                if candidate["hook_material_ids"] == ["K-1", "K-2", "K-3"] and candidate["pre_roll_mode"] == "matched"
            )
        ]
        final_payload = capacity.final_payload(selected)
        self.assertEqual(final_payload[0]["pre_roll_mode"], "matched")
        self.assertEqual(final_payload[0]["pre_roll_asset_base"], "PR-1")
        self.assertEqual(final_payload[0]["segments"], selected[0]["segments"])

    def test_conflicting_hook_pair_blocks_that_combination(self):
        snapshot = make_snapshot()
        graph = make_graph(conflict_pair=("K-1", "K-2"))
        plan = builder.build(copy.deepcopy(graph), copy.deepcopy(snapshot))

        hook_sequences = {
            tuple(segment["material_id"] for segment in candidate["segments"] if segment["role"] == "hook")
            for candidate in plan["candidates"]
        }
        self.assertNotIn(("K-1", "K-2"), hook_sequences)
        self.assertNotIn(("K-2", "K-1"), hook_sequences)
        self.assertFalse(any(set(sequence) == {"K-1", "K-2", "K-3"} for sequence in hook_sequences))
        self.assertTrue(any(sequence == ("K-1", "K-3") for sequence in hook_sequences))
        self.assertTrue(any(sequence == ("K-3", "K-1") for sequence in hook_sequences))


if __name__ == "__main__":
    unittest.main()
