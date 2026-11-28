"""Fail-closed verifier for the approved SenseVoice source-only wheelhouse."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path


SHA256 = re.compile(r"^[0-9a-f]{64}$")
WHEELHOUSE = Path("wheelhouse") / "sensevoice-cp311-win_amd64"
LOCKS = ("requirements-sensevoice-gpu.lock.txt", "requirements-sensevoice-cpu.lock.txt")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(repo_root: Path) -> dict[str, object]:
    root = repo_root.resolve(strict=True)
    wheelhouse = root / WHEELHOUSE
    manifest_path = wheelhouse / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if set(manifest) != {"schema_version", "purpose", "source_index", "artifacts"}:
        raise ValueError("wheelhouse manifest keys are invalid")
    if manifest["schema_version"] != "1.0" or manifest["source_index"] != "https://pypi.org/simple":
        raise ValueError("wheelhouse manifest identity is invalid")
    artifacts = manifest["artifacts"]
    if not isinstance(artifacts, list) or len(artifacts) != 5:
        raise ValueError("wheelhouse manifest must contain exactly five artifacts")
    names: set[str] = set()
    hashes: list[str] = []
    for item in artifacts:
        if set(item) != {"source", "source_sha256", "wheel", "wheel_sha256"}:
            raise ValueError("wheelhouse artifact keys are invalid")
        wheel_name = str(item["wheel"])
        if Path(wheel_name).name != wheel_name or not wheel_name.endswith(".whl") or wheel_name in names:
            raise ValueError("wheelhouse artifact filename is invalid")
        names.add(wheel_name)
        for key in ("source_sha256", "wheel_sha256"):
            if not SHA256.fullmatch(str(item[key])):
                raise ValueError(f"wheelhouse artifact {key} is invalid")
        wheel = wheelhouse / wheel_name
        if not wheel.is_file() or wheel.is_symlink() or sha256(wheel) != item["wheel_sha256"]:
            raise ValueError(f"wheelhouse wheel hash mismatch: {wheel_name}")
        hashes.append(str(item["wheel_sha256"]))
    actual_wheels = {path.name for path in wheelhouse.glob("*.whl") if path.is_file()}
    if actual_wheels != names:
        raise ValueError("wheelhouse contains missing or unexpected wheel files")
    for lock_name in LOCKS:
        content = (root / lock_name).read_text(encoding="utf-8-sig")
        if any(f"--hash=sha256:{digest}" not in content for digest in hashes):
            raise ValueError(f"wheelhouse hashes are absent from {lock_name}")
    return {"wheelhouse": str(wheelhouse), "manifest_sha256": sha256(manifest_path), "wheel_count": len(names), "status": "passed"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = verify(args.repo_root)
        exit_code = 0
    except Exception as error:
        result = {"status": "failed", "error": f"{type(error).__name__}:{error}"}
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
