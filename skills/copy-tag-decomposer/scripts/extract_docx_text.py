#!/usr/bin/env python
"""Extract readable body text from a DOCX while preserving paragraph order."""

from __future__ import annotations

import argparse
from pathlib import Path

from docx import Document


def extract_text(path: Path) -> str:
    document = Document(path)
    parts: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if text:
            parts.append(text)
    return "\n\n".join(parts) + ("\n" if parts else "")


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract text from a DOCX file.")
    parser.add_argument("docx", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()

    text = extract_text(args.docx)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()

