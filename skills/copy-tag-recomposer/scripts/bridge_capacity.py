#!/usr/bin/env python
"""Validate semantic candidates, calculate bridge capacity, and select final recipes."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
from portfolio_rules import CORE_ROLES, core_durations as calculate_core_durations, duration_overlap


VALID_TYPES = {"source_exact", "source_recombined", "source_adapted", "ai_bridge", "ai_smoothing"}
DIRECT_ROLES = ["hook", "product", "cta"]
BRIDGE_ROLES = ["hook", "bridge", "product", "cta"]


def load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Candidate plan must be a JSON object.")
    return data


def timestamp_ms(value: str) -> int:
    hours, minutes, seconds, milliseconds = re.match(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})", value).groups()
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(milliseconds)


def material_durations(path: Path | None) -> dict[str, int]:
    if path is None:
        return {}
    payload = load_json(path)
    values: dict[str, int] = {}
    for item in payload.get("materials", []):
        material_id = str(item.get("material_id", ""))
        srt = Path(str(item.get("srt", "")))
        if not material_id or not srt.is_file():
            continue
        matches = re.findall(r"-->\s*(\d{2}:\d{2}:\d{2},\d{3})", srt.read_text(encoding="utf-8-sig"))
        if matches:
            values[material_id] = max(1, timestamp_ms(matches[-1]))
    return values


def score(candidate: dict[str, Any]) -> int:
    check = candidate.get("semantic_check", {})
    return int(check["kp_score"]) + int(check["p_cta_score"])


def bridge_ids(candidate: dict[str, Any]) -> set[str]:
    return {str(seg["bridge_id"]) for seg in candidate.get("segments", []) if seg.get("role") == "bridge"}


def core_durations(candidate: dict[str, Any], durations_ms: dict[str, int] | None = None) -> dict[str, int]:
    return calculate_core_durations(list(candidate.get("segments", [])), durations_ms)


def validate_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    if plan.get("schema_version") != "2.1":
        raise ValueError("Candidate plan schema_version must be '2.1'.")
    if not str(plan.get("product_id", "")).strip():
        raise ValueError("Candidate plan requires one batch product_id.")
    candidates = plan.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("Candidate plan requires non-empty candidates.")

    ids: set[str] = set()
    valid: list[dict[str, Any]] = []
    bridge_text_to_id: dict[str, str] = {}
    bridge_id_to_text: dict[str, str] = {}
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id", "")).strip()
        if not candidate_id or candidate_id in ids:
            raise ValueError(f"Candidate id missing or duplicated: {candidate_id!r}")
        ids.add(candidate_id)
        if candidate.get("status") != "eligible":
            continue

        segments = list(candidate.get("segments", []))
        roles = [segment.get("role") for segment in segments]
        hook_segments = [segment for segment in segments if segment.get("role") == "hook"]
        bridge_segments = [segment for segment in segments if segment.get("role") == "bridge"]
        product_segments = [segment for segment in segments if segment.get("role") == "product"]
        cta_segments = [segment for segment in segments if segment.get("role") == "cta"]
        if not 1 <= len(hook_segments) <= 3 or len(product_segments) != 1 or len(cta_segments) != 1 or len(bridge_segments) > 1:
            raise ValueError(f"{candidate_id}: unsupported role order {roles}")
        expected_roles = ["hook"] * len(hook_segments) + (["bridge"] if bridge_segments else []) + ["product", "cta"]
        if roles != expected_roles:
            raise ValueError(f"{candidate_id}: unsupported role order {roles}")
        check = candidate.get("semantic_check", {})
        if not isinstance(check.get("kp_score"), int) or not isinstance(check.get("p_cta_score"), int):
            raise ValueError(f"{candidate_id}: missing validated semantic scores.")
        p_cta_score = int(check["p_cta_score"])
        if p_cta_score < 4:
            raise ValueError(f"{candidate_id}: P→CTA score must be at least 4.")
        pre_roll_mode = str(candidate.get("pre_roll_mode", "none")).strip() or "none"
        pre_roll_asset_base = str(candidate.get("pre_roll_asset_base", "")).strip()
        if pre_roll_mode not in {"matched", "none"}:
            raise ValueError(f"{candidate_id}: invalid pre_roll_mode {pre_roll_mode!r}.")
        if pre_roll_mode == "matched" and not pre_roll_asset_base:
            raise ValueError(f"{candidate_id}: matched pre-roll requires pre_roll_asset_base.")

        for segment in segments:
            if not str(segment.get("text", "")).strip():
                raise ValueError(f"{candidate_id}: segment text is empty.")
            source_type = segment.get("source_type")
            if source_type not in VALID_TYPES:
                raise ValueError(f"{candidate_id}: invalid source_type {source_type!r}.")
            if segment.get("role") == "bridge":
                if source_type not in {"ai_bridge", "ai_smoothing", "source_adapted"}:
                    raise ValueError(f"{candidate_id}: bridge segment must be marked as added content.")
                bridge_id = str(segment.get("bridge_id", "")).strip()
                if not bridge_id:
                    raise ValueError(f"{candidate_id}: bridge segment requires bridge_id.")
                normalized_text = re.sub(r"[\W_]+", "", str(segment.get("text", "")), flags=re.UNICODE).casefold()
                previous_text = bridge_id_to_text.setdefault(bridge_id, normalized_text)
                if previous_text != normalized_text:
                    raise ValueError(f"{candidate_id}: one bridge_id maps to multiple bridge texts.")
                previous_id = bridge_text_to_id.setdefault(normalized_text, bridge_id)
                if previous_id != bridge_id:
                    raise ValueError(f"{candidate_id}: duplicate bridge text uses different ids: {previous_id}/{bridge_id}.")
            elif not str(segment.get("material_id", "")).strip():
                raise ValueError(f"{candidate_id}: {segment.get('role')} requires material_id.")
        hook_ids = [str(segment.get("material_id", "")).strip() for segment in hook_segments]
        if any(not hook_id for hook_id in hook_ids) or len(set(hook_ids)) != len(hook_ids):
            raise ValueError(f"{candidate_id}: hook material_id must be unique and non-empty.")
        hook_field = candidate.get("hook_material_ids")
        if hook_field is None and len(hook_ids) == 1:
            candidate["hook_material_ids"] = list(hook_ids)
            hook_field = candidate["hook_material_ids"]
        if not isinstance(hook_field, list) or list(map(str, hook_field)) != hook_ids:
            raise ValueError(f"{candidate_id}: hook_material_ids must preserve the ordered hook sequence.")
        if candidate.get("hook_count") not in (None, len(hook_ids)):
            raise ValueError(f"{candidate_id}: hook_count must match the ordered hook sequence.")
        valid.append(candidate)
    if not valid:
        raise ValueError("No eligible candidates in plan.")
    return valid


def historical_overlap(candidate: dict[str, Any], history: list[dict[str, Any]], durations_ms: dict[str, int] | None = None) -> tuple[bool, dict[str, Any] | None, float]:
    core = core_durations(candidate, durations_ms)
    for item in history:
        previous = {str(key): max(1, int(value)) for key, value in item.get("core_durations_ms", {}).items()}
        if not previous:
            legacy_ids = [str(key) for key in item.get("core_material_ids", []) if str(key)]
            if len(legacy_ids) > 3:
                raise ValueError("Legacy multi-hook history has no recoverable timeline order.")
            current_roles = {
                str(segment.get("material_id", "")): str(segment.get("role", ""))
                for segment in candidate.get("segments", [])
                if segment.get("role") in CORE_ROLES and str(segment.get("material_id", ""))
            }
            previous = {}
            for material_id in legacy_ids:
                role = current_roles.get(material_id, "legacy")
                key = f"{role}:01:{material_id}" if role in CORE_ROLES else f"legacy:00:{material_id}"
                previous[key] = max(1, int((durations_ms or {}).get(material_id, 1)))
        rate = duration_overlap(core, previous)
        if rate >= 0.60:
            return True, item, rate
    return False, None, 0.0


def solve_candidates(candidates: list[dict[str, Any]], bridge_budget: int, history: list[dict[str, Any]] | None = None, durations_ms: dict[str, int] | None = None, time_limit_seconds: float | None = None) -> tuple[list[dict[str, Any]], bool]:
    """Return a deterministic high-quality feasible portfolio.

    The workflow needs a valid, useful set of recipes, not a proof of the
    mathematical maximum.  Keep the old argument for CLI compatibility, but
    use a bounded greedy pass plus local replacement so candidate order does
    not decide the result.
    """
    del time_limit_seconds
    history = history or []
    usable = [item for item in candidates if not historical_overlap(item, history, durations_ms)[0]]

    def core_total(item: dict[str, Any]) -> int:
        return sum(core_durations(item, durations_ms).values())

    # Overlap is shared / shorter-total, so longer recipes dilute the shared
    # ratio and leave room for more non-overlapping siblings.  Sorting ties by
    # candidate_id alone let each product's first (short) recipe lock out every
    # longer sibling, collapsing the portfolio to one recipe per product.
    usable.sort(key=lambda item: (-score(item), -core_total(item), str(item["candidate_id"])))
    def can_add(item: dict[str, Any], selected: list[dict[str, Any]]) -> bool:
        used_bridges = set().union(*(bridge_ids(value) for value in selected)) if selected else set()
        if len(used_bridges | bridge_ids(item)) > bridge_budget:
            return False
        core = core_durations(item, durations_ms)
        return all(duration_overlap(core, core_durations(value, durations_ms)) < 0.60 for value in selected)

    def fill(seed: list[dict[str, Any]], excluded_ids: set[str] | None = None) -> list[dict[str, Any]]:
        excluded_ids = excluded_ids or set()
        selected = list(seed)
        for item in usable:
            if str(item["candidate_id"]) not in excluded_ids and item not in selected and can_add(item, selected):
                selected.append(item)
        return selected

    selected = fill([])
    # A bounded one-for-many replacement fixes the common greedy trap while
    # staying predictable for large candidate sets.
    improved = True
    rounds = 0
    while improved and rounds < 2 and selected:
        improved = False
        rounds += 1
        for index in range(len(selected)):
            trial = fill(selected[:index] + selected[index + 1:], {str(selected[index]["candidate_id"])})
            if len(trial) > len(selected) or (len(trial) == len(selected) and sum(score(item) for item in trial) > sum(score(item) for item in selected)):
                selected = trial
                improved = True
                break
    selected.sort(key=lambda item: str(item["candidate_id"]))
    return selected, True


def optimal_candidates(candidates: list[dict[str, Any]], bridge_budget: int, history: list[dict[str, Any]] | None = None, durations_ms: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Compatibility helper for callers using the historical function name."""
    return solve_candidates(candidates, bridge_budget, history, durations_ms)[0]


