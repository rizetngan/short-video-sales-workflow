"""画面口径（忽略片段顺序）的重复率评估。

工作流内置口径用 `role:序号:material_id` 作 key，导致「素材相同、Hook 顺序不同」
的两条成片被判为不重复（例如 文案18/文案23 配方口径 59.8%，实测画面 97.6%）。

本脚本改用纯 material_id 聚合（同一素材只算一次时长，忽略出现顺序），
更贴近投放平台按画面查重的真实口径。

用法：
    python scripts/check_material_overlap.py "<项目根目录>" [--keep-order]
"""
from __future__ import annotations

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path

MAX_RATE = 0.60


def load_copies(project_root: Path) -> list[dict]:
    data = json.loads((project_root / "工作区" / "最终混剪执行配方.json").read_text(encoding="utf-8"))
    return list(data.get("copies", []))


def material_durations(copy: dict) -> dict[str, int]:
    """按 material_id 聚合时长，忽略 role 序号与出现顺序。"""
    result: dict[str, int] = {}
    for key, value in (copy.get("core_durations_ms") or {}).items():
        material = str(key).split(":")[-1]
        result[material] = max(result.get(material, 0), int(value))
    return result


def overlap(left: dict[str, int], right: dict[str, int]) -> float:
    if not left or not right:
        return 0.0
    shared = sum(min(left[k], right[k]) for k in left.keys() & right.keys())
    return shared / min(sum(left.values()), sum(right.values()))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--keep", type=Path, default=None, help="输出可保留的 copy_id 清单")
    args = parser.parse_args()

    copies = load_copies(args.project_root)
    items = [(str(c["copy_id"]), material_durations(c)) for c in copies]
    pairs = [(a, b, overlap(x, y)) for (a, x), (b, y) in combinations(items, 2)]
    bad = [p for p in pairs if p[2] >= MAX_RATE]
    pairs.sort(key=lambda p: -p[2])

    print(f"条数 {len(items)}，比对 {len(pairs)} 对")
    print(f"画面口径下越线对数：{len(bad)}")
    print("最高 15 对：")
    for a, b, r in pairs[:15]:
        print(f"  {a} × {b} = {r:.1%}")

    # 贪心保留：按时长降序，保留与已选全部 <60% 的条目
    ordered = sorted(items, key=lambda it: -sum(it[1].values()))
    keep: list[str] = []
    dropped: list[tuple[str, str, float]] = []
    kept: list[tuple[str, dict[str, int]]] = []
    for cid, core in ordered:
        conflict = None
        for other_id, other_core in kept:
            rate = overlap(core, other_core)
            if rate >= MAX_RATE:
                conflict = (other_id, rate)
                break
        if conflict:
            dropped.append((cid, conflict[0], conflict[1]))
        else:
            kept.append((cid, core))
            keep.append(cid)
    print(f"\n贪心可保留：{len(keep)} 条（剔除 {len(dropped)} 条）")
    keep.sort()
    print("保留清单：", "、".join(keep))
    if args.keep:
        args.keep.write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写入 {args.keep}")
    sys.exit(0)


if __name__ == "__main__":
    main()
