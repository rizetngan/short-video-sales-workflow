#!/usr/bin/env python
"""Build an exact material index from video-split output manifest and copy text files."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


ROLE_CONFIG = {
    "hook": ("K", "开头钩子"),
    "product": ("P", "产品信息"),
    "cta": ("CTA", "下单引导"),
}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").strip()


def build_index(records: list[dict], material_root: Path, product_id: str) -> dict:
    materials: list[dict] = []
    errors: list[str] = []

    for record in records:
        if record.get("status") != "success":
            errors.append(f"{record.get('copy_id', '?')}: split status is not success")
            continue

        copy_id = str(record["copy_id"])
        assets = record.get("assets", {})
        if not isinstance(assets, dict) or not assets:
            errors.append(f"{copy_id}: split manifest has no executable assets")
            continue
        unknown_roles = sorted(set(assets) - set(ROLE_CONFIG))
        if unknown_roles:
            errors.append(f"{copy_id}: split manifest has unknown roles {unknown_roles}")
            continue
        for role, asset in assets.items():
            prefix, folder_name = ROLE_CONFIG[role]
            text_path = material_root / folder_name / f"{copy_id}.txt"
            video_path = Path(str(asset.get("video", "")))
            srt_path = Path(str(asset.get("srt", "")))
            if not text_path.exists() or not video_path.exists() or not srt_path.exists():
                errors.append(f"{copy_id}/{role}: missing txt/video/srt")
                continue
            materials.append(
                {
                    "material_id": f"{prefix}-{copy_id}",
                    "product_id": product_id,
                    "source_copy_id": copy_id,
                    "role": role,
                    "text": read_text(text_path),
                    "asset_base": str(asset["asset_base"]),
                    "video": str(video_path),
                    "srt": str(srt_path),
                    "pre_roll_asset_base": str(record.get("pre_roll_asset_base", "")),
                }
            )

    return {
        "schema_version": "2.0",
        "product_id": product_id,
        "materials": materials,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build exact material index for final video mixing.")
    parser.add_argument("--split-manifest", type=Path, required=True)
    parser.add_argument("--material-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--product-id", default="batch-product")
    args = parser.parse_args()

    records = read_json(args.split_manifest)
    if not isinstance(records, list):
        raise ValueError("Split manifest must be a JSON list.")
    index = build_index(records, args.material_root, args.product_id)
    if index["errors"]:
        raise RuntimeError("Material index errors: " + " | ".join(index["errors"][:10]))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"materials={len(index['materials'])}")
    print(f"output={args.output}")


if __name__ == "__main__":
    main()
