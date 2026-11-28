"""独立复核批次内画面重复率（K/P/CTA 核心段时长口径）。

用法：
    python scripts/check_overlap.py "<项目根目录>" [--out 报告路径]

口径与工作流完全一致（scripts/portfolio_rules.py）：
    shared = Σ min(左[key], 右[key])  仅统计 hook/product/cta 三段
    overlap = shared / min(左总时长, 右总时长)
    红线：必须严格小于 0.60

时长来源优先级：
    1) 配方中已固化的 core_durations_ms（不依赖切片文件是否还在磁盘上）
    2) 回退：portfolio_rules.core_durations(segments)，从 segment.srt 读时长
"""
from __future__ import annotations

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from portfolio_rules import MAX_CORE_OVERLAP, core_durations, duration_overlap  # noqa: E402


def load_copies(project_root: Path) -> list[dict]:
    manifest = project_root / "工作区" / "最终混剪执行配方.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    return list(data.get("copies", []))


def copy_core(copy: dict) -> dict[str, int]:
    fixed = copy.get("core_durations_ms")
    if isinstance(fixed, dict) and fixed:
        return {str(k): int(v) for k, v in fixed.items()}
    return core_durations(list(copy.get("segments", [])))


def build_report(project_root: Path) -> tuple[str, int]:
    copies = load_copies(project_root)
    cores = [(str(c["copy_id"]), copy_core(c)) for c in copies]
    pairs = list(combinations(range(len(cores)), 2))
    violations: list[tuple[str, str, float]] = []
    scored: list[tuple[float, str, str]] = []
    for i, j in pairs:
        left_id, left = cores[i]
        right_id, right = cores[j]
        rate = duration_overlap(left, right)
        scored.append((rate, left_id, right_id))
        if rate >= MAX_CORE_OVERLAP:
            violations.append((left_id, right_id, rate))
    scored.sort(reverse=True)

    buckets = {"<30%": 0, "30–45%": 0, "45–60%": 0, "≥60%（违规）": 0}
    for rate, _, _ in scored:
        if rate < 0.30:
            buckets["<30%"] += 1
        elif rate < 0.45:
            buckets["30–45%"] += 1
        elif rate < MAX_CORE_OVERLAP:
            buckets["45–60%"] += 1
        else:
            buckets["≥60%（违规）"] += 1

    lines = [
        f"# 画面重复率独立复核 · {project_root.name}",
        "",
        "## 结论",
        "",
        f"- 复核条数：**{len(cores)}** 条成片",
        f"- 两两比对对数：**{len(pairs)}** 对",
        f"- 违规对数（重复度 ≥ 60%）：**{len(violations)}**",
        f"- 最大重复度：**{scored[0][0]:.1%}**（{scored[0][1]} × {scored[0][2]}）" if scored else "- 无可比对数据",
        f"- 判定：{'**通过**，全部严格小于 60%。' if not violations else '**不通过**，存在越线组合，见下表。'}",
        "",
        "## 口径",
        "",
        "- 只统计 hook / product / cta 三段时长，前贴、桥接句、BGM 不参与。",
        "- 重复度 = 共享核心段时长 ÷ 两条中较短一条的核心段总时长。",
        "- 红线来自 `scripts/portfolio_rules.py` 的 `MAX_CORE_OVERLAP = 0.60`（严格小于）。",
        "",
        "## 分布",
        "",
        "| 区间 | 对数 |",
        "|---|---:|",
    ]
    for name in ("<30%", "30–45%", "45–60%", "≥60%（违规）"):
        lines.append(f"| {name} | {buckets[name]} |")

    lines += ["", "## 重复度最高的 10 对", "", "| 文案 A | 文案 B | 重复度 |", "|---|---|---:|"]
    for rate, a, b in scored[:10]:
        lines.append(f"| {a} | {b} | {rate:.1%} |")

    if violations:
        lines += ["", "## 违规明细", "", "| 文案 A | 文案 B | 重复度 |", "|---|---|---:|"]
        for a, b, rate in violations:
            lines.append(f"| {a} | {b} | {rate:.1%} |")

    lines += [
        "",
        "## 每条成片的核心段构成",
        "",
        "| 文案 | 核心段数 | 核心总时长(秒) |",
        "|---|---:|---:|",
    ]
    for cid, core in cores:
        lines.append(f"| {cid} | {len(core)} | {sum(core.values()) / 1000:.1f} |")
    lines.append("")
    return "\n".join(lines), len(violations)


def main() -> None:
    parser = argparse.ArgumentParser(description="复核批次内画面重复率是否全部 < 60%。")
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    text, violations = build_report(args.project_root)
    out = args.out or (args.project_root / "工作区" / "画面重复率复核报告.md")
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n报告已写入: {out}")
    sys.exit(1 if violations else 0)


if __name__ == "__main__":
    main()
