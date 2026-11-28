"""CLI and atomic persistence shell for environment report contract v2.1."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import environment_report_contract as contract  # noqa: E402


ROOT = SCRIPT_DIR.parent
PLAN_HASH_FILES = contract.PLAN_HASH_FILES
TESTS_MANIFEST_KEY = contract.TESTS_MANIFEST_KEY
SENSEVOICE_MANIFEST_KEY = contract.SENSEVOICE_MANIFEST_KEY
REQUIRED_PASSED_STEPS = contract.REQUIRED_PASSED_STEPS
REQUIRED_DOCTOR_CHECKS = contract.REQUIRED_DOCTOR_CHECKS
InvalidLauncherError = contract.InvalidLauncherError
canonical_bytes = contract.canonical_bytes
same_path = contract.same_path
current_host_identity = contract.current_host_identity
host_fingerprint = contract.host_fingerprint
per_host_latest_path = contract.per_host_latest_path
sha256_file = contract.sha256_file
sha256_file_from_record = lambda record: hashlib.sha256(canonical_bytes(record) + b"\n").hexdigest()
validate_doctor_shape = contract.validate_doctor_shape
validate_doctor_detail_keys = contract.validate_doctor_detail_keys
validate_launcher = contract.validate_launcher


def build_plan_hashes(repo_root: Path, sensevoice_root: Path | None = None) -> dict[str, str]:
    return contract.build_plan_hashes(repo_root, sensevoice_root)


def emit_plan_context(
    repo_root: Path,
    profile: str,
    sensevoice_root: Path | None,
    sensevoice_url: str,
    sensevoice_mode: str,
    attempt_id: str,
    *,
    launcher_probe: Callable[[Path], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return contract.emit_plan_context(
        repo_root, profile, sensevoice_root, sensevoice_url, sensevoice_mode, attempt_id,
        launcher_probe=launcher_probe or validate_launcher,
    )


def validate(report: dict[str, Any]) -> None:
    contract.validate(report, root=ROOT)


def history_attempt_ids(path: Path) -> set[str]:
    return {str(item["attempt_id"]) for item in load_history(path)}


def load_history(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    previous_history_hash: str | None = None
    previous_host_hashes: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"history line {number} is invalid JSON: {error}") from error
        if not isinstance(item, dict):
            raise ValueError(f"history line {number} is not an object")
        stored_hash = item.get("report_sha256")
        base = {key: value for key, value in item.items() if key != "report_sha256"}
        if stored_hash != hashlib.sha256(canonical_bytes(base)).hexdigest():
            raise ValueError(f"history line {number} report_sha256 mismatch")
        if item.get("previous_history_sha256") != previous_history_hash:
            raise ValueError(f"history line {number} previous_history_sha256 mismatch")
        fingerprint = str(item.get("host", {}).get("fingerprint_sha256", ""))
        if not contract.SHA256.fullmatch(fingerprint):
            raise ValueError(f"history line {number} host fingerprint is invalid")
        if item.get("previous_report_sha256") != previous_host_hashes.get(fingerprint):
            raise ValueError(f"history line {number} previous_report_sha256 mismatch")
        record_hash = sha256_file_from_record(item)
        previous_history_hash = record_hash
        previous_host_hashes[fingerprint] = record_hash
        records.append(item)
    return records


def history_record(path: Path, attempt_id: str) -> dict[str, Any] | None:
    return next((item for item in load_history(path) if item.get("attempt_id") == attempt_id), None)


@contextmanager
def report_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("another environment report writer holds the lock") from error
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write(path: Path, payload: bytes, suffix: str) -> None:
    temporary = path.parent / f".{path.name}.{suffix}.tmp"
    with temporary.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _repair_latest(latest: Path, record: dict[str, Any], suffix: str) -> None:
    _atomic_write(latest, canonical_bytes(record) + b"\n", suffix)


def persist(
    report: dict[str, Any],
    latest: Path,
    history: Path,
    *,
    launcher_probe: Callable[[Path], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    launcher = (launcher_probe or validate_launcher)(ROOT)
    if not same_path(report.get("launcher"), launcher["executable"]):
        raise InvalidLauncherError("report launcher does not match the validated writer executable")
    identity = current_host_identity()
    if report["host"]["fingerprint_sha256"] != host_fingerprint(identity):
        raise ValueError("report host fingerprint does not match the machine running the writer")
    validate(report)
    if report["status"] == "passed":
        contract.verify_current_disk_reserves(report)
    latest.parent.mkdir(parents=True, exist_ok=True)
    history.parent.mkdir(parents=True, exist_ok=True)
    with report_lock(latest.parent / ".environment-deployment.lock"):
        attempt_id = str(report["attempt_id"])
        history_records = load_history(history)
        existing = next((item for item in history_records if item.get("attempt_id") == attempt_id), None)
        if existing is not None:
            if existing is not history_records[-1]:
                raise ValueError(f"attempt_id replay is not the history tail: {attempt_id}")
            chain_keys = {"previous_report_sha256", "previous_history_sha256", "report_sha256"}
            existing_base = {key: value for key, value in existing.items() if key not in chain_keys}
            input_base = {key: value for key, value in report.items() if key not in chain_keys}
            if canonical_bytes(existing_base) != canonical_bytes(input_base):
                raise ValueError(f"attempt_id already exists with different content: {attempt_id}")
            _repair_latest(latest, existing, f"{attempt_id}.repair")
            return existing
        persisted = dict(report)
        for key in ("report_sha256", "previous_report_sha256", "previous_history_sha256"):
            persisted.pop(key, None)
        fingerprint = persisted["host"]["fingerprint_sha256"]
        previous_host = next(
            (item for item in reversed(history_records) if item.get("host", {}).get("fingerprint_sha256") == fingerprint),
            None,
        )
        latest_hash = sha256_file(latest)
        expected_host_hash = sha256_file_from_record(previous_host) if previous_host else None
        if latest_hash != expected_host_hash:
            if previous_host is None:
                raise ValueError("orphan per-host latest has no recoverable history record")
            _repair_latest(latest, previous_host, f"{attempt_id}.prior-repair")
            latest_hash = expected_host_hash
        persisted["previous_report_sha256"] = latest_hash
        persisted["previous_history_sha256"] = sha256_file_from_record(history_records[-1]) if history_records else None
        persisted["report_sha256"] = hashlib.sha256(canonical_bytes(persisted)).hexdigest()
        payload = canonical_bytes(persisted) + b"\n"
        history_bytes = history.read_bytes() if history.is_file() else b""
        if history_bytes and not history_bytes.endswith(b"\n"):
            raise ValueError("history JSONL does not end with a complete record")
        _atomic_write(history, history_bytes + payload, attempt_id)
        _atomic_write(latest, payload, attempt_id)
        return persisted


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path)
    parser.add_argument("--emit-plan-context", action="store_true")
    parser.add_argument("--attempt-id")
    parser.add_argument("--sensevoice-profile", choices=("local", "remote"))
    parser.add_argument("--sensevoice-root", type=Path)
    parser.add_argument("--sensevoice-url")
    parser.add_argument("--sensevoice-mode", choices=("Gpu", "Cpu", "not_applicable"))
    parser.add_argument("--context-output", type=Path)
    parser.add_argument("--latest", type=Path)
    parser.add_argument("--history", type=Path, default=ROOT / "日志" / "environment_deployment.jsonl")
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        launcher = validate_launcher(ROOT)
        if args.emit_plan_context:
            if (
                args.input is not None or args.latest is not None or args.attempt_id is None
                or args.sensevoice_profile is None or args.sensevoice_url is None or args.sensevoice_mode is None
            ):
                raise ValueError("--emit-plan-context requires --attempt-id/profile/url/mode and forbids --input/--latest")
            if not same_path(args.history, ROOT / "日志" / "environment_deployment.jsonl"):
                raise ValueError("--emit-plan-context forbids a custom --history path")
            result = emit_plan_context(
                ROOT, args.sensevoice_profile, args.sensevoice_root, args.sensevoice_url,
                args.sensevoice_mode, args.attempt_id, launcher_probe=lambda _root: launcher,
            )
            if args.context_output is not None:
                expected = ROOT / "日志" / "environment-plan-context" / f"{args.attempt_id}.json"
                if not same_path(args.context_output, expected):
                    raise ValueError(f"context output must be the per-attempt path: {expected}")
                expected.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write(expected, canonical_bytes(result) + b"\n", args.attempt_id)
                result["context_output"] = str(expected.resolve())
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            raise SystemExit(0)
        if args.input is None or any(value is not None for value in (
            args.attempt_id, args.sensevoice_profile, args.sensevoice_root, args.sensevoice_url, args.sensevoice_mode, args.context_output
        )):
            raise ValueError("report persistence requires --input and forbids plan-context arguments")
        report = json.loads(args.input.read_text(encoding="utf-8-sig"))
        fingerprint = report["host"]["fingerprint_sha256"]
        expected_latest = per_host_latest_path(ROOT, fingerprint)
        latest = args.latest or expected_latest
        if not same_path(latest, expected_latest):
            raise ValueError(f"latest must be the per-host path: {expected_latest}")
        expected_history = ROOT / "日志" / "environment_deployment.jsonl"
        if not same_path(args.history, expected_history):
            raise ValueError(f"history must be the shared path: {expected_history}")
        written = persist(report, latest, args.history, launcher_probe=lambda _root: launcher)
        result = {
            "write_status": "passed", "report_status": written["status"],
            "attempt_id": written["attempt_id"], "report_sha256": written["report_sha256"],
            "latest": str(latest.resolve()), "history": str(args.history.resolve()),
        }
        exit_code = 0
    except Exception as error:
        result = {
            "write_status": "failed", "report_status": None,
            "error_code": "invalid_launcher" if isinstance(error, InvalidLauncherError) else "invalid_deployment_report",
            "error": f"{type(error).__name__}:{error}",
        }
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
