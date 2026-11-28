#!/usr/bin/env python
"""Turn the user-saved recomposition DOCX into a validated executable video manifest."""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any

import docx

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
from portfolio_rules import core_durations


VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv"}


def normalize(text: str) -> str:
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", text)).lower()


def is_blue(paragraph: Any) -> bool:
    for run in paragraph.runs:
        color = run.font.color.rgb if run.font.color and run.font.color.rgb else None
        if str(color) == "0070C0":
            return True
    return False


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def parse_word(path: Path) -> list[dict[str, Any]]:
    document = docx.Document(path)
    copies: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        if re.match(r"^文案\s*\d+", text):
            if current:
                copies.append(current)
            current = {"copy_id": text, "segments": []}
            continue
        if current is None:
            continue
        current["segments"].append({"text": text, "is_blue": is_blue(paragraph)})
    if current:
        copies.append(current)
    return copies


def bridge_library(folder: Path, report_path: Path | None = None) -> list[dict[str, str]]:
    report_by_srt: dict[str, dict[str, str]] = {}
    if report_path and report_path.is_file():
        report = load_json(report_path)
        for item in report.get("files", []):
            bridge_id = str(item.get("bridge_id", "")).strip()
            srt_name = str(item.get("srt", "")).strip()
            if srt_name:
                report_by_srt[srt_name] = {
                    "bridge_id": bridge_id,
                    "asset_class": str(item.get("asset_class", "")).strip(),
                }
    entries = []
    for srt in folder.glob("*.srt"):
        video = next((srt.with_suffix(ext) for ext in VIDEO_SUFFIXES if srt.with_suffix(ext).exists()), None)
        if not video:
            continue
        text = re.sub(r"\d+\s+\d{2}:\d{2}:\d{2},\d{3}\s+-->\s+\d{2}:\d{2}:\d{2},\d{3}\s+", "", srt.read_text(encoding="utf-8-sig"))
        report_item = report_by_srt.get(srt.name, {})
        entries.append({
            "asset_base": srt.stem,
            "text": text,
            "video": str(video),
            "srt": str(srt),
            "bridge_id": report_item.get("bridge_id", ""),
            "asset_class": report_item.get("asset_class", ""),
        })
    return entries


