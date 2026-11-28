import argparse
import json
import os
import docx


BRIDGE_TYPES = {"ai_bridge", "ai_smoothing", "source_adapted"}


def from_segments_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    items = []
    for recipe in data:
        copy_id = recipe.get("copy_id", "")
        for idx, seg in enumerate(recipe.get("segments", []), 1):
            if seg.get("source_type") in BRIDGE_TYPES:
                text = seg.get("text", "").strip()
                if text:
                    items.append({
                        "copy_id": copy_id,
                        "segment_index": idx,
                        "bridge_id": seg.get("bridge_id", ""),
                        "text": text,
                        "source_type": seg.get("source_type"),
                    })
    return items


def from_docx(path):
    document = docx.Document(path)
    current_copy = ""
    items = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if text.startswith("文案"):
            current_copy = text
        for idx, run in enumerate(paragraph.runs, 1):
            run_text = run.text.strip()
            if not run_text:
                continue
            color = run.font.color.rgb if run.font.color and run.font.color.rgb else None
            if str(color) == "0070C0":
                items.append({
                    "copy_id": current_copy,
                    "segment_index": idx,
                    "text": run_text,
                    "source_type": "blue_run",
                })
    return items


def write_markdown(items, output_path):
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("# 桥接文案清单\n\n")
        if not items:
            f.write("本次没有检测到桥接文案。\n")
            return
        f.write("| 编号 | 桥接 ID | 所属文案 | 桥接文案 | 类型 |\n")
        f.write("|---|---|---|---|---|\n")
        for idx, item in enumerate(items, 1):
            text = item["text"].replace("|", "｜")
            f.write(f"| {idx:03d} | {item.get('bridge_id', '')} | {item.get('copy_id', '')} | {text} | {item.get('source_type', '')} |\n")


def main():
    parser = argparse.ArgumentParser(description="Extract bridge copy list from recomposition JSON or DOCX.")
    parser.add_argument("--input", required=True, help="Input JSON generated for render_docx.py, or final DOCX")
    parser.add_argument("--output-md", required=True, help="Output bridge copy list markdown")
    parser.add_argument("--output-json", help="Optional output bridge copy list JSON")
    args = parser.parse_args()

    ext = os.path.splitext(args.input)[1].lower()
    items = from_segments_json(args.input) if ext == ".json" else from_docx(args.input)
    os.makedirs(os.path.dirname(args.output_md), exist_ok=True)
    write_markdown(items, args.output_md)
    if args.output_json:
        os.makedirs(os.path.dirname(args.output_json), exist_ok=True)
        with open(args.output_json, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"Bridge items: {len(items)}")
    print(f"Markdown: {args.output_md}")


if __name__ == "__main__":
    main()
