"""Create or verify the maintenance seal consumed by onboarding-plan generation."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import environment_report_contract as contract  # noqa: E402

MANIFEST_NAME = "environment-onboarding-release.json"
SCHEMA_VERSION = "1.0"


def _atomic_write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("wb", delete=False, dir=path.parent, prefix=f".{path.name}.")
    try:
        with handle:
            handle.write(contract.canonical_bytes(value) + b"\n")
        os.replace(handle.name, path)
    finally:
        Path(handle.name).unlink(missing_ok=True)


def build_release(repo_root: Path) -> dict[str, Any]:
    root = repo_root.resolve(strict=True)
    base = {
        "schema_version": SCHEMA_VERSION,
        "workflow_version": contract.load_workflow_spec(root).get("workflow_version"),
        "plan_hashes": contract.build_plan_hashes(root),
    }
    base["release_sha256"] = __import__("hashlib").sha256(contract.canonical_bytes(base)).hexdigest()
    return base


def verify_release(repo_root: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    root = repo_root.resolve(strict=True)
    manifest_path = manifest_path or (root / "docs" / MANIFEST_NAME)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if set(manifest) != {"schema_version", "workflow_version", "plan_hashes", "release_sha256"}:
        raise ValueError("release manifest keys are invalid")
    supplied = manifest.pop("release_sha256")
    expected_hash = __import__("hashlib").sha256(contract.canonical_bytes(manifest)).hexdigest()
    if supplied != expected_hash:
        raise ValueError("release manifest hash mismatch")
    current = build_release(root)
    if manifest != {key: current[key] for key in manifest}:
        raise ValueError("project_changed_requires_maintenance_review")
    return {**current, "manifest_path": str(manifest_path.resolve()), "status": "passed"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--maintenance-confirmation")
    args = parser.parse_args()
    try:
        if args.write:
            if args.maintenance_confirmation != "maintenance-reviewed":
                raise ValueError("--write requires --maintenance-confirmation maintenance-reviewed")
            release = build_release(args.repo_root)
            manifest = args.repo_root.resolve(strict=True) / "docs" / MANIFEST_NAME
            _atomic_write(manifest, release)
            result = {**release, "manifest_path": str(manifest.resolve()), "status": "written"}
        else:
            result = verify_release(args.repo_root)
        code = 0
    except Exception as error:
        result = {"status": "failed", "error": f"{type(error).__name__}:{error}"}
        code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
