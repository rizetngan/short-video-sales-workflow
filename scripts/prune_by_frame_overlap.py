"""跨目录成片剔除：直接按画面实测（帧哈希）建冲突图，保留最大互不重复子集。

与 prune_duplicate_outputs.py 的区别：后者用配方里的素材口径，会漏掉
「material_id 不同但画面相同」的情况（实测发现文案09/文案14 素材口径 58.5%、
画面实测 86.7%，逐帧匹配呈连续对角线，属真重复）。本脚本以画面实测为准。

流程：
    1. 抽帧 → dHash（结果缓存到 工作区/.cache/frame_hashes.json）
    2. 两两条比对，覆盖率 ≥60% 记冲突
    3. 最大独立集（优先保留主目录成片 → 时长降序，贪心 + 随机重启 + 局部替换）
    4. 其余移入 素材/成片_重复剔除_<时间戳>/

用法：
    python scripts/prune_by_frame_overlap.py "<项目根>" [--extra-dir "<备份目录>"] [--apply]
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


def natural_key(path: Path) -> tuple:
    numbers = [int(x) for x in __import__("re").findall(r"\d+", path.stem)]
    return (numbers or [0], path.stem)


def load_hashes(videos: list[tuple[int, str, Path]], cache: Path, fps: float, threshold: int) -> dict[str, list[int]]:
    """抽帧（带缓存）→ dHash 列表。key 用「分组序号/文件名」避免重名。"""
    data: dict[str, list[int]] = {}
    if cache.is_file():
        data = json.loads(cache.read_text(encoding="utf-8"))
    dirty = False
    for rank, label, path in videos:
        key = f"{label}/{path.name}"
        if key in data:
            continue
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        from check_frame_overlap import frame_hashes  # noqa: E402
        data[key] = frame_hashes(path, fps)
        dirty = True
        print(f"  抽帧 {key} → {len(data[key])} 帧", flush=True)
    if dirty:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data), encoding="utf-8")
    return data


def coverage_count(left: list[int], right: list[int], threshold: int) -> tuple[int, int]:
    cov_left = cov_right = 0
    for value in left:
        if any((value ^ other).bit_count() <= threshold for other in right):
            cov_left += 1
    for value in right:
        if any((value ^ other).bit_count() <= threshold for other in left):
            cov_right += 1
    return cov_left, cov_right


def local_replace(chosen: list[int], conflicts: list[set[int]], total: int) -> list[int]:
    for _ in range(6):
        chosen_set = set(chosen)
        outside = [i for i in range(total) if i not in chosen_set]
        if not outside:
            break
        target = max(chosen, key=lambda i: len(conflicts[i] & chosen_set))
        if len(conflicts[target] & chosen_set) < 2:
            break
        replacement = next((c for c in outside if not (conflicts[c] & (chosen_set - {target}))), None)
        if replacement is None:
            break
        chosen = [replacement if i == target else i for i in chosen]
    return chosen


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--extra-dir", action="append", default=[])
    parser.add_argument("--fps", type=float, default=1.0)
    parser.add_argument("--threshold", type=int, default=6)
    parser.add_argument("--max-rate", type=float, default=0.60, help="重复度红线，默认 0.60；可收紧为 0.50")
    parser.add_argument("--restarts", type=int, default=400)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    random.seed(20261015)
    global MAX_RATE
    MAX_RATE = args.max_rate

    groups: list[tuple[int, str, Path]] = []
    main_dir = args.project_root / "素材" / "成片"
    groups += [(0, "成片", p) for p in sorted(main_dir.glob("*.mp4"), key=natural_key) if "tmp" not in p.name]
    for extra in args.extra_dir:
        extra_path = Path(extra)
        groups += [(1, extra_path.name, p) for p in sorted(extra_path.glob("*.mp4"), key=natural_key) if "tmp" not in p.name]
    if not groups:
        raise RuntimeError("没有可处理的成片")

    cache = args.project_root / "工作区" / ".cache" / "frame_hashes.json"
    print(f"共 {len(groups)} 条成片，读取/生成帧哈希…")
    hashes = load_hashes(groups, cache, args.fps, args.threshold)
    keys = [f"{label}/{path.name}" for _rank, label, path in groups]

    frames = [hashes[k] for k in keys]
    conflicts: list[set[int]] = [set() for _ in groups]
    rates: dict[tuple[int, int], float] = {}
    for a, b in combinations(range(len(groups)), 2):
        cov_a, cov_b = coverage_count(frames[a], frames[b], args.threshold)
        rate = min(cov_a, cov_b) / min(len(frames[a]), len(frames[b]))
        rates[(a, b)] = rate
        if rate >= MAX_RATE:
            conflicts[a].add(b)
            conflicts[b].add(a)
    print(f"冲突对数：{sum(len(c) for c in conflicts) // 2}")

    # 贪心顺序：主目录优先 → 时长（帧数）降序
    order = sorted(range(len(groups)), key=lambda i: (groups[i][0], -len(frames[i])))
    best: list[int] = []
    for attempt in range(args.restarts + 1):
        sequence = list(order) if attempt == 0 else random.sample(order, len(order))
        chosen: list[int] = []
        blocked: set[int] = set()
        for index in sequence:
            if index in blocked:
                continue
            chosen.append(index)
            blocked.update(conflicts[index])
        chosen = local_replace(chosen, conflicts, len(groups))
        if len(chosen) > len(best):
            best = chosen
    best.sort(key=lambda i: (groups[i][0], natural_key(groups[i][2])))
    keep = set(best)

    print(f"\n保留 {len(best)} 条，剔除 {len(groups) - len(best)} 条")
    for index in range(len(groups)):
        if index in keep:
            continue
        blockers = [(keys[j], rates.get((min(index, j), max(index, j)), 0.0)) for j in conflicts[index] if j in keep]
        blockers.sort(key=lambda x: -x[1])
        top = blockers[0] if blockers else ("-", 0.0)
        print(f"  剔除 {keys[index]} ← 与「{top[0]}」重复 {top[1]:.1%}")

    print("\n保留清单：")
    for index in best:
        print(f"  {keys[index]}（{len(frames[index])} 帧）")

    if not args.apply:
        print("\n[dry-run] 未改动文件。加 --apply 执行。")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = args.project_root / "素材" / f"成片_重复剔除_{stamp}"
    backup.mkdir(parents=True, exist_ok=True)
    moved = 0
    report = ["# 画面重复剔除记录（跨目录·画面实测口径）", "",
              f"- 执行时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
              f"- 口径：成片抽帧 dHash（每秒 {args.fps} 帧，≤{args.threshold} bit 判同画面），红线 {MAX_RATE:.0%}",
              f"- 参与比对 {len(groups)} 条 → 保留 **{len(best)}** 条，剔除 **{len(groups) - len(best)}** 条",
              f"- 剔除文件已移动到 `{backup.name}/`，未做硬删除", "", "## 剔除明细", "",
              "| 剔除成片 | 主要重复对象 | 重复度 |", "|---|---|---:|"]
    for index in range(len(groups)):
        if index in keep:
            continue
        _rank, _label, path = groups[index]
        blockers = [(keys[j], rates.get((min(index, j), max(index, j)), 0.0)) for j in conflicts[index] if j in keep]
        blockers.sort(key=lambda x: -x[1])
        top = blockers[0] if blockers else ("-", 0.0)
        report.append(f"| {keys[index]} | {top[0]} | {top[1]:.1%} |")
        if path.exists():
            shutil.move(str(path), str(backup / f"{groups[index][1]}__{path.name}"))
            moved += 1
    report += ["", "## 保留成片", ""]
    for index in best:
        report.append(f"- {keys[index]}（{len(frames[index])} 帧）")
    report.append("")
    (args.project_root / "工作区" / "画面重复剔除记录_跨目录.md").write_text("\n".join(report), encoding="utf-8")
    print(f"\n已移出 {moved} 条到 {backup}")
    print("记录已写入 工作区/画面重复剔除记录_跨目录.md")


if __name__ == "__main__":
    main()
