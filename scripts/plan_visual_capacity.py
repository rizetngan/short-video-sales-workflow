"""按「画面口径」重算最大容量（素材集合相同即视为同一画面）。

工作流内置口径用 `role:序号:material_id` 作 key，素材相同、Hook 顺序不同的两条
成片会被判为不重复（实测画面重复度可达 100%）。本脚本改用纯 material_id 聚合，
忽略出现顺序与 role 序号，与投放平台按画面查重的口径一致。

流程：
    1. material_id → 时长（ffprobe 切片文件）
    2. 0 桥接候选（segments 中无 ai_bridge）
    3. 按素材集合指纹去重：同集合 = 同一画面，只留代表
    4. 在去重集上求最大互不重复子集（overlap < 0.60）：贪心 + 随机重启 + 局部替换

用法：
    python scripts/plan_visual_capacity.py "<项目根目录>" [--restarts 200]
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
from itertools import combinations
from pathlib import Path

MAX_RATE = 0.60
CORE_ROLES = {"hook", "product", "cta"}


def ffprobe_duration(path: Path) -> int:
    exe = shutil.which("ffprobe")
    if not exe:
        raise RuntimeError("未找到 ffprobe")
    proc = subprocess.run(
        [exe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return int(float(proc.stdout.strip()) * 1000)
    except ValueError:
        return 1


def build_duration_table(project_root: Path) -> dict[str, int]:
    """material_id → 时长(ms)。素材索引给 material_id/asset_base，切片映射给 asset_base→文件。"""
    workspace = project_root / "工作区"
    index = json.loads((workspace / "本批素材索引.json").read_text(encoding="utf-8"))
    asset_video: dict[str, Path] = {}
    mapping_path = workspace / "视频切片素材映射.json"
    if mapping_path.is_file():
        mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
        for entry in mapping:
            for role, asset in (entry.get("assets") or {}).items():
                if isinstance(asset, dict) and asset.get("asset_base") and asset.get("video"):
                    asset_video[str(asset["asset_base"])] = Path(str(asset["video"]))
    durations: dict[str, int] = {}
    for material in index.get("materials", []):
        material_id = str(material.get("material_id", ""))
        video = asset_video.get(str(material.get("asset_base", "")))
        if not material_id or not video or not video.is_file():
            continue
        durations[material_id] = ffprobe_duration(video)
    return durations


def candidate_core(candidate: dict, durations: dict[str, int]) -> dict[str, int] | None:
    """返回 {material_id: 时长}；含 ai_bridge 的候选在 0 桥接下不可用，返回 None。"""
    core: dict[str, int] = {}
    for segment in candidate.get("segments", []):
        if segment.get("source_type") == "ai_bridge" or segment.get("role") == "bridge":
            return None
        if segment.get("role") not in CORE_ROLES:
            continue
        material_id = str(segment.get("material_id", "")).strip()
        if not material_id:
            continue
        core[material_id] = max(core.get(material_id, 0), int(durations.get(material_id, 1)))
    return core or None


def overlap(left: dict[str, int], right: dict[str, int]) -> float:
    shared = sum(min(left[k], right[k]) for k in left.keys() & right.keys())
    if not shared:
        return 0.0
    return shared / min(sum(left.values()), sum(right.values()))


def build_conflicts(cores: list[dict[str, int]]) -> list[set[int]]:
    """只比对共享素材的候选对，避免 O(n^2) 全量计算。"""
    by_material: dict[str, list[int]] = {}
    for index, core in enumerate(cores):
        for material in core:
            by_material.setdefault(material, []).append(index)
    conflicts: list[set[int]] = [set() for _ in cores]
    seen: set[tuple[int, int]] = set()
    for indices in by_material.values():
        for a, b in combinations(sorted(indices), 2):
            if (a, b) in seen:
                continue
            seen.add((a, b))
            if overlap(cores[a], cores[b]) >= MAX_RATE:
                conflicts[a].add(b)
                conflicts[b].add(a)
    return conflicts


def max_independent_set(cores: list[dict[str, int]], conflicts: list[set[int]], restarts: int) -> list[int]:
    order = sorted(range(len(cores)), key=lambda i: -sum(cores[i].values()))
    best: list[int] = []
    conflict_count = [len(c) for c in conflicts]
    for attempt in range(restarts + 1):
        if attempt == 0:
            sequence = list(order)
        else:
            sequence = list(order)
            random.shuffle(sequence)
        chosen: list[int] = []
        blocked: set[int] = set()
        for index in sequence:
            if index in blocked:
                continue
            chosen.append(index)
            blocked.update(conflicts[index])
        # 局部替换：尝试用未选中的替换掉冲突最多的已选节点
        improved = True
        rounds = 0
        while improved and rounds < 4:
            improved = False
            rounds += 1
            chosen_set = set(chosen)
            for position, current in enumerate(chosen):
                neighbours = conflicts[current] & chosen_set
                if len(neighbours) < 2:
                    continue
                for candidate in range(len(cores)):
                    if candidate in chosen_set:
                        continue
                    if conflicts[candidate] & (chosen_set - {current}):
                        continue
                    chosen[position] = candidate
                    chosen_set = set(chosen)
                    improved = True
                    break
                if improved:
                    break
        if len(chosen) > len(best):
            best = chosen
            if len(best) >= len(cores) - conflict_count.count(0):
                break
    return best


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--restarts", type=int, default=120)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    random.seed(20261015)

    durations = build_duration_table(args.project_root)
    plan = json.loads((args.project_root / "工作区" / "重组候选计划.json").read_text(encoding="utf-8"))
    candidates = [c for c in plan.get("candidates", []) if c.get("status") == "eligible"]
    print(f"素材时长表：{len(durations)} 个；eligible 候选：{len(candidates)}")

    usable: list[tuple[str, dict[str, int]]] = []
    for candidate in candidates:
        core = candidate_core(candidate, durations)
        if core:
            usable.append((str(candidate["candidate_id"]), core))
    print(f"0 桥接可用候选：{len(usable)}")

    # 素材集合指纹去重（同集合 = 同一画面）
    unique: dict[frozenset[str], tuple[str, dict[str, int]]] = {}
    for candidate_id, core in usable:
        fingerprint = frozenset(core)
        current = unique.get(fingerprint)
        if current is None or sum(core.values()) > sum(current[1].values()):
            unique[fingerprint] = (candidate_id, core)
    items = list(unique.values())
    print(f"按画面指纹去重后：{len(items)} 个互不相同的画面配方")

    cores = [core for _, core in items]
    conflicts = build_conflicts(cores)
    chosen = max_independent_set(cores, conflicts, args.restarts)
    print(f"\n画面口径最大容量（overlap < 60%）：{len(chosen)} 条")
    selected = sorted(items[i][0] for i in chosen)
    print("选中候选：", "、".join(selected[:40]), "..." if len(selected) > 40 else "")

    if args.out:
        args.out.write_text(json.dumps(
            {"max_rate": MAX_RATE, "capacity": len(chosen), "candidate_ids": selected},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写入 {args.out}")


if __name__ == "__main__":
    main()
