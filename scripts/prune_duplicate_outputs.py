"""从已产出成片中剔除画面重复度 ≥60% 的条目，保留最大互不重复子集。

判定用「素材口径」：同一 material_id 只算一次时长，忽略出现顺序与 role 序号
（工作流内置 key 带序号，会把「素材相同、Hook 换顺序」漏判为不重复）。

保留策略：最大独立集（按时长降序贪心 + 随机重启 + 局部替换），保留条数最大化。
被剔除的成片移动到 素材/成片_重复剔除_<时间戳>/，不做硬删除。

用法：
    python scripts/prune_duplicate_outputs.py "<项目根目录>" [--apply] [--restarts 300]
不加 --apply 只输出方案，不改动任何文件。
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from datetime import datetime
from itertools import combinations
from pathlib import Path

MAX_RATE = 0.60
CORE_ROLES = {"hook", "product", "cta"}


def load_items(project_root: Path) -> list[tuple[str, dict[str, int], Path]]:
    data = json.loads((project_root / "工作区" / "最终混剪执行配方.json").read_text(encoding="utf-8"))
    out_dir = project_root / "素材" / "成片"
    items = []
    for copy in data.get("copies", []):
        copy_id = str(copy["copy_id"])
        core: dict[str, int] = {}
        for key, value in (copy.get("core_durations_ms") or {}).items():
            material = str(key).split(":")[-1]
            core[material] = max(core.get(material, 0), int(value))
        items.append((copy_id, core, out_dir / f"{copy_id.replace(' ', '_')}.mp4"))
    return items


def overlap(left: dict[str, int], right: dict[str, int]) -> float:
    shared = sum(min(left[k], right[k]) for k in left.keys() & right.keys())
    if not shared:
        return 0.0
    return shared / min(sum(left.values()), sum(right.values()))


def build_conflicts(cores: list[dict[str, int]]) -> tuple[list[set[int]], dict[tuple[int, int], float]]:
    by_material: dict[str, list[int]] = {}
    for index, core in enumerate(cores):
        for material in core:
            by_material.setdefault(material, []).append(index)
    conflicts: list[set[int]] = [set() for _ in cores]
    rates: dict[tuple[int, int], float] = {}
    for indices in by_material.values():
        for a, b in combinations(sorted(indices), 2):
            if (a, b) in rates:
                continue
            rate = overlap(cores[a], cores[b])
            rates[(a, b)] = rate
            if rate >= MAX_RATE:
                conflicts[a].add(b)
                conflicts[b].add(a)
    return conflicts, rates


def solve(cores: list[dict[str, int]], conflicts: list[set[int]], restarts: int) -> list[int]:
    order = sorted(range(len(cores)), key=lambda i: -sum(cores[i].values()))
    best: list[int] = []
    for attempt in range(restarts + 1):
        sequence = list(order) if attempt == 0 else random.sample(order, len(order))
        chosen: list[int] = []
        blocked: set[int] = set()
        for index in sequence:
            if index in blocked:
                continue
            chosen.append(index)
            blocked.update(conflicts[index])
        chosen = local_replace(chosen, conflicts, len(cores))
        if len(chosen) > len(best):
            best = chosen
    return sorted(best)


def local_replace(chosen: list[int], conflicts: list[set[int]], total: int) -> list[int]:
    """用一个未选中的节点替换掉冲突数最多的已选节点，若能腾出空间则替换。"""
    for _ in range(6):
        chosen_set = set(chosen)
        candidates_out = [i for i in range(total) if i not in chosen_set]
        if not candidates_out:
            break
        target = max(chosen, key=lambda i: len(conflicts[i] & chosen_set))
        neighbours = conflicts[target] & chosen_set
        if len(neighbours) < 2:
            break
        replacement = None
        for candidate in candidates_out:
            if not (conflicts[candidate] & (chosen_set - {target})):
                replacement = candidate
                break
        if replacement is None:
            break
        chosen = [replacement if i == target else i for i in chosen]
    return chosen


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--apply", action="store_true", help="真正移动文件；不加则只输出方案")
    parser.add_argument("--restarts", type=int, default=300)
    args = parser.parse_args()
    random.seed(20261015)

    items = load_items(args.project_root)
    cores = [core for _, core, _ in items]
    conflicts, rates = build_conflicts(cores)
    keep_indices = solve(cores, conflicts, args.restarts)
    keep_set = set(keep_indices)

    print(f"批次：{args.project_root.name}　成片 {len(items)} 条")
    print(f"冲突对数（≥60%）：{sum(len(c) for c in conflicts) // 2}")
    print(f"保留：{len(keep_indices)} 条　剔除：{len(items) - len(keep_indices)} 条\n")

    drop_rows = []
    for index, (copy_id, core, path) in enumerate(items):
        if index in keep_set:
            continue
        blockers = [(items[j][0], rates.get((min(index, j), max(index, j)), 0.0)) for j in conflicts[index] if j in keep_set]
        blockers.sort(key=lambda x: -x[1])
        drop_rows.append((copy_id, path, blockers))

    print("剔除清单（重复对象取保留集中重复度最高的一条）：")
    for copy_id, path, blockers in drop_rows:
        top = blockers[0] if blockers else ("-", 0.0)
        others = f"，另有 {len(blockers) - 1} 条" if len(blockers) > 1 else ""
        print(f"  {copy_id} ← 与「{top[0]}」重复 {top[1]:.1%}{others}")
    print("\n保留清单：")
    print("  " + "、".join(items[i][0] for i in keep_indices))

    if not args.apply:
        print("\n[dry-run] 未改动任何文件。加 --apply 执行。")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = args.project_root / "素材" / f"成片_重复剔除_{stamp}"
    backup.mkdir(parents=True, exist_ok=True)
    moved = 0
    for copy_id, path, _blockers in drop_rows:
        if path.exists():
            shutil.move(str(path), str(backup / path.name))
            moved += 1
    print(f"\n已移出 {moved} 条到 {backup}")

    report = [
        f"# 画面重复剔除记录 · {args.project_root.name}",
        "",
        f"- 执行时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 判定口径：素材口径（同一 material_id 只计一次时长，忽略出现顺序），红线 {MAX_RATE:.0%}",
        f"- 原有成片 {len(items)} 条 → 保留 **{len(keep_indices)}** 条，剔除 **{len(drop_rows)}** 条",
        f"- 被剔除文件已移动到 `{backup.name}/`，未做硬删除",
        "",
        "## 保留成片",
        "",
    ]
    for index in keep_indices:
        copy_id, core, _ = items[index]
        report.append(f"- {copy_id}（核心总时长 {sum(core.values()) / 1000:.1f}s）")
    report += ["", "## 剔除明细", "", "| 剔除成片 | 主要重复对象 | 重复度 | 其他冲突数 |", "|---|---|---:|---:|"]
    for copy_id, _path, blockers in drop_rows:
        top = blockers[0] if blockers else ("-", 0.0)
        report.append(f"| {copy_id} | {top[0]} | {top[1]:.1%} | {max(0, len(blockers) - 1)} |")
    report.append("")
    (args.project_root / "工作区" / "画面重复剔除记录.md").write_text("\n".join(report), encoding="utf-8")
    print(f"记录已写入 工作区/画面重复剔除记录.md")


if __name__ == "__main__":
    main()
