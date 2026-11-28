#!/usr/bin/env python
"""Durable, fail-closed registry for cumulative single-product video materials."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPT_ROOT = Path(__file__).resolve().parent
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))
from portfolio_rules import assert_core_overlap_allowed, core_durations, duration_overlap, srt_duration_ms


VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv"}
ROLE_PREFIX = {"hook": "K", "product": "P", "cta": "CTA", "bridge": "B"}
ROLE_DIR = {"hook": "开头钩子", "product": "产品信息", "cta": "下单引导", "bridge": "桥接视频"}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize(text: str) -> str:
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", text)).lower()


def subtitle_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8-sig")
    return re.sub(r"(?m)^\d+\s*$|^\d{2}:\d{2}:\d{2},\d{3}\s+-->\s+\d{2}:\d{2}:\d{2},\d{3}\s*$", "", raw).strip()


def library_dir(project_root: Path) -> Path:
    return project_root / "工作区" / "累计素材库"


def registry_path(project_root: Path) -> Path:
    return library_dir(project_root) / "累计素材注册表.json"


def snapshot_path(project_root: Path) -> Path:
    return library_dir(project_root) / "重构输入快照.json"


def history_report_path(project_root: Path) -> Path:
    return library_dir(project_root) / "历史去重报告.json"


def inventory_audit_path(project_root: Path) -> Path:
    return library_dir(project_root) / "素材库存审计.json"


def reuse_manifest_path(project_root: Path) -> Path:
    return project_root / "工作区" / "复用旧项目.json"


def current_material_durations(project_root: Path) -> dict[str, int]:
    """Load exact current K/P/CTA durations for report-time comparisons."""
    index_path = project_root / "工作区" / "素材索引.json"
    if not index_path.is_file():
        return {}
    try:
        payload = json.loads(index_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    durations: dict[str, int] = {}
    for item in payload.get("materials", []):
        material_id = str(item.get("material_id", "")).strip()
        srt = Path(str(item.get("srt", "")))
        if material_id and srt.is_file():
            try:
                durations[material_id] = max(1, srt_duration_ms(srt))
            except (OSError, ValueError):
                continue
    return durations


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def empty_registry() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "product_id": "",
        "created_at": now(),
        "updated_at": now(),
        "batches": {},
        "materials": {},
        "selections": {},
        "finished": {},
    }


def load_registry(project_root: Path) -> dict[str, Any]:
    path = registry_path(project_root)
    if not path.exists():
        return empty_registry()
    registry = json.loads(path.read_text(encoding="utf-8-sig"))
    if registry.get("schema_version") != "1.0":
        raise RuntimeError("累计素材注册表版本不受支持，禁止猜测迁移。")
    for key in ("batches", "materials", "selections", "finished"):
        if not isinstance(registry.get(key), dict):
            raise RuntimeError(f"累计素材注册表缺少 {key}。")
    return registry


def save_registry(project_root: Path, registry: dict[str, Any]) -> None:
    registry["updated_at"] = now()
    _atomic_write(registry_path(project_root), registry)


def set_product(project_root: Path, product_id: str) -> None:
    registry = load_registry(project_root)
    if registry["product_id"] and registry["product_id"] != product_id:
        raise RuntimeError("累计素材库产品与候选计划 product_id 不一致。")
    registry["product_id"] = product_id
    for entry in registry["materials"].values():
        if not entry.get("product_id"):
            entry["product_id"] = product_id
    save_registry(project_root, registry)


def migrate_legacy_index(project_root: Path, index_path: Path, material_root: Path) -> dict[str, Any]:
    """Import only index-backed legacy assets; never rename or move media."""
    if registry_path(project_root).exists():
        return reconcile(project_root)
    if not index_path.is_file():
        return empty_registry()
    index = json.loads(index_path.read_text(encoding="utf-8-sig"))
    registry = empty_registry()
    registry["batches"]["LEGACY-IMPORT"] = {"batch_id": "LEGACY-IMPORT", "created_at": now(), "status": "published", "material_ids": []}
    for item in index.get("materials", []):
        role = str(item.get("role", ""))
        if role not in {"hook", "product", "cta"}:
            continue
        video, srt = Path(str(item.get("video", ""))), Path(str(item.get("srt", "")))
        copy_id = str(item.get("source_copy_id", ""))
        text_path = material_root / ROLE_DIR[role] / f"{copy_id}.txt"
        if not video.is_file() or not srt.is_file() or not text_path.is_file():
            continue
        text = text_path.read_text(encoding="utf-8-sig").strip()
        material_id = _material_id(role, video, text)
        registry["materials"][material_id] = {
            "material_id": material_id, "role": role, "product_id": str(index.get("product_id", "")),
            "batch_id": "LEGACY-IMPORT", "source_copy_id": copy_id, "text": text, "text_path": str(text_path),
            "video": str(video), "srt": str(srt), "asset_base": str(item.get("asset_base", "")),
            "pre_roll_asset_base": str(item.get("pre_roll_asset_base", "")), "video_sha256": sha256_file(video),
            "srt_sha256": sha256_file(srt), "active": True, "inactive_reason": "", "published_at": now(),
        }
        registry["batches"]["LEGACY-IMPORT"]["material_ids"].append(material_id)
    legacy_product = str(index.get("product_id", ""))
    registry["product_id"] = "" if legacy_product == "batch-product" else legacy_product
    for entry in registry["materials"].values():
        entry["product_id"] = registry["product_id"]
    save_registry(project_root, registry)
    return register_bridges(project_root, material_root / ROLE_DIR["bridge"])


def input_snapshot(video_dir: Path) -> dict[str, Any]:
    videos = sorted(item for item in video_dir.iterdir() if item.is_file() and item.suffix.lower() in VIDEO_SUFFIXES)
    entries = [{"name": item.name, "sha256": sha256_file(item), "bytes": item.stat().st_size} for item in videos]
    canonical = json.dumps(entries, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {"videos": entries, "sha256": hashlib.sha256(canonical).hexdigest()}


def begin_batch(project_root: Path, snapshot: dict[str, Any]) -> str:
    registry = load_registry(project_root)
    snapshot_hash = str(snapshot.get("sha256", ""))
    for batch_id, batch in registry["batches"].items():
        if batch.get("input_snapshot_sha256") == snapshot_hash:
            return batch_id
    batch_id = f"BATCH-{datetime.now().strftime('%Y%m%d%H%M%S')}-{snapshot_hash[:8]}"
    registry["batches"][batch_id] = {
        "batch_id": batch_id,
        "created_at": now(),
        "input_snapshot_sha256": snapshot_hash,
        "videos": snapshot.get("videos", []),
        "status": "processing",
    }
    save_registry(project_root, registry)
    return batch_id


def _material_id(role: str, video: Path, text: str) -> str:
    prefix = ROLE_PREFIX[role]
    return f"{prefix}-{sha256_file(video)[:16]}-{hashlib.sha256(normalize(text).encode('utf-8')).hexdigest()[:12]}"


def _copy_reuse_file(source: Path, target_dir: Path, prefix: str) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{prefix}__{source.name}"
    if target.exists() and sha256_file(target) == sha256_file(source):
        return target
    shutil.copy2(source, target)
    return target


def _load_source_map(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(payload, dict):
        payload = payload.get("copies", [])
    if not isinstance(payload, list):
        raise RuntimeError(f"旧项目重构记录格式无法识别：{path}")
    return [item for item in payload if isinstance(item, dict)]


def _resolve_reuse_path(source_root: Path, value: Any) -> Path:
    path = Path(str(value))
    return path if path.is_absolute() else source_root / path


def import_reuse_projects(project_root: Path) -> dict[str, Any]:
    """Import explicitly requested old-project assets for the current batch.

    This is intentionally an on-demand read of only the six reusable material
    categories plus formal recomposition records.  It does not migrate old
    workflow state, logs, locks, or derived capacity artifacts.
    """
    manifest_path = reuse_manifest_path(project_root)
    if not manifest_path.is_file():
        return {"projects": [], "history": [], "imported_material_ids": []}
    payload = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    state_path = project_root / "日志" / "workflow_state.json"
    expected_snapshot = str(payload.get("input_snapshot_sha256", "")).strip()
    if expected_snapshot and state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
            batch_id = str(state.get("artifacts", {}).get("batch_id", ""))
            registry_for_batch = load_registry(project_root)
            actual_snapshot = str(registry_for_batch.get("batches", {}).get(batch_id, {}).get("input_snapshot_sha256", ""))
            if actual_snapshot and actual_snapshot != expected_snapshot:
                return {"projects": [], "history": [], "imported_material_ids": [], "skipped": "input_snapshot_changed"}
        except (OSError, json.JSONDecodeError):
            return {"projects": [], "history": [], "imported_material_ids": [], "skipped": "state_unavailable"}
    roots = [Path(str(item)).resolve() for item in payload.get("projects", [])]
    registry = reconcile(project_root)
    imported_ids: list[str] = []
    history: list[dict[str, Any]] = []
    imported_projects: list[str] = []
    unresolved_records: list[dict[str, Any]] = []
    for source_root in roots:
        if source_root == project_root.resolve():
            continue
        material_index_path = source_root / "工作区" / "素材索引.json"
        source_map_path = source_root / "工作区" / "重组文案来源映射.json"
        fallback_map_path = source_root / "工作区" / "最终混剪执行配方.json"
        if not material_index_path.is_file():
            unresolved_records.append({
                "project": str(source_root),
                "copy_id": "",
                "missing": [{"role": "", "material_id": "", "reason": "missing_material_index"}],
            })
            continue
        source_index = json.loads(material_index_path.read_text(encoding="utf-8-sig"))
        old_to_new: dict[str, str] = {}
        old_materials: list[dict[str, Any]] = []
        prefix = f"复用_{source_root.name}"
        for item in source_index.get("materials", []):
            role = str(item.get("role", ""))
            if role not in {"hook", "product", "cta"}:
                continue
            source_video = _resolve_reuse_path(source_root, item.get("video", ""))
            source_srt = _resolve_reuse_path(source_root, item.get("srt", ""))
            if not source_video.is_file() or not source_srt.is_file():
                continue
            text = str(item.get("text", "")).strip()
            if not text:
                try:
                    text = subtitle_text(source_srt)
                except OSError:
                    continue
            video = _copy_reuse_file(source_video, project_root / "素材" / ROLE_DIR[role], prefix)
            srt = _copy_reuse_file(source_srt, project_root / "素材" / ROLE_DIR[role], prefix)
            source_text_path = _resolve_reuse_path(source_root, item.get("text_path", ""))
            if not source_text_path.is_file():
                source_text_path = source_srt.with_suffix(".txt")
            text_path = _copy_reuse_file(source_text_path, project_root / "素材" / ROLE_DIR[role], prefix) if source_text_path.is_file() else None
            old_id = str(item.get("material_id", "")).strip()
            new_id = _material_id(role, video, text)
            old_to_new[old_id] = new_id
            old_materials.append({
                "old_id": old_id,
                "role": role,
                "text": normalize(text),
                "video_sha256": sha256_file(source_video),
                "srt_sha256": sha256_file(source_srt),
                "new_id": new_id,
            })
            pre_roll_base = str(item.get("pre_roll_asset_base", "")).strip()
            copied_pre_roll = ""
            if pre_roll_base:
                source_pre_roll = source_root / "素材" / "前贴" / f"{pre_roll_base}.mp4"
                if source_pre_roll.is_file():
                    copied_pre_roll = _copy_reuse_file(source_pre_roll, project_root / "素材" / "前贴", prefix).stem
            registry["materials"].setdefault(new_id, {
                "material_id": new_id, "role": role, "product_id": registry.get("product_id", ""),
                "batch_id": f"REUSE-{hashlib.sha256(str(source_root).encode('utf-8')).hexdigest()[:12]}",
                "source_copy_id": f"reuse:{source_root.name}:{item.get('source_copy_id', '')}", "text": text,
                "text_path": str(text_path) if text_path else "", "video": str(video), "srt": str(srt),
                "asset_base": video.stem, "pre_roll_asset_base": copied_pre_roll,
                "video_sha256": sha256_file(video), "srt_sha256": sha256_file(srt), "active": True,
                "inactive_reason": "", "published_at": now(),
            })
            imported_ids.append(new_id)
        preroll_source = source_root / "素材" / "前贴"
        if preroll_source.is_dir():
            for item in preroll_source.iterdir():
                if item.is_file() and item.suffix.lower() in VIDEO_SUFFIXES:
                    _copy_reuse_file(item, project_root / "素材" / "前贴", prefix)
        bridge_source = source_root / "素材" / "桥接视频"
        if bridge_source.is_dir():
            for item in bridge_source.iterdir():
                if item.is_file() and item.suffix.lower() in VIDEO_SUFFIXES | {".srt"}:
                    _copy_reuse_file(item, project_root / "素材" / "桥接视频", prefix)
        bgm_source = source_root / "素材" / "BGM"
        if bgm_source.is_dir():
            for item in bgm_source.iterdir():
                if item.is_file():
                    _copy_reuse_file(item, project_root / "素材" / "BGM", prefix)
        if source_map_path.is_file():
            records = _load_source_map(source_map_path)
        elif fallback_map_path.is_file():
            records = _load_source_map(fallback_map_path)
        else:
            records = []
        for record in records:
            core_segments = [
                segment for segment in record.get("segments", [])
                if str(segment.get("role", "")) in {"hook", "product", "cta"}
            ]
            roles = [str(segment.get("role", "")) for segment in core_segments]
            hook_count = len(roles) - 2
            expected_order = ["hook"] * hook_count + ["product", "cta"]
            unresolved: list[dict[str, str]] = []
            mapped_segments: list[tuple[dict[str, Any], str]] = []
            for segment in core_segments:
                role = str(segment.get("role", ""))
                old_id = str(segment.get("material_id", "")).strip()
                new_id = old_to_new.get(old_id, "")
                if not new_id:
                    candidates = [item for item in old_materials if item["role"] == role]
                    segment_video_hash = str(segment.get("video_sha256", "")).strip()
                    segment_srt_hash = str(segment.get("srt_sha256", "")).strip()
                    if segment_video_hash and segment_srt_hash:
                        candidates = [
                            item for item in candidates
                            if item["video_sha256"] == segment_video_hash and item["srt_sha256"] == segment_srt_hash
                        ]
                    else:
                        segment_text = normalize(str(segment.get("text", "")))
                        candidates = [item for item in candidates if segment_text and item["text"] == segment_text]
                    if len(candidates) == 1:
                        new_id = str(candidates[0]["new_id"])
                if new_id:
                    mapped_segments.append((segment, new_id))
                else:
                    unresolved.append({"role": role, "material_id": old_id, "reason": "not_found_or_ambiguous"})
            if hook_count < 1 or hook_count > 3 or roles != expected_order:
                unresolved.append({"role": "", "material_id": "", "reason": "invalid_core_shape"})
            if unresolved or len(mapped_segments) != len(core_segments):
                unresolved_records.append({
                    "project": str(source_root),
                    "copy_id": str(record.get("copy_id", "")),
                    "missing": unresolved,
                })
                continue
            core_ids: list[str] = []
            mapped_core_segments: list[dict[str, Any]] = []
            material_durations: dict[str, int] = {}
            role_counts: dict[str, int] = {}
            for segment, new_id in mapped_segments:
                role = str(segment.get("role", ""))
                role_counts[role] = role_counts.get(role, 0) + 1
                old_id = str(segment.get("material_id", "")).strip()
                core_ids.append(new_id)
                mapped_core_segments.append({"role": role, "material_id": new_id})
                old_core_key = f"{role}:{role_counts[role]:02d}:{old_id}"
                old_durations = record.get("core_durations_ms", {})
                old_duration = old_durations.get(old_core_key, old_durations.get(old_id))
                if old_duration is None:
                    srt = Path(str(registry["materials"].get(new_id, {}).get("srt", "")))
                    if srt.is_file():
                        old_duration = srt_duration_ms(srt)
                if old_duration is not None:
                    material_durations[new_id] = max(1, int(old_duration))
            durations = core_durations(mapped_core_segments, material_durations)
            history.append({"history_id": f"REUSE-{source_root.name}-{record.get('copy_id', '')}", "kind": "reuse", "copy_id": str(record.get("copy_id", "")), "core_material_ids": core_ids, "core_durations_ms": durations})
        imported_projects.append(str(source_root))
    if imported_ids:
        save_registry(project_root, registry)
    payload["projects"] = [str(item) for item in roots]
    payload["history"] = history
    payload["imported_material_ids"] = sorted(set(imported_ids))
    payload["unresolved_records"] = unresolved_records
    _atomic_write(manifest_path, payload)
    if unresolved_records:
        details = "；".join(
            f"{item['copy_id']}:" + ",".join(str(missing.get("material_id") or missing.get("role")) for missing in item["missing"])
            for item in unresolved_records
        )
        raise RuntimeError(f"旧项目重构记录无法完整映射，已停止当前复用：{details}")
    return {"projects": imported_projects, "history": history, "imported_material_ids": imported_ids}


def reuse_history(project_root: Path) -> list[dict[str, Any]]:
    path = reuse_manifest_path(project_root)
    if not path.is_file():
        return []
    try:
        return list(json.loads(path.read_text(encoding="utf-8-sig")).get("history", []))
    except (OSError, json.JSONDecodeError):
        return []


def _entry_is_active(entry: dict[str, Any]) -> tuple[bool, str]:
    if entry.get("inactive_reason") == "duplicate_physical_video":
        return False, "duplicate_physical_video"
    video = Path(str(entry.get("video", "")))
    if not video.is_file():
        return False, "video_deleted"
    for key in ("srt", "text_path"):
        value = str(entry.get(key, ""))
        if value and not Path(value).is_file():
            return False, f"missing_{key}"
    return True, "active"


def reconcile_physical_materials(project_root: Path) -> dict[str, Any]:
    """Import complete on-disk K/P/CTA assets missing from the registry.

    Physical media is the durable inventory.  A prior batch index is useful
    metadata, but must never be the sole source that decides whether an
    otherwise complete legacy clip participates in future recomposition.
    """
    registry = load_registry(project_root)
    # Re-evaluate previous duplicate markings against the current physical
    # identity rule before normal reconciliation.  A video byte hash alone is
    # insufficient because distinct clips can share identical picture bytes
    # while carrying different subtitle segments.
    for entry in registry["materials"].values():
        if entry.get("inactive_reason") == "duplicate_physical_video":
            entry["active"] = True
            entry["inactive_reason"] = ""
    save_registry(project_root, registry)
    registry = reconcile(project_root)
    material_root = project_root / "素材"
    batch_id = "LEGACY-PHYSICAL-IMPORT"
    existing_ids = set(registry["materials"])
    active_by_video: dict[tuple[str, str, str], list[tuple[str, dict[str, Any]]]] = {}
    for material_id, entry in registry["materials"].items():
        if entry.get("active") and entry.get("role") in {"hook", "product", "cta"}:
            key = (str(entry.get("role", "")), str(entry.get("video_sha256", "")), str(entry.get("srt_sha256", "")))
            if key[1] and key[2]:
                active_by_video.setdefault(key, []).append((material_id, entry))
    # A legacy scan may have been run by an older version that keyed identity
    # by cleaned TXT versus literal SRT text.  Preserve those records for audit
    # but make only one entry per physical video eligible for recomposition.
    for entries in active_by_video.values():
        canonical = next((item for item in entries if item[1].get("batch_id") != batch_id), entries[0])
        for material_id, entry in entries:
            if material_id == canonical[0]:
                continue
            entry["active"] = False
            entry["inactive_reason"] = "duplicate_physical_video"
            entry["reconciled_at"] = now()
    if any(len(entries) > 1 for entries in active_by_video.values()):
        save_registry(project_root, registry)
        registry = reconcile(project_root)
        active_by_video = {}
        for material_id, entry in registry["materials"].items():
            if entry.get("active") and entry.get("role") in {"hook", "product", "cta"}:
                key = (str(entry.get("role", "")), str(entry.get("video_sha256", "")), str(entry.get("srt_sha256", "")))
                if key[1] and key[2]:
                    active_by_video.setdefault(key, []).append((material_id, entry))
    imported: list[str] = []
    issues: list[dict[str, str]] = []
    physical_counts: dict[str, int] = {}
    unique_physical_counts: dict[str, int] = {}
    indexed_counts: dict[str, int] = {}

    for role, folder in ROLE_DIR.items():
        if role == "bridge":
            continue
        directory = material_root / folder
        videos = sorted(item for item in directory.glob("*") if item.is_file() and item.suffix.lower() in VIDEO_SUFFIXES) if directory.is_dir() else []
        physical_counts[role] = len(videos)
        unique_physical_counts[role] = len({(sha256_file(video), sha256_file(video.with_suffix(".srt"))) for video in videos if video.with_suffix(".srt").is_file()})
        indexed_counts[role] = sum(1 for entry in registry["materials"].values() if entry.get("active") and entry.get("role") == role)
        for video in videos:
            srt = video.with_suffix(".srt")
            if not srt.is_file():
                issues.append({"role": role, "asset": video.name, "issue": "missing_srt"})
                continue
            try:
                text = subtitle_text(srt)
            except OSError:
                issues.append({"role": role, "asset": video.name, "issue": "unreadable_srt"})
                continue
            if not normalize(text):
                issues.append({"role": role, "asset": video.name, "issue": "empty_srt_text"})
                continue
            video_hash = sha256_file(video)
            srt_hash = sha256_file(srt)
            material_id = _material_id(role, video, text)
            if material_id in existing_ids or (role, video_hash, srt_hash) in active_by_video:
                continue
            registry["materials"][material_id] = {
                "material_id": material_id, "role": role, "product_id": registry.get("product_id", ""),
                "batch_id": batch_id, "source_copy_id": f"legacy:{video.stem}", "text": text, "text_path": "",
                "video": str(video), "srt": str(srt), "asset_base": video.stem, "pre_roll_asset_base": "",
                "video_sha256": video_hash, "srt_sha256": srt_hash, "active": True,
                "inactive_reason": "", "published_at": now(),
            }
            existing_ids.add(material_id)
            imported.append(material_id)
    if imported:
        batch = registry["batches"].setdefault(batch_id, {"batch_id": batch_id, "created_at": now(), "status": "published", "material_ids": []})
        batch["material_ids"] = sorted(set(batch.get("material_ids", [])) | set(imported))
        save_registry(project_root, registry)
        registry = reconcile(project_root)
    report = {
        "schema_version": "1.0", "generated_at": now(), "physical_video_counts": physical_counts,
        "unique_physical_material_counts": unique_physical_counts,
        "indexed_active_counts_before_import": indexed_counts, "imported_material_ids": imported,
        "imported_count": len(imported), "issues": issues,
    }
    _atomic_write(inventory_audit_path(project_root), report)
    return report


def reconcile(project_root: Path) -> dict[str, Any]:
    registry = load_registry(project_root)
    changed = False
    invalid: list[str] = []
    for material_id, entry in registry["materials"].items():
        active, reason = _entry_is_active(entry)
        if entry.get("active") != active or entry.get("inactive_reason") != ("" if active else reason):
            entry["active"] = active
            entry["inactive_reason"] = "" if active else reason
            entry["reconciled_at"] = now()
            changed = True
        if reason.startswith("missing_"):
            invalid.append(material_id)
    for finished_id, entry in registry["finished"].items():
        output = Path(str(entry.get("output_video", "")))
        active = output.is_file()
        if entry.get("active") != active:
            entry["active"] = active
            entry["inactive_reason"] = "" if active else "output_deleted"
            entry["reconciled_at"] = now()
            changed = True
    if changed:
        save_registry(project_root, registry)
    if invalid:
        raise RuntimeError("有效素材 MP4 存在但必要 TXT/SRT 缺失：" + "；".join(invalid[:10]))
    return registry


def publish_batch_materials(project_root: Path, batch_id: str, batch_index: dict[str, Any], material_root: Path, product_id: str = "") -> dict[str, Any]:
    registry = reconcile(project_root)
    if registry["product_id"] and product_id and registry["product_id"] != product_id:
        raise RuntimeError("累计素材库只能服务一个产品，当前 product_id 与历史登记不一致。")
    if product_id and not registry["product_id"]:
        registry["product_id"] = product_id
    published: list[str] = []
    for item in batch_index.get("materials", []):
        role = str(item.get("role", ""))
        if role not in ROLE_PREFIX or role == "bridge":
            raise RuntimeError("批次素材索引包含非法角色。")
        video = Path(str(item.get("video", "")))
        srt = Path(str(item.get("srt", "")))
        copy_id = str(item.get("source_copy_id", ""))
        text_path = material_root / ROLE_DIR[role] / f"{copy_id}.txt"
        if not video.is_file() or not srt.is_file() or not text_path.is_file():
            raise RuntimeError(f"{copy_id}/{role}: 发布累计素材前缺少视频、SRT 或 TXT。")
        text = text_path.read_text(encoding="utf-8-sig").strip()
        material_id = _material_id(role, video, text)
        registry["materials"][material_id] = {
            "material_id": material_id,
            "role": role,
            "product_id": registry["product_id"] or product_id,
            "batch_id": batch_id,
            "source_copy_id": copy_id,
            "text": text,
            "text_path": str(text_path),
            "video": str(video),
            "srt": str(srt),
            "asset_base": str(item.get("asset_base", "")),
            "pre_roll_asset_base": str(item.get("pre_roll_asset_base", "")),
            "video_sha256": sha256_file(video),
            "srt_sha256": sha256_file(srt),
            "active": True,
            "inactive_reason": "",
            "published_at": now(),
        }
        published.append(material_id)
    if batch_id in registry["batches"]:
        registry["batches"][batch_id]["status"] = "published"
        registry["batches"][batch_id]["material_ids"] = published
    save_registry(project_root, registry)
    return registry


def register_bridges(project_root: Path, bridge_dir: Path) -> dict[str, Any]:
    registry = load_registry(project_root)
    for srt in bridge_dir.glob("*.srt"):
        video = next((srt.with_suffix(suffix) for suffix in VIDEO_SUFFIXES if srt.with_suffix(suffix).is_file()), None)
        if not video:
            continue
        text = subtitle_text(srt)
        if not normalize(text):
            raise RuntimeError(f"桥接字幕为空：{srt}")
        material_id = _material_id("bridge", video, text)
        registry["materials"][material_id] = {
            "material_id": material_id, "role": "bridge", "product_id": registry.get("product_id", ""),
            "batch_id": "manual-bridge", "source_copy_id": "", "text": text, "text_path": "",
            "video": str(video), "srt": str(srt), "asset_base": srt.stem, "pre_roll_asset_base": "",
            "video_sha256": sha256_file(video), "srt_sha256": sha256_file(srt), "active": True,
            "inactive_reason": "", "published_at": now(),
        }
    save_registry(project_root, registry)
    return reconcile(project_root)


def active_index(project_root: Path) -> dict[str, Any]:
    reconcile_physical_materials(project_root)
    registry = reconcile(project_root)
    materials = [entry for entry in registry["materials"].values() if entry.get("active") and entry.get("role") in {"hook", "product", "cta"}]
    return {"schema_version": "3.0", "product_id": registry.get("product_id", ""), "materials": sorted(materials, key=lambda item: item["material_id"]), "errors": []}


def write_snapshot(project_root: Path) -> dict[str, Any]:
    reconcile_physical_materials(project_root)
    registry = register_bridges(project_root, project_root / "素材" / "桥接视频")
    materials = [entry for entry in registry["materials"].values() if entry.get("active")]
    payload = {
        "schema_version": "1.0", "generated_at": now(), "product_id": registry.get("product_id", ""),
        "materials": sorted(materials, key=lambda item: item["material_id"]),
    }
    canonical = json.dumps(payload["materials"], ensure_ascii=False, sort_keys=True).encode("utf-8")
    payload["snapshot_sha256"] = hashlib.sha256(canonical).hexdigest()
    _atomic_write(snapshot_path(project_root), payload)
    return payload


def _core_ids(segments: list[dict[str, Any]]) -> set[str]:
    return {str(item.get("material_id", "")) for item in segments if item.get("role") in {"hook", "product", "cta"} and str(item.get("material_id", ""))}


ORDERED_CORE_KEY = re.compile(r"^(hook|product|cta):\d{2}:.+$")


def _normalized_history_core(project_root: Path, item: dict[str, Any]) -> dict[str, int]:
    """Upgrade legacy single-hook history to the ordered core identity in memory."""
    raw = {str(key): max(1, int(value)) for key, value in item.get("core_durations_ms", {}).items()}
    if raw and all(ORDERED_CORE_KEY.fullmatch(key) for key in raw):
        return raw

    material_ids = [str(value) for value in item.get("core_material_ids", []) if str(value)]
    if not material_ids:
        material_ids = list(raw)
    registry = load_registry(project_root)
    roles = {
        material_id: str(registry["materials"].get(material_id, {}).get("role", ""))
        for material_id in material_ids
    }
    if any(role not in {"hook", "product", "cta"} for role in roles.values()):
        raise RuntimeError("历史核心素材缺少角色信息，无法迁移到有序时间线重复度。")
    role_counts: dict[str, int] = {}
    ordered: dict[str, int] = {}
    for role in ("hook", "product", "cta"):
        role_ids = [material_id for material_id in material_ids if roles[material_id] == role]
        if len(role_ids) > 1:
            raise RuntimeError("旧历史记录含多个同角色素材但没有时间线顺序，禁止猜测迁移。")
        for material_id in role_ids:
            role_counts[role] = role_counts.get(role, 0) + 1
            ordered[f"{role}:{role_counts[role]:02d}:{material_id}"] = raw.get(material_id, 1)
    return ordered


def register_selection(project_root: Path, source_map: list[dict[str, Any]], selection_id: str) -> None:
    registry = reconcile(project_root)
    copies = []
    for item in source_map:
        segments = list(item.get("segments", []))
        copies.append({
            "copy_id": str(item.get("copy_id", "")),
            "core_material_ids": sorted(_core_ids(segments)),
            "core_durations_ms": core_durations(segments, dict(item.get("core_durations_ms", {}))),
        })
    registry["selections"][selection_id] = {"selection_id": selection_id, "status": "active", "created_at": now(), "copies": copies}
    save_registry(project_root, registry)


def abandon_selection(project_root: Path, selection_id: str) -> None:
    registry = load_registry(project_root)
    selection = registry["selections"].get(selection_id)
    if not selection or selection.get("status") != "active":
        raise RuntimeError("未找到可放弃的正式方案。")
    selection["status"] = "abandoned"
    selection["abandoned_at"] = now()
    save_registry(project_root, registry)


def register_finished(project_root: Path, manifest: dict[str, Any], output_dir: Path) -> None:
    registry = reconcile(project_root)
    for copy in manifest.get("copies", []):
        copy_id = str(copy.get("copy_id", ""))
        safe_id = copy_id.replace(" ", "_")
        declared_output = str(copy.get("output_video", "")).strip()
        output = Path(declared_output) if declared_output else output_dir / f"{safe_id}.mp4"
        finished_id = f"FIN-{hashlib.sha256((copy_id + str(output)).encode('utf-8')).hexdigest()[:16]}"
        registry["finished"][finished_id] = {
            "finished_id": finished_id, "copy_id": copy_id, "output_video": str(output),
            "core_material_ids": sorted(_core_ids(list(copy.get("segments", [])))),
            "core_durations_ms": dict(copy.get("core_durations_ms", {})),
            "active": output.is_file(), "inactive_reason": "" if output.is_file() else "missing_output", "created_at": now(),
        }
    save_registry(project_root, registry)


def active_history(project_root: Path) -> list[dict[str, Any]]:
    registry = reconcile(project_root)
    history: list[dict[str, Any]] = []
    for selection in registry["selections"].values():
        if selection.get("status") == "active":
            for copy in selection.get("copies", []):
                item = {"history_id": selection["selection_id"], "kind": "selection", **copy}
                item["core_durations_ms"] = _normalized_history_core(project_root, item)
                history.append(item)
    for finished in registry["finished"].values():
        if finished.get("active"):
            item = {"history_id": finished["finished_id"], "kind": "finished", "copy_id": finished.get("copy_id", ""), "core_material_ids": finished.get("core_material_ids", []), "core_durations_ms": finished.get("core_durations_ms", {})}
            item["core_durations_ms"] = _normalized_history_core(project_root, item)
            history.append(item)
    return history


def validate_manifest_against_history(project_root: Path, manifest: dict[str, Any], exclude_selection_id: str = "") -> None:
    """Reject an edited final Word if it collides with another active portfolio."""
    history = [item for item in active_history(project_root) if item.get("history_id") != exclude_selection_id]
    for copy in manifest.get("copies", []):
        core = core_durations(list(copy.get("segments", [])), dict(copy.get("core_durations_ms", {})))
        for item in history:
            previous = _normalized_history_core(project_root, item)
            assert_core_overlap_allowed(core, previous, label=f"{copy.get('copy_id', '?')} 与历史 {item.get('history_id', '?')}")


def history_conflicts(project_root: Path, plan: dict[str, Any]) -> dict[str, Any]:
    history = active_history(project_root)
    for raw_item in reuse_history(project_root):
        item = dict(raw_item)
        item["core_durations_ms"] = _normalized_history_core(project_root, item)
        history.append(item)
    durations = current_material_durations(project_root)
    blocked = []
    for candidate in plan.get("candidates", []):
        if candidate.get("status") != "eligible":
            continue
        core = core_durations(list(candidate.get("segments", [])), durations)
        for item in history:
            other = _normalized_history_core(project_root, item)
            overlap = duration_overlap(core, other)
            if overlap >= 0.60:
                blocked.append({"candidate_id": str(candidate.get("candidate_id", "")), "history_id": item["history_id"], "history_kind": item["kind"], "overlap": overlap, "core_durations_ms": core})
    report = {"schema_version": "1.0", "generated_at": now(), "history": history, "blocked": blocked, "history_count": len(history)}
    _atomic_write(history_report_path(project_root), report)
    return report
