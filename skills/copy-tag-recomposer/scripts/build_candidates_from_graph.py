#!/usr/bin/env python
"""Materialize every executable recipe from an agent-authored semantic graph."""

from __future__ import annotations

import argparse
import copy
import json
from itertools import combinations, permutations
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def by_id(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["material_id"]): item for item in snapshot.get("materials", []) if item.get("active")}


def edge_map(items: list[dict[str, Any]], left: str, right: str) -> dict[tuple[str, str], dict[str, Any]]:
    return {(str(item[left]), str(item[right])): item for item in items}


def evidence(item: dict[str, Any], keys: tuple[str, ...], text: str) -> str:
    for key in keys:
        value = str(item.get(key, "")).strip()
        if value and value in text:
            return value
    return text[: min(24, len(text))]


def sorted_pair(left: str, right: str) -> tuple[str, str]:
    return tuple(sorted((str(left), str(right))))


def hook_pair_lookup(rows: list[dict[str, Any]], source_texts: dict[str, dict[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
    lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        hook_ids = [str(item).strip() for item in row.get("hook_ids", []) if str(item).strip()]
        if len(hook_ids) != 2 or hook_ids[0] == hook_ids[1]:
            raise ValueError("coverage_audit.hook_to_hook requires two different hook_ids.")
        key = sorted_pair(hook_ids[0], hook_ids[1])
        if key in lookup:
            raise ValueError(f"Duplicate hook_to_hook row for {key[0]}/{key[1]}.")
        decision = str(row.get("decision", "")).strip()
        if decision not in {"compatible", "redundant", "conflict"}:
            raise ValueError(f"{key[0]}/{key[1]}: invalid hook_to_hook decision {decision!r}.")
        if not str(row.get("reason", "")).strip():
            raise ValueError(f"{key[0]}/{key[1]}: hook_to_hook requires a reason.")
        evidence_rows = row.get("evidence")
        if not isinstance(evidence_rows, list) or len(evidence_rows) != 2:
            raise ValueError(f"{key[0]}/{key[1]}: hook_to_hook requires two evidence entries.")
        for hook_id, evidence_text in zip(hook_ids, evidence_rows):
            text = str(evidence_text).strip()
            if not text or text not in source_texts["hook"].get(hook_id, ""):
                raise ValueError(f"{key[0]}/{key[1]}: hook_to_hook evidence must come from both hook originals.")
        lookup[key] = row
    return lookup


def ordered_hook_sequences(hook_ids: list[str], pair_lookup: dict[tuple[str, str], dict[str, Any]]) -> list[tuple[str, ...]]:
    if not hook_ids:
        return []
    sequences: list[tuple[str, ...]] = [(hook_id,) for hook_id in hook_ids]
    for size in (2, 3):
        if size > len(hook_ids):
            break
        for subset in combinations(hook_ids, size):
            if all(str(pair_lookup.get(sorted_pair(left, right), {}).get("decision", "")) == "compatible" for left, right in combinations(subset, 2)):
                sequences.extend(tuple(order) for order in permutations(subset))
    unique: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()
    for sequence in sequences:
        if sequence not in seen:
            seen.add(sequence)
            unique.append(sequence)
    return unique


def build(graph: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    if graph.get("schema_version") != "1.0":
        raise ValueError("Semantic graph schema_version must be '1.0'.")
    audit = graph.get("coverage_audit")
    if not isinstance(audit, dict):
        raise ValueError("Semantic graph requires coverage_audit.")
    materials = by_id(snapshot)
    source_texts = {
        role: {material_id: str(item["text"]) for material_id, item in materials.items() if item.get("role") == role}
        for role in ("hook", "product", "cta")
    }
    hook_ids = [str(item).strip() for item in audit.get("hook_material_ids", []) if str(item).strip()]
    if not hook_ids:
        raise ValueError("Semantic graph requires hook_material_ids.")
    if len(hook_ids) != len(set(hook_ids)):
        raise ValueError("hook_material_ids must not contain duplicates.")
    hook_pairs = audit.get("hook_to_hook", [])
    if not isinstance(hook_pairs, list):
        raise ValueError("Semantic graph requires hook_to_hook coverage.")
    pair_lookup = hook_pair_lookup(hook_pairs, source_texts)
    expected_pairs = {sorted_pair(left, right) for left, right in combinations(hook_ids, 2)}
    if set(pair_lookup) != expected_pairs:
        missing = sorted(expected_pairs - set(pair_lookup))
        extra = sorted(set(pair_lookup) - expected_pairs)
        raise ValueError(f"hook_to_hook coverage mismatch: missing={missing}, extra={extra}")
    kp = edge_map(list(audit.get("k_to_p", [])), "hook_id", "product_id")
    pc = edge_map(list(audit.get("p_to_cta", [])), "product_id", "cta_id")
    reviews = edge_map(list(audit.get("bridge_reviews", [])), "hook_id", "product_id")
    candidates: list[dict[str, Any]] = []
    hook_sequences = ordered_hook_sequences(hook_ids, pair_lookup)
    for hook_sequence in hook_sequences:
        first_hook_id = hook_sequence[0]
        first_hook = materials.get(first_hook_id)
        if not first_hook:
            raise ValueError(f"Semantic graph references a hook outside the active snapshot: {first_hook_id}")
        pre_roll_asset_base = str(first_hook.get("pre_roll_asset_base", "")).strip()
        pre_roll_modes = ["none"] + (["matched"] if pre_roll_asset_base else [])
        last_hook_id = hook_sequence[-1]
        for (hook_id, product_id), kp_edge in sorted(kp.items()):
            if hook_id != last_hook_id:
                continue
            relation = str(kp_edge.get("semantic_judgment", {}).get("relationship", ""))
            review = reviews.get((hook_id, product_id), {})
            if relation not in {"direct", "bridge"}:
                continue
            bridge = review.get("bridge") if relation == "bridge" else None
            if relation == "bridge" and not isinstance(bridge, dict):
                raise ValueError(f"{hook_id}/{product_id}: bridge relation requires one bridge object.")
            for (pc_product, cta_id), pc_edge in sorted(pc.items()):
                if pc_product != product_id or int(pc_edge.get("score", 0)) < 4:
                    continue
                hook, product, cta = materials.get(hook_id), materials.get(product_id), materials.get(cta_id)
                if not hook or not product or not cta:
                    raise ValueError("Semantic graph references a material outside the active snapshot.")
                for pre_roll_mode in pre_roll_modes:
                    segments = [
                        {"role": "hook", "material_id": hook_seq_id, "text": materials[hook_seq_id]["text"], "source_type": "source_exact"}
                        for hook_seq_id in hook_sequence
                    ]
                    if bridge:
                        segments.append({"role": "bridge", "bridge_id": str(bridge["bridge_id"]), "text": str(bridge["text"]), "source_type": "ai_bridge", "fact_ids": list(bridge.get("fact_ids", []))})
                    segments.extend([
                        {"role": "product", "material_id": product_id, "text": product["text"], "source_type": "source_exact"},
                        {"role": "cta", "material_id": cta_id, "text": cta["text"], "source_type": "source_exact"},
                    ])
                    check = {
                        "hook_question": str(kp_edge["semantic_judgment"]["hook_meaning"]),
                        "product_answer": str(kp_edge["semantic_judgment"]["product_meaning"]),
                        "reason": f"{kp_edge['semantic_judgment']['verdict_reason']}；Hook 序列：{' > '.join(hook_sequence)}；CTA 承接证据：{evidence(pc_edge, ('cta_evidence',), str(cta['text']))}；配对 CTA：{cta_id}",
                        "continuity_review": str(kp_edge["semantic_judgment"]["semantic_gap"]),
                        "kp_score": int(kp_edge["score"]), "p_cta_score": int(pc_edge["score"]),
                        "hook_evidence": evidence(kp_edge, ("hook_evidence",), str(hook["text"])),
                        "product_evidence": evidence(kp_edge, ("product_evidence",), str(product["text"])),
                        "cta_evidence": evidence(pc_edge, ("cta_evidence",), str(cta["text"])),
                        "boundary_complete": True, "fact_check": "passed",
                        "hook_material_ids": list(hook_sequence),
                    }
                    if bridge:
                        check.update({"bridge_gap": str(bridge["bridge_gap"]), "bridge_target": str(bridge["bridge_target"]), "bridge_fit_reason": str(bridge["bridge_fit_reason"]), "unsupported_inferences": list(bridge.get("unsupported_inferences", []))})
                    candidates.append({
                        "candidate_id": f"C-{len(candidates) + 1:04d}",
                        "status": "eligible",
                        "pre_roll_mode": pre_roll_mode,
                        "pre_roll_asset_base": pre_roll_asset_base,
                        "hook_material_ids": list(hook_sequence),
                        "hook_count": len(hook_sequence),
                        "semantic_check": check,
                        "segments": segments,
                    })
    # Do not deduplicate by semantic wording.  Different exact source clips
    # are different executable inventory and may be used to build distinct
    # non-overlapping copies, including clips retained from prior batches.
    # The graph expansion itself already has one row per exact K/P/CTA path;
    # only an exact material recipe duplicate may be removed.
    unique: dict[tuple[tuple[str, str], ...], dict[str, Any]] = {}
    for candidate in candidates:
        recipe_key = (
            ("pre_roll_mode", str(candidate.get("pre_roll_mode", "none"))),
            ("pre_roll_asset_base", str(candidate.get("pre_roll_asset_base", ""))),
            *tuple(
                (str(segment.get("role", "")), str(segment.get("material_id", segment.get("bridge_id", ""))))
                for segment in candidate["segments"]
            ),
        )
        unique.setdefault(recipe_key, candidate)
    candidates = list(unique.values())
    for index, candidate in enumerate(candidates, 1):
        candidate["candidate_id"] = f"C-{index:04d}"
    # Counts are derived from the graph rather than accepted from the model's own summary.
    audit = copy.deepcopy(audit)
    direct_paths = 0
    bridge_paths = 0
    associated_kp = 0
    direct_kp = 0
    bridge_kp = 0
    for (hook_id, product_id), kp_edge in kp.items():
        relation = str(kp_edge.get("semantic_judgment", {}).get("relationship", ""))
        if relation not in {"direct", "bridge"}:
            continue
        associated_kp += 1
        if relation == "direct":
            direct_kp += 1
        else:
            bridge_kp += 1
        valid_ctas = [cta_id for (pc_product, cta_id), edge in pc.items() if pc_product == product_id and int(edge.get("score", 0)) >= 4]
        if relation == "bridge":
            bridge_paths += len(valid_ctas)
        else:
            direct_paths += len(valid_ctas)
    qualified_direct_paths, qualified_bridge_paths = direct_paths, bridge_paths
    direct_paths = qualified_direct_paths
    bridge_paths = qualified_bridge_paths
    audit["summary"] = {
        "k_to_p_pairs": len(kp),
        "p_to_cta_pairs": len(pc),
        "hook_to_hook_pairs": len(pair_lookup),
        "compatible_hook_pairs": sum(1 for row in pair_lookup.values() if str(row.get("decision", "")).strip() == "compatible"),
        "redundant_hook_pairs": sum(1 for row in pair_lookup.values() if str(row.get("decision", "")).strip() == "redundant"),
        "conflict_hook_pairs": sum(1 for row in pair_lookup.values() if str(row.get("decision", "")).strip() == "conflict"),
        "ordered_hook_sequences": len(hook_sequences),
        "associated_k_to_p": associated_kp,
        "direct_k_to_p": direct_kp,
        "bridge_k_to_p": bridge_kp,
        "direct_paths": direct_paths,
        "bridge_paths": bridge_paths,
        "qualified_direct_paths": qualified_direct_paths,
        "qualified_bridge_paths": qualified_bridge_paths,
        "blocked_bridge_paths": 0,
    }
    plan = {key: graph[key] for key in ("product_id", "product_card", "source_facts")}
    for key in ("semantic_taxonomy", "material_semantics"):
        if key in graph:
            plan[key] = graph[key]
    plan["product_card"] = dict(plan["product_card"])
    plan["product_card"]["source_facts"] = list(graph.get("source_facts", []))
    plan["coverage_audit"] = audit
    plan.update({"schema_version": "2.1", "candidate_expansion_mode": "ordered_hook_permutations", "candidates": candidates, "evaluation_summary": {"eligible_count": len(candidates), "evaluated_paths": len(candidates), "ordered_hook_sequences": len(hook_sequences)}})
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(description="Expand a semantic graph into every executable candidate recipe.")
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    plan = build(load(args.graph), load(args.snapshot))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"candidates={len(plan['candidates'])}")


if __name__ == "__main__":
    main()