def find_exact(text: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    target = normalize(text)
    return [entry for entry in entries if normalize(str(entry.get("text", ""))) == target]


def fuzzy_threshold(text: str) -> float:
    return 0.82 if len(normalize(text)) <= 8 else 0.90


def resolve_text(text: str, entries: list[dict[str, Any]], expected_role: str = "") -> tuple[dict[str, Any] | None, str, str]:
    pool = [entry for entry in entries if not expected_role or entry.get("role") == expected_role]
    exact = find_exact(text, pool)
    if len(exact) == 1:
        return exact[0], "exact", ""
    if len(exact) > 1:
        # Multiple historical/new files may carry the same valid subtitle.
        # They are equivalent evidence for this bridge text; choose one
        # deterministically instead of requiring duplicate physical assets.
        return sorted(exact, key=lambda entry: (str(entry.get("asset_base", "")), str(entry.get("video", ""))))[0], "exact-shared", ""

    target = normalize(text)
    scores = sorted(
        ((difflib.SequenceMatcher(None, target, normalize(str(entry.get("text", "")))).ratio(), entry) for entry in pool),
        key=lambda item: item[0],
        reverse=True,
    )
    if not scores or scores[0][0] < fuzzy_threshold(text):
        return None, "", "unmatched"
    score, match = scores[0]
    second_score = scores[1][0] if len(scores) > 1 else 0.0
    if score - second_score < 0.08:
        return None, "", f"ambiguous fuzzy match ({score:.3f} vs {second_score:.3f})"
    return match, f"fuzzy:{score:.3f}", ""


def resolve_bridge(text: str, pool: list[dict[str, Any]], copy_id: str, bridge_id: str = "") -> tuple[dict[str, Any] | None, str, str]:
    if bridge_id:
        identified = [entry for entry in pool if entry.get("bridge_id") == bridge_id and normalize(entry.get("text", "")) == normalize(text)]
        if len(identified) == 1:
            return identified[0], "bridge-id", ""
        if len(identified) > 1:
            return None, "", "ambiguous bridge_id match"
    match_num = re.search(r"\d+", copy_id)
    if match_num:
        num = int(match_num.group())
        target_index = num - 10
        for entry in pool:
            stem = entry["asset_base"].strip()
            stem_num_match = re.search(r"\d+", stem)
            if stem_num_match and int(stem_num_match.group()) == target_index:
                if normalize(entry["text"]) == normalize(text):
                    return entry, "exact", ""
    return resolve_text(text, pool)


def pre_roll_path(preroll_dir: Path, asset_base: str) -> str:
    path = preroll_dir / f"{asset_base}.mp4"
    return str(path) if path.exists() else ""


def source_maps(payload: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return {str(item["copy_id"]): list(item.get("segments", [])) for item in payload}


def source_copy(payload: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item["copy_id"]): dict(item) for item in payload}


def validate_structure(copy_id: str, segments: list[dict[str, Any]]) -> str:
    roles = [str(segment.get("role", "")) for segment in segments]
    if not roles:
        return f"{copy_id}: no resolved segments"

    product_index = None
    cta_index = None
    for index, role in enumerate(roles):
        if role == "product" and product_index is None:
            product_index = index
        if role == "cta" and cta_index is None:
            cta_index = index

    if product_index is None or cta_index is None or cta_index != len(roles) - 1:
        return f"{copy_id}: invalid final role order {roles}"
    if product_index == 0:
        return f"{copy_id}: invalid final role order {roles}"

    bridge_positions = [index for index, role in enumerate(roles) if role == "bridge"]
    if len(bridge_positions) > 1:
        return f"{copy_id}: invalid final role order {roles}"

    hook_count = product_index - (1 if bridge_positions else 0)
    if hook_count < 1 or hook_count > 3:
        return f"{copy_id}: invalid final role order {roles}"

    expected = ["hook"] * hook_count
    if bridge_positions:
        if bridge_positions[0] != hook_count:
            return f"{copy_id}: bridge must follow the last hook exactly, got {roles}"
        expected.append("bridge")
    expected.extend(["product", "cta"])
    if roles != expected:
        return f"{copy_id}: invalid final role order {roles}"

    hook_material_ids = [str(segment.get("material_id", "")) for segment in segments[:hook_count]]
    if len(set(hook_material_ids)) != len(hook_material_ids):
        return f"{copy_id}: hook material_id must be unique"
    return ""


def build_manifest(word_copies, source_payload, material_index, bridge_dir: Path, preroll_dir: Path, bridge_report: Path | None = None):
    source_by_copy = source_maps(source_payload)
    source_meta_by_copy = source_copy(source_payload)
    materials = list(material_index.get("materials", []))
    bridges = bridge_library(bridge_dir, bridge_report)
    copies = []
    errors = []

    for copy in word_copies:
        copy_id = copy["copy_id"]
        original_segments = source_by_copy.get(copy_id, [])
        original_meta = source_meta_by_copy.get(copy_id, {})
        pre_roll_mode = str(original_meta.get("pre_roll_mode", "matched")).strip() or "matched"
        resolved = []
        for index, segment in enumerate(copy["segments"]):
            text = segment["text"]
            original = original_segments[index] if index < len(original_segments) else None
            if original and normalize(text) == normalize(str(original.get("text", ""))):
                if original.get("role") == "bridge":
                    match, match_mode, problem = resolve_bridge(text, bridges, copy_id, str(original.get("bridge_id", "")))
                    role = "bridge"
                else:
                    matches = [item for item in materials if item.get("material_id") == original.get("material_id")]
                    match = matches[0] if len(matches) == 1 else None
                    match_mode = "source-map"
                    problem = "missing source-map material" if not match else ""
                    role = str(original.get("role", ""))
            elif segment["is_blue"]:
                match, match_mode, problem = resolve_bridge(text, bridges, copy_id)
                role = "bridge"
            else:
                expected_role = str(original.get("role", "")) if original else ""
                match, match_mode, problem = resolve_text(text, materials, expected_role)
                role = str(match.get("role", "")) if match else ""

            if not match:
                errors.append(f"{copy_id} segment {index + 1}: {problem} text: {text[:40]}")
                continue
            resolved.append(
                {
                    "role": role,
                    "text": text,
                    "source_type": "ai_bridge" if role == "bridge" else str(original.get("source_type", "source_exact") if original else "source_exact"),
                    "material_id": str(match.get("material_id", "")),
                    "asset_base": str(match["asset_base"]),
                    "video": str(match["video"]),
                    "srt": str(match["srt"]),
                    "pre_roll_asset_base": str(match.get("pre_roll_asset_base", "")),
                    "asset_class": str(match.get("asset_class", "")),
                    "match_mode": match_mode,
                }
            )

        structure_error = validate_structure(copy_id, resolved)
        if structure_error:
            errors.append(structure_error)
        hook = next((item for item in resolved if item["role"] == "hook"), None)
        if pre_roll_mode not in {"matched", "none"}:
            errors.append(f"{copy_id}: invalid pre_roll_mode {pre_roll_mode}")
        if pre_roll_mode == "none":
            pre_roll_video = ""
        else:
            pre_roll_video = pre_roll_path(preroll_dir, str(hook["pre_roll_asset_base"])) if hook else ""
        copies.append(
            {
                "copy_id": copy_id,
                "pre_roll_mode": pre_roll_mode,
                "pre_roll_video": pre_roll_video,
                "segments": resolved,
                "core_durations_ms": core_durations(resolved),
            }
        )

    return {"schema_version": "2.0", "copies": copies, "errors": errors}


def report_markdown(manifest: dict[str, Any]) -> str:
    lines = ["# 最终混剪校验报告", "", "## 结果", ""]
    if manifest["errors"]:
        lines.extend(["- 校验失败，不能混剪。", "", "## 问题", "", *[f"- {item}" for item in manifest["errors"]]])
    else:
        lines.extend([f"- 校验通过：{len(manifest['copies'])} 条文案可混剪。", "", "## 素材映射", "", "| 文案 | 前贴 | 片段数 | 受控模糊匹配 |", "|---|---|---:|---:|"])
        for copy in manifest["copies"]:
            pre_roll = Path(copy["pre_roll_video"]).name if copy["pre_roll_video"] else "无"
            fuzzy_count = sum(1 for segment in copy["segments"] if str(segment.get("match_mode", "")).startswith("fuzzy:"))
            lines.append(f"| {copy['copy_id']} | {pre_roll} | {len(copy['segments'])} | {fuzzy_count} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate user-saved Word and generate exact final mix manifest.")
    parser.add_argument("--word", type=Path, required=True)
    parser.add_argument("--source-map", type=Path, required=True)
    parser.add_argument("--material-index", type=Path, required=True)
    parser.add_argument("--bridge-dir", type=Path, required=True)
    parser.add_argument("--bridge-report", type=Path)
    parser.add_argument("--preroll-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    payload = load_json(args.source_map)
    if not isinstance(payload, list):
        raise ValueError("Source map must be a JSON list.")
    manifest = build_manifest(parse_word(args.word), payload, load_json(args.material_index), args.bridge_dir, args.preroll_dir, args.bridge_report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report_markdown(manifest), encoding="utf-8")
    print(f"copies={len(manifest['copies'])}")
    print(f"errors={len(manifest['errors'])}")
    print(f"output={args.output}")
    if manifest["errors"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