def choose_bridges(candidates: list[dict[str, Any]], count: int, history: list[dict[str, Any]] | None = None, durations_ms: dict[str, int] | None = None) -> tuple[list[str], list[dict[str, Any]]]:
    available = sorted({bridge for candidate in candidates for bridge in bridge_ids(candidate)})
    if count < 0 or count > len(available):
        raise ValueError(f"bridge-count must be between 0 and {len(available)}.")

    selected_candidates = optimal_candidates(candidates, count, history, durations_ms)
    selected = set().union(*(bridge_ids(item) for item in selected_candidates)) if selected_candidates else set()
    return sorted(selected), selected_candidates


def select_candidates(candidates: list[dict[str, Any]], bridges: set[str], history: list[dict[str, Any]] | None = None, durations_ms: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Compatibility API for selecting feasible candidates under bridge IDs."""
    eligible = [candidate for candidate in candidates if bridge_ids(candidate).issubset(bridges)]
    return optimal_candidates(eligible, len(bridges), history, durations_ms)


def build_capacity_rows(candidates: list[dict[str, Any]], history: list[dict[str, Any]] | None = None, durations_ms: dict[str, int] | None = None, time_limit_seconds: float | None = None) -> list[dict[str, Any]]:
    maximum = len({bridge for candidate in candidates for bridge in bridge_ids(candidate)})
    raw_rows = []
    for bridge_count in range(maximum + 1):
        selected_candidates, _feasible = solve_candidates(candidates, bridge_count, history, durations_ms, time_limit_seconds)
        selected_bridges = sorted(set().union(*(bridge_ids(item) for item in selected_candidates)) if selected_candidates else set())
        raw_rows.append(
            {
                "bridge_budget": bridge_count,
                "bridge_count": len(selected_bridges),
                "selected_bridge_ids": selected_bridges,
                "recipe_count": len(selected_candidates),
                "candidate_ids": [item["candidate_id"] for item in selected_candidates],
                "solver_status": "feasible",
                "quality_score": sum(score(item) for item in selected_candidates),
            }
        )
    # Keep only useful trade-offs: more bridge work is retained only when it
    # increases recipe count or quality.  The displayed count is the actual
    # number of bridge scripts used by that portfolio, never a budget.
    best_by_count: dict[int, dict[str, Any]] = {}
    for row in raw_rows:
        current = best_by_count.get(int(row["bridge_count"]))
        if current is None or (int(row["recipe_count"]), int(row["quality_score"])) > (int(current["recipe_count"]), int(current["quality_score"])):
            best_by_count[int(row["bridge_count"])] = row
    rows = sorted(best_by_count.values(), key=lambda item: (int(item["bridge_count"]), -int(item["recipe_count"]), -int(item["quality_score"])))
    frontier: list[dict[str, Any]] = []
    for row in rows:
        dominated = any(
            int(other["bridge_count"]) <= int(row["bridge_count"])
            and int(other["recipe_count"]) >= int(row["recipe_count"])
            and int(other["quality_score"]) >= int(row["quality_score"])
            and (
                int(other["bridge_count"]) < int(row["bridge_count"])
                or int(other["recipe_count"]) > int(row["recipe_count"])
                or int(other["quality_score"]) > int(row["quality_score"])
            )
            for other in rows
        )
        if not dominated:
            frontier.append(row)
    return frontier


def capacity_markdown(rows: list[dict[str, Any]], history_count: int = 0) -> str:
    lines = [
        "# 桥接容量表",
        "",
        f"历史方案数：{history_count}。核心 K/P/CTA 与本批和历史方案的重复度均严格小于 60%。",
        "Bridge 为 0 时是现有素材可直接执行的成片数；Bridge 大于 0 时是完成所列 Bridge 后可执行的成片数。",
        "",
        "| Bridge 条件 | 可执行成片数 | 求解状态 | 自动选择的 Bridge ID |",
        "|---:|---:|---|---|",
    ]
    for row in rows:
        bridge_text = "、".join(row["selected_bridge_ids"]) or "无"
        condition = "现有素材" if row["bridge_count"] == 0 else f"完成 {row['bridge_count']} 条"
        lines.append(f"| {condition} | {row['recipe_count']} | {row['solver_status']} | {bridge_text} |")
    return "\n".join(lines) + "\n"


def final_payload(selected: list[dict[str, Any]], durations_ms: dict[str, int] | None = None) -> list[dict[str, Any]]:
    payload = []
    for index, candidate in enumerate(selected, 1):
        payload.append(
            {
                "copy_id": f"文案 {index:02d}",
                "candidate_id": candidate["candidate_id"],
                "pre_roll_mode": str(candidate.get("pre_roll_mode", "none")),
                "pre_roll_asset_base": str(candidate.get("pre_roll_asset_base", "")),
                "semantic_check": candidate["semantic_check"],
                "segments": candidate["segments"],
                "core_durations_ms": core_durations(candidate, durations_ms),
            }
        )
    return payload


def selection_from_portfolio(candidates: list[dict[str, Any]], bridge_count: int, portfolio: dict[str, Any], candidate_sha256: str) -> tuple[list[str], list[dict[str, Any]]]:
    if portfolio.get("candidate_plan_sha256") != candidate_sha256:
        raise ValueError("Candidate plan changed after portfolio optimization.")
    row = next((item for item in portfolio.get("frontier", []) if item.get("bridge_count") == bridge_count), None)
    if not isinstance(row, dict):
        raise ValueError("Bridge budget is not present in the locked portfolio.")
    by_id = {str(item["candidate_id"]): item for item in candidates}
    candidate_ids = [str(item) for item in row.get("candidate_ids", [])]
    if len(candidate_ids) != len(set(candidate_ids)) or any(item not in by_id for item in candidate_ids):
        raise ValueError("Locked portfolio references unavailable candidates.")
    selected = [by_id[item] for item in candidate_ids]
    bridges = sorted(set().union(*(bridge_ids(item) for item in selected)) if selected else set())
    if bridges != sorted(map(str, row.get("selected_bridge_ids", []))) or len(bridges) > bridge_count:
        raise ValueError("Locked portfolio bridge set is inconsistent with its recipe list.")
    return bridges, selected


def main() -> None:
    parser = argparse.ArgumentParser(description="Calculate bridge capacity and select final recipe candidates.")
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--capacity-report", type=Path, required=True)
    parser.add_argument("--bridge-count", type=int)
    parser.add_argument("--selection-output", type=Path)
    parser.add_argument("--final-payload", type=Path)
    parser.add_argument("--history-recipes", type=Path, help="Active selections/finished recipes used for pre-capacity de-duplication.")
    parser.add_argument("--material-index", type=Path, help="Exact core clip durations for the unified repetition calculation.")
    parser.add_argument("--portfolio-output", type=Path, help="Immutable frontier used by capacity display and bridge selection.")
    parser.add_argument("--portfolio-solution", type=Path, help="Consume an existing locked portfolio instead of optimizing again.")
    parser.add_argument("--time-limit-seconds", type=float, help="兼容旧入口；当前选择使用确定性可行方案与局部改进。")
    args = parser.parse_args()

    candidates = validate_plan(load_json(args.candidates))
    history_payload = json.loads(args.history_recipes.read_text(encoding="utf-8-sig")) if args.history_recipes else {}
    history = list(history_payload.get("history", [])) if isinstance(history_payload, dict) else []
    durations_ms = material_durations(args.material_index)
    candidate_sha256 = hashlib.sha256(args.candidates.read_bytes()).hexdigest()
    rows: list[dict[str, Any]] = []
    if not args.portfolio_solution:
        rows = build_capacity_rows(candidates, history, durations_ms, args.time_limit_seconds)
        args.capacity_report.parent.mkdir(parents=True, exist_ok=True)
        args.capacity_report.write_text(capacity_markdown(rows, len(history)), encoding="utf-8")
    if args.portfolio_output:
        if not rows:
            raise ValueError("portfolio-output requires a newly calculated capacity frontier.")
        payload = {
            "schema_version": "1.0",
            "repetition_rule": "shared_core_duration / shorter_core_duration < 0.60",
            "core_roles": sorted(CORE_ROLES),
            "bridge_excluded_from_overlap": True,
            "history_count": len(history),
            "material_duration_ms": durations_ms,
            "candidate_plan_sha256": candidate_sha256,
            "frontier": rows,
        }
        args.portfolio_output.parent.mkdir(parents=True, exist_ok=True)
        args.portfolio_output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if rows:
        print(f"max_bridges={len(rows) - 1}")
        print(f"capacity_report={args.capacity_report}")

    if args.bridge_count is None:
        return
    if not args.selection_output or not args.final_payload:
        raise ValueError("selection-output and final-payload are required with bridge-count.")

    if args.portfolio_solution:
        portfolio = load_json(args.portfolio_solution)
        bridges, selected = selection_from_portfolio(candidates, args.bridge_count, portfolio, candidate_sha256)
    else:
        bridges, selected = choose_bridges(candidates, args.bridge_count, history, durations_ms)
    selection = {
        "schema_version": "2.0",
        "bridge_count": args.bridge_count,
        "selected_bridge_ids": bridges,
        "selected_candidate_ids": [item["candidate_id"] for item in selected],
    }
    args.selection_output.parent.mkdir(parents=True, exist_ok=True)
    args.selection_output.write_text(json.dumps(selection, ensure_ascii=False, indent=2), encoding="utf-8")
    args.final_payload.parent.mkdir(parents=True, exist_ok=True)
    args.final_payload.write_text(json.dumps(final_payload(selected, durations_ms), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"selected_recipes={len(selected)}")
    print(f"selection_output={args.selection_output}")
    print(f"final_payload={args.final_payload}")


if __name__ == "__main__":
    main()
