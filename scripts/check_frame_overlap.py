"""成片级画面重复率实测（帧哈希，不看配方，直接比对成片文件）。

用途：配方口径（core_durations_ms）只覆盖 hook/product/cta 三段时长；
当成片不是由工作流渲染、或需要验证真实画面时，直接对成片抽帧比对。

做法：
    1. ffmpeg 每秒抽 1 帧，缩放为 9x8 灰度，算 dHash（64 bit）
    2. 两条成片 A/B 逐帧匹配（汉明距离 ≤ 阈值视为同一画面）
    3. 覆盖率 cov_A = A 中能在 B 找到同源画面的帧数；cov_B 同理
    4. 重复度 = min(cov_A, cov_B) / min(len_A, len_B)
       —— 与工作流口径「共享时长 ÷ 较短片总时长」同构，红线同为 0.60

用法：
    python scripts/check_frame_overlap.py "<项目根目录>" [--fps 1] [--threshold 6]
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from itertools import combinations
from pathlib import Path

MAX_RATE = 0.60


def natural_key(path: Path) -> tuple:
    name = path.stem
    numbers = [int(x) for x in re.findall(r"\d+", name)]
    return (numbers or [0], name)


def ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("未找到 ffmpeg，无法抽帧")
    return exe


def frame_hashes(path: Path, fps: float) -> list[int]:
    """每秒抽帧 → dHash 64bit 列表（按时间顺序）。"""
    cmd = [
        ffmpeg_bin(), "-v", "error", "-i", str(path),
        "-vf", f"fps={fps},scale=9:8,format=gray",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    data = proc.stdout
    frame_size = 9 * 8
    if len(data) < frame_size:
        raise RuntimeError(f"{path.name}: 抽帧失败或帧数不足（{len(data)} 字节）")
    frames = []
    for offset in range(0, len(data) - frame_size + 1, frame_size):
        buf = data[offset:offset + frame_size]
        bits = 0
        for row in range(8):
            base = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if buf[base + col] > buf[base + col + 1] else 0)
        frames.append(bits)
    return frames


def coverage(left: list[int], right: list[int], thresholds: tuple[int, ...]) -> dict[int, tuple[int, int]]:
    """返回 {阈值: (left 被 right 覆盖的帧数, right 被 left 覆盖的帧数)}。"""
    result = {threshold: [0, 0] for threshold in thresholds}
    limit = max(thresholds)
    for value in left:
        best = None
        for other in right:
            distance = (value ^ other).bit_count()
            if distance <= limit and (best is None or distance < best):
                best = distance
        if best is not None:
            for threshold in thresholds:
                if best <= threshold:
                    result[threshold][0] += 1
    for value in right:
        best = None
        for other in left:
            distance = (value ^ other).bit_count()
            if distance <= limit and (best is None or distance < best):
                best = distance
        if best is not None:
            for threshold in thresholds:
                if best <= threshold:
                    result[threshold][1] += 1
    return {key: tuple(value) for key, value in result.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description="成片级画面重复率实测")
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--fps", type=float, default=1.0)
    parser.add_argument("--threshold", type=int, default=6)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument(
        "--extra-dir",
        action="append",
        default=[],
        help="额外纳入比对的成片目录（可重复传入），用于跨批次/备份目录查重",
    )
    args = parser.parse_args()

    out_dir = args.project_root / "素材" / "成片"
    groups: list[tuple[str, Path]] = [("成片", out_dir)]
    for index, extra in enumerate(args.extra_dir, 1):
        groups.append((Path(extra).name, Path(extra)))
    videos: list[tuple[str, Path]] = []
    for label, directory in groups:
        found = sorted([p for p in directory.glob("*.mp4") if "tmp" not in p.name], key=natural_key)
        videos.extend((label, p) for p in found)
    if not videos:
        raise RuntimeError(f"成片目录为空: {out_dir}")

    keys: list[str] = []
    hashes: dict[str, list[int]] = {}
    for index, (label, video) in enumerate(videos, 1):
        key = f"{label}/{video.name}"
        keys.append(key)
        hashes[key] = frame_hashes(video, args.fps)
        print(f"[{index}/{len(videos)}] {key} → {len(hashes[key])} 帧", flush=True)

    # 主判定用宽松阈值（视觉相似即算重复），同时给出严格阈值下的结果做敏感性对照
    main_threshold = args.threshold
    strict_threshold = max(1, main_threshold // 2)
    thresholds = (strict_threshold, main_threshold)

    results = []
    for (label_a, path_a), (label_b, path_b) in combinations(videos, 2):
        key_a, key_b = f"{label_a}/{path_a.name}", f"{label_b}/{path_b.name}"
        a, b = hashes[key_a], hashes[key_b]
        covers = coverage(a, b, thresholds)
        cov_a, cov_b = covers[main_threshold]
        cov_a_s, cov_b_s = covers[strict_threshold]
        shared = min(cov_a, cov_b)
        shared_s = min(cov_a_s, cov_b_s)
        rate = shared / min(len(a), len(b)) if min(len(a), len(b)) else 0.0
        rate_s = shared_s / min(len(a), len(b)) if min(len(a), len(b)) else 0.0
        results.append((rate, key_a, key_b, cov_a, len(a), cov_b, len(b), rate_s, label_a != label_b))
    results.sort(reverse=True)

    violations = [r for r in results if r[0] >= MAX_RATE]
    violations_strict = [r for r in results if r[7] >= MAX_RATE]
    cross_total = sum(1 for r in results if r[8])
    cross_bad = sum(1 for r in violations if r[8])
    buckets = {"<30%": 0, "30–45%": 0, "45–60%": 0, "≥60%（违规）": 0}
    for rate, *_ in results:
        if rate < 0.30:
            buckets["<30%"] += 1
        elif rate < 0.45:
            buckets["30–45%"] += 1
        elif rate < MAX_RATE:
            buckets["45–60%"] += 1
        else:
            buckets["≥60%（违规）"] += 1

    lines = [
        f"# 成片画面重复率实测 · {args.project_root.name}",
        "",
        "## 结论",
        "",
        f"- 实测成片：**{len(videos)}** 条（直接比对 mp4 画面，不依赖配方）",
        f"- 同画面判定：汉明距离 ≤ {main_threshold} bit（主口径，视觉相似即计入）；"
        f"严格对照 ≤ {strict_threshold} bit",
        f"- 比对对数：**{len(results)}** 对",
        f"- 违规对数（≥ 60%）：**{len(violations)}** 对（主口径）；严格对照下 **{len(violations_strict)}** 对",
        f"- 跨目录比对：{cross_total} 对，其中越线 **{cross_bad}** 对",
        f"- 最大重复度：**{results[0][0]:.1%}**（{results[0][1]} × {results[0][2]}）" if results else "",
        f"- 判定：{'**通过**，全部严格小于 60%。' if not violations else '**不通过**，存在越线组合，见下表。'}",
        "",
        "## 口径",
        "",
        "- 重复度 = 两片互为同源画面的帧数（取小） ÷ 较短片的帧数，",
        "  与工作流「共享核心段时长 ÷ 较短片总时长」同构，红线同为 60%。",
        "- 实测覆盖整条成片（含前贴、转场、静止帧），比配方口径更严格。",
        "",
        "## 分布",
        "",
        "| 区间 | 对数 |",
        "|---|---:|",
    ]
    for name in ("<30%", "30–45%", "45–60%", "≥60%（违规）"):
        lines.append(f"| {name} | {buckets[name]} |")

    lines += [
        "",
        "## 重复度最高的 15 对",
        "",
        f"| 成片 A | 成片 B | 重复度(≤{main_threshold}) | 严格(≤{strict_threshold}) | 跨目录 | A覆盖 | A帧数 | B覆盖 | B帧数 |",
        "|---|---|---:|---:|:--:|---:|---:|---:|---:|",
    ]
    for rate, a, b, ca, la, cb, lb, rate_s, cross in results[:15]:
        lines.append(f"| {a} | {b} | {rate:.1%} | {rate_s:.1%} | {'是' if cross else ''} | {ca} | {la} | {cb} | {lb} |")

    if violations:
        lines += ["", "## 违规明细", "",
                  f"| 成片 A | 成片 B | 重复度(≤{main_threshold}) | 严格(≤{strict_threshold}) | 跨目录 |",
                  "|---|---|---:|---:|:--:|"]
        for rate, a, b, ca, la, cb, lb, rate_s, cross in violations:
            lines.append(f"| {a} | {b} | {rate:.1%} | {rate_s:.1%} | {'是' if cross else ''} |")

    lines += ["", "## 各成片帧数", "", "| 成片 | 帧数(≈秒) |", "|---|---:|"]
    for key in keys:
        lines.append(f"| {key} | {len(hashes[key])} |")
    lines.append("")

    text = "\n".join(line for line in lines if line != "")
    out = args.out or (args.project_root / "工作区" / "成片画面重复率实测报告.md")
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n报告已写入: {out}")
    sys.exit(1 if violations else 0)


if __name__ == "__main__":
    main()
