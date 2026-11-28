"""Validate that an onboarding plan cites a real top-level plan context, not its template."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import environment_report_contract as contract  # noqa: E402


def validate_context(context: dict, repo_root: Path, attempt_id: str) -> dict[str, object]:
    if not isinstance(context, dict) or context.get("context_status") != "generated":
        raise ValueError("context must be the top-level generated plan context")
    if "status" in context or "resources" in context:
        raise ValueError("staging_template cannot be used as a plan context")
    if context.get("attempt_id") != contract.validate_attempt_id(attempt_id):
        raise ValueError("context attempt_id does not match")
    root = repo_root.resolve(strict=True)
    if not contract.same_path(context.get("repo_root"), root):
        raise ValueError("context repo_root does not match")
    supplied_hash = context.get("plan_context_sha256")
    template = context.get("staging_template")
    if not isinstance(template, dict):
        raise ValueError("context staging_template is missing")
    if template.get("plan_context_sha256") != supplied_hash:
        raise ValueError("staging_template plan_context_sha256 does not match top-level context")
    unsigned = {key: value for key, value in context.items() if key not in {"plan_context_sha256", "context_output"}}
    unsigned["staging_template"] = {
        key: value for key, value in template.items() if key != "plan_context_sha256"
    }
    if supplied_hash != __import__("hashlib").sha256(contract.canonical_bytes(unsigned)).hexdigest():
        raise ValueError("plan_context_sha256 mismatch")
    profile = context.get("sensevoice_profile")
    source = Path(str(context["sensevoice_root"])) if profile == "local" else None
    expected_hashes = contract.build_plan_hashes(root, source)
    if context.get("plan_hashes") != expected_hashes:
        raise ValueError("plan_hashes are stale or incomplete")
    return {"status": "passed", "attempt_id": attempt_id, "plan_context_sha256": supplied_hash}


def validate(path: Path, repo_root: Path, attempt_id: str) -> dict[str, object]:
    context = json.loads(path.read_text(encoding="utf-8-sig"))
    return validate_context(context, repo_root, attempt_id)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--attempt-id", required=True)
    args = parser.parse_args()
    try:
        result = validate(args.context, args.repo_root, args.attempt_id)
        exit_code = 0
    except Exception as error:
        result = {"status": "failed", "error": f"{type(error).__name__}:{error}"}
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
