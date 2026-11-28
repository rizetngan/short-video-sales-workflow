#!/usr/bin/env python
"""Render recomposed marketing copy segments to a clean DOCX deliverable."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor


NORMAL_TYPES = {"source_exact", "source_recombined"}
ADDED_TYPES = {"source_adapted", "ai_bridge", "ai_smoothing"}
KNOWN_TYPES = NORMAL_TYPES | ADDED_TYPES


def add_shading(run, fill: str) -> None:
    rpr = run._r.get_or_add_rPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    rpr.append(shd)


def style_run(run, source_type: str) -> None:
    run.font.name = "Microsoft YaHei"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    run.font.size = Pt(11)
    if source_type in ADDED_TYPES:
        run.font.color.rgb = RGBColor(0x00, 0x70, 0xC0)
        add_shading(run, "DDEBF7")
    else:
        run.font.color.rgb = RGBColor(0x00, 0x00, 0x00)


def add_segment(paragraph, text: str, source_type: str) -> None:
    lines = text.splitlines() or [""]
    for idx, line in enumerate(lines):
        if idx:
            paragraph.add_run().add_break(WD_BREAK.LINE)
        run = paragraph.add_run(line)
        style_run(run, source_type)


def validate_payload(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("Input JSON must be a list of copy objects.")
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("Each copy object must be a JSON object.")
        if "copy_id" not in item or "segments" not in item:
            raise ValueError("Each copy object requires copy_id and segments.")
        if not isinstance(item["segments"], list) or not item["segments"]:
            raise ValueError(f"{item['copy_id']} must contain non-empty segments.")
        for segment in item["segments"]:
            if not isinstance(segment, dict):
                raise ValueError(f"{item['copy_id']} has a non-object segment.")
            if "text" not in segment or "source_type" not in segment:
                raise ValueError(f"{item['copy_id']} segment requires text and source_type.")
            if segment["source_type"] not in KNOWN_TYPES:
                raise ValueError(
                    f"{item['copy_id']} has unknown source_type: {segment['source_type']!r}."
                )
    return payload


def render_docx(copies: list[dict[str, Any]], output_path: Path) -> None:
    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(11)

    for copy_index, copy in enumerate(copies):
        if copy_index:
            document.add_paragraph()

        title = document.add_paragraph()
        title_run = title.add_run(str(copy["copy_id"]))
        title_run.bold = True
        title_run.font.name = "Microsoft YaHei"
        title_run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        title_run.font.size = Pt(14)

        for segment in copy["segments"]:
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.line_spacing = 1.3
            add_segment(paragraph, str(segment["text"]), str(segment["source_type"]))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(output_path)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render copy segments into a DOCX with added content styled blue."
    )
    parser.add_argument("input_json", type=Path)
    parser.add_argument("output_docx", type=Path)
    args = parser.parse_args()

    payload = json.loads(args.input_json.read_text(encoding="utf-8-sig"))
    copies = validate_payload(payload)
    render_docx(copies, args.output_docx)


if __name__ == "__main__":
    main()
