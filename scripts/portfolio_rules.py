"""Single source of truth for core-video repetition calculations."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

CORE_ROLES = frozenset({"hook", "product", "cta"})
MAX_CORE_OVERLAP = 0.60


def srt_duration_ms(path: Path) -> int:
    matches = re.findall(r"-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})", path.read_text(encoding="utf-8-sig"))
    if not matches:
        raise ValueError(f"Cannot determine SRT duration: {path}")
    hour, minute, second, millisecond = matches[-1]
    return ((int(hour) * 60 + int(minute)) * 60 + int(second)) * 1000 + int(millisecond)


def core_durations(segments: list[dict[str, Any]], material_durations_ms: dict[str, int] | None = None) -> dict[str, int]:
    """Return ordered K/P/CTA durations only; Bridge, pre-roll and BGM never participate."""
    material_durations_ms = material_durations_ms or {}
    result: dict[str, int] = {}
    role_counts: dict[str, int] = {}
    for segment in segments:
        if segment.get("role") not in CORE_ROLES:
            continue
        material_id = str(segment.get("material_id", "")).strip()
        if not material_id:
            continue
        role = str(segment["role"])
        role_counts[role] = role_counts.get(role, 0) + 1
        core_id = f"{role}:{role_counts[role]:02d}:{material_id}"
        duration = material_durations_ms.get(material_id)
        srt = Path(str(segment.get("srt", "")))
        if duration is None and srt.is_file():
            duration = srt_duration_ms(srt)
        result[core_id] = max(1, int(duration or 1))
    return result


def duration_overlap(left: dict[str, int], right: dict[str, int]) -> float:
    """Shared K/P/CTA duration divided by the shorter recipe's K/P/CTA duration."""
    if not left or not right:
        return 0.0
    shared = sum(min(left[key], right[key]) for key in left.keys() & right.keys())
    return shared / min(sum(left.values()), sum(right.values()))


def assert_core_overlap_allowed(left: dict[str, int], right: dict[str, int], *, label: str) -> float:
    """Enforce the single K/P/CTA repetition rule used by all validators."""
    rate = duration_overlap(left, right)
    if rate >= MAX_CORE_OVERLAP:
        raise RuntimeError(f"{label}: K/P/CTA 时长重复度为 {rate:.1%}，必须严格小于 60%。")
    return rate
