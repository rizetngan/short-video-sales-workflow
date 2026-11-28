#!/usr/bin/env python
"""Validate copy recomposer deliverables before handoff."""

from __future__ import annotations

import argparse
import json
import re
import zipfile
from pathlib import Path
from typing import Any


ADDED_TYPES = {"source_adapted", "ai_bridge", "ai_smoothing"}


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text)


def load_payload(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, list):
        raise ValueError("Input JSON must be a list.")
    return payload


def collect_added_text(payload: list[dict[str, Any]]) -> list[str]:
    added: list[str] = []
    for copy in payload:
        for segment in copy.get("segments", []):
            if segment.get("source_type") in ADDED_TYPES:
                text = str(segment.get("text", "")).strip()
                if text:
                    added.append(text)
    return added


def read_docx_xml(path: Path) -> str:
    with zipfile.ZipFile(path) as docx:
        return docx.read("word/document.xml").decode("utf-8")


def validate(input_json: Path, output_docx: Path, output_md: Path) -> None:
    missing = [str(path) for path in (input_json, output_docx, output_md) if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing required deliverable(s): " + ", ".join(missing))

    payload = load_payload(input_json)
    added_texts = collect_added_text(payload)
    md_text = output_md.read_text(encoding="utf-8-sig")

    if "## 8. 新增内容清单" not in md_text:
        raise ValueError("Markdown must include '## 8. 新增内容清单'.")

    normalized_md = normalize(md_text)
    missing_added = [text for text in added_texts if normalize(text) not in normalized_md]
    if missing_added:
        preview = " | ".join(text[:40] for text in missing_added[:3])
        raise ValueError("Added Word segment(s) missing from Markdown 新增内容清单: " + preview)

    if added_texts:
        docx_xml = read_docx_xml(output_docx)
        if "0070C0" not in docx_xml or "DDEBF7" not in docx_xml:
            raise ValueError("DOCX has added segments but no blue font/light blue shading markers.")
    elif "本次无 Skill 额外新增内容" not in md_text:
        raise ValueError("No added segments found; Markdown must state '本次无 Skill 额外新增内容'.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate Word and Markdown recomposer deliverables.")
    parser.add_argument("input_json", type=Path)
    parser.add_argument("output_docx", type=Path)
    parser.add_argument("output_md", type=Path)
    args = parser.parse_args()

    validate(args.input_json, args.output_docx, args.output_md)
    print("deliverables ok")


if __name__ == "__main__":
    main()
