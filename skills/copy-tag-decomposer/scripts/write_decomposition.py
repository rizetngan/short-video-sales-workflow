#!/usr/bin/env python
"""Write decomposed copy sections into category folders and create a report."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


CATEGORIES = {
    "hook": "开头钩子",
    "product_info": "产品信息",
    "cta": "下单引导",
}
SOURCE_MAP_ROLES = {"hook": "hook", "product_info": "product", "cta": "cta"}


def safe_filename(value: str, fallback: str) -> str:
    value = value.strip() or fallback
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    return value[:80]


def load_records(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("JSON root must be a list.")
    records: list[dict[str, Any]] = []
    copy_ids: set[str] = set()
    source_ids: set[str] = set()
    for index, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Record {index} must be an object.")
        copy_id = safe_filename(str(item.get("copy_id", "")), f"文案{index:03d}")
        source_id = str(item.get("source_id", "")).strip()
        if not source_id:
            raise ValueError(f"{copy_id}: source_id is required for exact video/SRT binding.")
        if copy_id in copy_ids:
            raise ValueError(f"Duplicate copy_id: {copy_id}")
        if source_id in source_ids:
            raise ValueError(f"Duplicate source_id: {source_id}")
        copy_ids.add(copy_id)
        source_ids.add(source_id)
        item["copy_id"] = copy_id
        item["source_id"] = source_id
        for key in ("hook", "product_info", "cta"):
            item[key] = str(item.get(key, "")).strip()
        if not any(item[key] for key in ("hook", "product_info", "cta")):
            raise ValueError(f"{copy_id}: at least one real copy segment is required.")
        item.setdefault("notes", "")
        records.append(item)
    return records


def resolve_dirs(args: argparse.Namespace) -> dict[str, Path]:
    source_parent = args.source.resolve().parent
    if args.root:
        base = args.root.resolve()
        return {key: base / folder for key, folder in CATEGORIES.items()}
    return {
        "hook": args.hook_dir.resolve() if args.hook_dir else source_parent / CATEGORIES["hook"],
        "product_info": args.product_dir.resolve()
        if args.product_dir
        else source_parent / CATEGORIES["product_info"],
        "cta": args.cta_dir.resolve() if args.cta_dir else source_parent / CATEGORIES["cta"],
    }


def short(text: str, limit: int = 42) -> str:
    compact = re.sub(r"\s+", "", text)
    return compact[:limit] + ("..." if len(compact) > limit else "")


def write_outputs(
    records: list[dict[str, Any]],
    dirs: dict[str, Path],
    report_path: Path,
    source_map_path: Path,
) -> None:
    for directory in dirs.values():
        directory.mkdir(parents=True, exist_ok=True)

    rows: list[str] = []
    missing_rows: list[str] = []
    source_map_records: list[dict[str, Any]] = []
    for index, record in enumerate(records, start=1):
        copy_id = safe_filename(str(record.get("copy_id", "")), f"文案{index:03d}")
        filename = f"{copy_id}.txt"
        missing: list[str] = []
        roles: list[str] = []

        for key in CATEGORIES:
            text = str(record.get(key, "")).strip()
            target = dirs[key] / filename
            if not text:
                missing.append(CATEGORIES[key])
                if target.exists():
                    try:
                        target.unlink()
                    except OSError:
                        pass
                continue
            target.write_text(text + "\n", encoding="utf-8")
            roles.append(SOURCE_MAP_ROLES[key])

        source_id = str(record["source_id"]).strip()
        note = str(record.get("notes", "")).strip()
        abnormal = "；".join(missing + ([note] if note else [])) or "无"
        rows.append(
            f"| {copy_id} | {source_id} | {short(str(record['hook']))} | "
            f"{short(str(record['product_info']))} | {short(str(record['cta']))} | {abnormal} |"
        )
        if abnormal != "无":
            missing_rows.append(f"- {copy_id}：{abnormal}")
        source_map_records.append({
            "copy_id": copy_id,
            "source_id": source_id,
            "roles": roles,
            "missing_roles": [SOURCE_MAP_ROLES[key] for key in CATEGORIES if SOURCE_MAP_ROLES[key] not in roles],
        })

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_report(records, dirs, rows, missing_rows), encoding="utf-8")
    source_map_path.parent.mkdir(parents=True, exist_ok=True)
    source_map_path.write_text(
        json.dumps({"schema_version": "1.0", "copies": source_map_records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def build_report(
    records: list[dict[str, Any]],
    dirs: dict[str, Path],
    rows: list[str],
    missing_rows: list[str],
) -> str:
    return "\n".join(
        [
            "# 文案拆解报告",
            "",
            "## 1. 任务信息",
            "",
            f"- 成功拆解文案数量：{len(records)}",
            "- 拆解类型：开头钩子 / 产品信息 / 下单引导",
            "- 处理原则：只拆解归档，不重构，不新增产品事实",
            "",
            "## 2. 输出路径",
            "",
            f"- 开头钩子：{dirs['hook']}",
            f"- 产品信息：{dirs['product_info']}",
            f"- 下单引导：{dirs['cta']}",
            "",
            "## 3. 拆解统计",
            "",
            f"- 开头钩子文件数：{len(list(dirs['hook'].glob('*.txt')))}",
            f"- 产品信息文件数：{len(list(dirs['product_info'].glob('*.txt')))}",
            f"- 下单引导文件数：{len(list(dirs['cta'].glob('*.txt')))}",
            "",
            "## 4. 拆解明细",
            "",
            "| 编号 | 来源 | 开头钩子摘要 | 产品信息摘要 | 下单引导摘要 | 异常 |",
            "|---|---|---|---|---|---|",
            *rows,
            "",
            "## 5. 缺失与异常",
            "",
            *(missing_rows or ["- 无"]),
            "",
            "## 6. 自检清单",
            "",
            "- [x] 已生成三个分类文件夹",
            "- [x] 真实文案段已按角色和文案编号落盘",
            "- [x] 缺失角色未写入占位素材",
            "- [x] 已生成拆解报告与来源映射",
            "- [ ] 人工复核拆分边界",
            "",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Write copy decomposition files and report.")
    parser.add_argument("json_file", type=Path)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--hook-dir", type=Path)
    parser.add_argument("--product-dir", type=Path)
    parser.add_argument("--cta-dir", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--source-map", type=Path)
    args = parser.parse_args()

    records = load_records(args.json_file)
    dirs = resolve_dirs(args)
    report_path = args.report.resolve() if args.report else args.source.resolve().parent / "拆解报告.md"
    source_map_path = args.source_map.resolve() if args.source_map else report_path.parent / "文案拆解来源映射.json"
    write_outputs(records, dirs, report_path, source_map_path)
    print(f"report={report_path}")
    print(f"source_map={source_map_path}")


if __name__ == "__main__":
    main()
