"""Run the repository unittest suite and emit one machine-readable final line."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "日志" / ".run-tests-json.lock"


def unsupported_interpreter() -> str:
    executable = str(Path(sys.executable).resolve()).replace("\\", "/").lower()
    return "hermes-agent" if "/hermes/hermes-agent/" in executable else ""


def process_is_alive(process_id: int) -> bool:
    if process_id <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(process_id, 0)
            return True
        except OSError:
            return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(process_id))
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, SystemError, ValueError):
        return False


def acquire_test_lock() -> tuple[int | None, int | None]:
    """Return an owned descriptor or the PID of an active full-suite runner."""
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            descriptor = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, str(os.getpid()).encode("ascii"))
            return descriptor, None
        except FileExistsError:
            try:
                owner = int(LOCK_PATH.read_text(encoding="ascii").strip())
            except (OSError, ValueError):
                owner = -1
            if owner > 0 and process_is_alive(owner):
                return None, owner
            LOCK_PATH.unlink(missing_ok=True)
    raise RuntimeError("Unable to acquire the full-suite test lock.")


def release_test_lock(descriptor: int) -> None:
    os.close(descriptor)
    LOCK_PATH.unlink(missing_ok=True)


def flatten_test_ids(suite: unittest.TestSuite) -> list[str]:
    result: list[str] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            result.extend(flatten_test_ids(item))
        else:
            result.append(item.id())
    return result


class HeartbeatTextTestResult(unittest.TextTestResult):
    def startTest(self, test: unittest.case.TestCase) -> None:
        print(f"test_running {test.id()}", flush=True)
        super().startTest(test)

    def stopTest(self, test: unittest.case.TestCase) -> None:
        print(f"test_finished {test.id()}", flush=True)
        super().stopTest(test)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start-directory", type=Path, default=ROOT / "tests")
    parser.add_argument("--test-name", help="Run one discovered unittest case in this Controller process.")
    parser.add_argument("--list-tests", action="store_true", help="List discovered test ids as JSON.")
    parser.add_argument("--aggregate-dir", type=Path, help="Aggregate shard JSON files from this directory.")
    args = parser.parse_args()
    if args.list_tests:
        suite = unittest.defaultTestLoader.discover(str(args.start_directory.resolve()))
        print(json.dumps({"schema_version": "1.0", "tests": flatten_test_ids(suite)}, ensure_ascii=False, separators=(",", ":")))
        return
    if args.aggregate_dir:
        reports = []
        for path in sorted(args.aggregate_dir.glob("shard-*.json")):
            reports.append(json.loads(path.read_text(encoding="utf-8")))
        if not reports:
            raise SystemExit("No shard JSON files found.")
        fields = ("ran", "passed", "failed", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")
        payload = {
            "schema_version": "1.0",
            "status": "passed" if all(item.get("status") == "passed" and item.get("exit_code") == 0 for item in reports) else "failed",
            **{field: sum(int(item.get(field, 0)) for item in reports) for field in fields},
            "exit_code": 0 if all(item.get("status") == "passed" and item.get("exit_code") == 0 for item in reports) else 1,
            "details": "\n".join(str(item.get("details", "")) for item in reports),
        }
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        raise SystemExit(payload["exit_code"])
    blocked = unsupported_interpreter()
    if blocked:
        print(json.dumps({
            "schema_version": "1.0", "status": "blocked", "ran": 0, "passed": 0, "failed": 0,
            "failures": 0, "errors": 0, "skipped": 0, "expected_failures": 0,
            "unexpected_successes": 0, "exit_code": 2,
            "details": f"Unsupported interpreter: {blocked}. Use the passed project Controller Python, or portable Python only for dependency-free static checks.",
        }, ensure_ascii=False, separators=(",", ":")))
        raise SystemExit(2)
    descriptor, owner = acquire_test_lock()
    if owner is not None:
        print(json.dumps({
            "schema_version": "1.0", "status": "blocked", "ran": 0, "passed": 0, "failed": 0,
            "failures": 0, "errors": 0, "skipped": 0, "expected_failures": 0,
            "unexpected_successes": 0, "exit_code": 2,
            "details": f"Full test suite already running (pid={owner}); wait for its JSON receipt instead of starting another run.",
        }, ensure_ascii=False, separators=(",", ":")))
        raise SystemExit(2)
    try:
        stream = io.StringIO()
        if args.test_name:
            sys.path.insert(0, str(args.start_directory.resolve()))
        suite = (unittest.defaultTestLoader.loadTestsFromName(args.test_name)
                 if args.test_name else unittest.defaultTestLoader.discover(str(args.start_directory.resolve())))
        result = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=HeartbeatTextTestResult).run(suite)
    finally:
        release_test_lock(descriptor)
    failures = len(result.failures)
    errors = len(result.errors)
    skipped = len(result.skipped)
    expected_failures = len(result.expectedFailures)
    unexpected_successes = len(result.unexpectedSuccesses)
    failed = failures + errors + unexpected_successes
    passed = result.testsRun - failed - skipped - expected_failures
    exit_code = 0 if result.wasSuccessful() else 1
    payload = {
        "schema_version": "1.0",
        "status": "passed" if exit_code == 0 else "failed",
        "ran": result.testsRun,
        "passed": passed,
        "failed": failed,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "expected_failures": expected_failures,
        "unexpected_successes": unexpected_successes,
        "exit_code": exit_code,
        "details": stream.getvalue(),
    }
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()

