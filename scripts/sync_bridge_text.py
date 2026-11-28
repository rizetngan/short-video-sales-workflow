#!/usr/bin/env python
"""Sync user-edited Bridge paragraphs into the selected source map."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

import docx


def normalize(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def parse_word(path: Path) -> list[dict[str, object]]:
    document = docx.Document(path)
    copies: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        match = re.match(r"^文案\s*\d+", text)
        if match:
            if current:
                copies.append(current)
            current = {"copy_id": text, "segments": []}
            continue
        if current is not None:
            current["segments"].append(text)  # type: ignore[index]
    if current:
        copies.append(current)
    return copies


def sync(word_path: Path, source_map_path: Path, report_path: Path) -> dict[str, object]:
    payload = json.loads(source_map_path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, list):
        raise ValueError("来源映射必须是 JSON 数组")
    word_copies = {str(item["copy_id"]): list(item["segments"]) for item in parse_word(word_path)}
    changed: list[str] = []
    for recipe in payload:
        copy_id = str(recipe.get("copy_id", ""))
        word_segments = word_copies.get(copy_id)
        source_segments = list(recipe.get("segments", []))
        if word_segments is None or len(word_segments) != len(source_segments):
            raise ValueError(f"{copy_id}: Word 段落数量与来源映射不一致")
        for index, source_segment in enumerate(source_segments):
            if str(source_segment.get("role", "")) != "bridge":
                continue
            text = str(word_segments[index]).strip()
            if not text:
                raise ValueError(f"{copy_id}: Bridge 文案不能为空")
            if text != str(source_segment.get("text", "")).strip():
                source_segment["text"] = text
                changed.append(f"{copy_id}:{index + 1}")
    report = {"schema_version": "1.0", "word": str(word_path), "source_map": str(source_map_path), "changed_bridges": changed}
    temporary = source_map_path.with_name(f".{source_map_path.name}.sync.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, source_map_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--word", type=Path, required=True)
    parser.add_argument("--source-map", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    payload = sync(args.word, args.source_map, args.report)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
