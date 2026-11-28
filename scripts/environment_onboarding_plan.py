"""Generate and validate a machine-readable, non-deploying onboarding plan package."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import environment_onboarding_release as release  # noqa: E402
import environment_report_contract as contract  # noqa: E402
import validate_environment_plan_context as context_validator  # noqa: E402
import verify_sensevoice_wheelhouse as wheelhouse  # noqa: E402

SCHEMA_VERSION = "1.2"
PLAN_DIR = ROOT / "日志" / "environment-onboarding-plans"
REPOSITORY_TOPOLOGIES = {
    "shared_workspace": {
        "writer_scope": "all_hosts_using_this_repo_root",
        "rule": "one onboarding writer across the shared repo root; host reports remain per-host",
    },
    "local_replica": {
        "writer_scope": "this_local_repo_copy",
        "rule": "one onboarding writer in this local copy; do not copy venv, cache, or reports between replicas",
    },
}

OPERATOR_READ_SET = (
    "项目接入指令.txt",
    "AGENTS.md",
    "workflow_spec.json",
    "docs/environment-onboarding-release.json",
)


def _sha(value: Any) -> str:
    return __import__("hashlib").sha256(contract.canonical_bytes(value)).hexdigest()


def _atomic_write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("wb", delete=False, dir=path.parent, prefix=f".{path.name}.")
    try:
        with handle:
            handle.write(contract.canonical_bytes(value) + b"\n")
        os.replace(handle.name, path)
    finally:
        Path(handle.name).unlink(missing_ok=True)


def expected_paths(repo_root: Path, attempt_id: str) -> tuple[Path, Path]:
    contract.validate_attempt_id(attempt_id)
    root = repo_root.resolve(strict=True)
    return (
        root / "日志" / "environment-plan-context" / f"{attempt_id}.json",
        root / "日志" / "environment-onboarding-plans" / f"{attempt_id}.json",
    )


def _existing_parent(path: Path) -> Path:
    current = path.resolve(strict=False)
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def disk_evidence(paths: dict[str, Path]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for purpose, path in paths.items():
        resolved = path.resolve(strict=False)
        anchor = _existing_parent(resolved)
        drive = (anchor.drive or anchor.anchor).upper()
        if not drive:
            raise ValueError(f"cannot determine drive for {path}")
        record = grouped.setdefault(drive, {"drive": drive, "paths": [], "purposes": [], "free_gib": None})
        record["paths"].append(str(resolved))
        record["purposes"].append(purpose)
        record["free_gib"] = round(shutil.disk_usage(anchor).free / (1024**3), 2)
    return [
        {**record, "paths": sorted(set(record["paths"]), key=str.casefold), "purposes": sorted(set(record["purposes"]))}
        for _, record in sorted(grouped.items())
    ]


def gpu_evidence() -> dict[str, Any]:
    try:
        run = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
        )
        return {"status": "observed" if run.returncode == 0 else "unavailable", "exit_code": run.returncode,
                "raw": run.stdout.strip() or run.stderr.strip()}
    except FileNotFoundError:
        return {"status": "unavailable", "exit_code": None, "raw": "nvidia-smi_not_found"}


def read_only_baseline(
    repo_root: Path, attempt_id: str, profile: str, sense_root: Path | None, url: str, mode: str,
    modelscope_cache: Path | None, bgm_cache: Path, bgm_mode: str,
) -> dict[str, Any]:
    command = [
        "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(repo_root / "scripts" / "doctor.ps1"),
        "-ProjectRoot", str(repo_root), "-EnvironmentRoot", str(repo_root), "-RequireSenseVoice", "-RequireBgm",
        "-NoWriteProbe", "-AttemptId", attempt_id, "-SenseVoiceProfile", profile, "-SenseVoiceMode", mode,
        "-SenseVoiceUrl", url, "-BgmModelCache", str(bgm_cache), "-BgmMode", bgm_mode,
    ]
    if profile == "local":
        command.extend(["-SenseVoiceRoot", str(sense_root), "-ModelScopeCache", str(modelscope_cache)])
    environment = os.environ.copy()
    # The portable launcher can inherit PowerShell 7 module paths. Windows
    # PowerShell 5.1 then resolves an incompatible module set and loses its
    # built-in Get-FileHash command before doctor can emit a baseline.
    environment["PSModulePath"] = ";".join(filter(None, [
        os.environ.get("USERPROFILE", "") + "\\Documents\\WindowsPowerShell\\Modules",
        os.environ.get("ProgramFiles", "") + "\\WindowsPowerShell\\Modules",
        os.environ.get("WINDIR", r"C:\\Windows") + "\\System32\\WindowsPowerShell\\v1.0\\Modules",
    ]))
    run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False, env=environment)
    lines = [line for line in run.stdout.splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"doctor did not emit JSON: {run.stderr.strip()}")
    result = json.loads(lines[-1])
    return {"exit_code": run.returncode, "result": result, "stderr": run.stderr.strip()}


def assets(repo_root: Path, profile: str, sense_root: Path | None, context: dict[str, Any], wheel: dict[str, Any]) -> list[dict[str, Any]]:
    snapshot = repo_root / "portable" / "env-seeds"
    result = [
        {"role": "base_launcher", "path": context["python_launcher"], "status": "selected"},
        {"role": "sensevoice_wheelhouse", "path": wheel["wheelhouse"], "status": "selected"},
        {"role": "runtime_snapshot", "path": str(snapshot.resolve(strict=False)),
         "status": "operation_blocked" if snapshot.is_dir() else "not_present"},
    ]
    if profile == "local":
        result.append({"role": "sensevoice_source_payload", "path": str(sense_root), "status": "selected"})
    return result


def build_plan(
    repo_root: Path, attempt_id: str, context: dict[str, Any], release_data: dict[str, Any], baseline: dict[str, Any],
    wheel: dict[str, Any], model_cache: Path | None, bgm_cache: Path, cache_approval_reference: str | None,
    repository_topology: str = "shared_workspace", requested_bgm_mode: str = "Gpu",
) -> dict[str, Any]:
    if repository_topology not in REPOSITORY_TOPOLOGIES:
        raise ValueError("repository topology is invalid")
    if requested_bgm_mode not in {"Cpu", "Gpu", "Both"}:
        raise ValueError("requested BGM mode is invalid")
    profile = context["sensevoice_profile"]
    source = Path(context["sensevoice_root"]) if profile == "local" else None
    paths = {"repo_root": repo_root, "bgm_model_cache": bgm_cache}
    if profile == "local":
        paths.update({"sensevoice_root": source, "modelscope_cache": model_cache})
    approval = "declared_by_user" if cache_approval_reference else "pending_user_approval"
    plan = {
        "schema_version": SCHEMA_VERSION, "status": "generated", "attempt_id": attempt_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "repo_root": str(repo_root), "repository_topology": repository_topology, "requested_bgm_mode": requested_bgm_mode,
        "release": release_data, "assets": assets(repo_root, profile, source, context, wheel),
        "cache": {"modelscope": str(model_cache) if model_cache else None, "bgm": str(bgm_cache),
                  "approval_state": approval, "approval_reference": cache_approval_reference},
        "plan_context": context, "baseline": baseline, "wheelhouse": wheel, "gpu": gpu_evidence(),
        "disk_drives": disk_evidence(paths),
        "deployment_request": {"controller": "full_probe_decides", "sensevoice": "full_probe_decides",
                               "bgm": {"requested_mode": requested_bgm_mode, "action": "full_probe_decides"}, "portable_snapshot": "blocked"},
        "service_strategy": "probe_existing_api_then_start_only_if_unreachable",
        "acceptance": {"doctor": {"overall": "pass", "acceptance_mode": "strict", "acceptance_eligible": True},
                       "tests": {"status": "passed", "failed": 0, "errors": 0, "unexpected_successes": 0}},
        "failure_policy": "write_formal_failed_or_blocked_report_preserve_existing_environments_no_media",
    }
    plan["plan_sha256"] = _sha(plan)
    return plan


def validate_plan(plan: object, repo_root: Path, attempt_id: str) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise ValueError("onboarding plan must be an object")
    keys = {
        "schema_version", "status", "attempt_id", "generated_at_utc", "repo_root", "repository_topology", "requested_bgm_mode", "release", "assets", "cache",
        "plan_context", "baseline", "wheelhouse", "gpu", "disk_drives", "deployment_request", "service_strategy",
        "acceptance", "failure_policy", "plan_sha256",
    }
    if set(plan) != keys or plan.get("schema_version") != SCHEMA_VERSION or plan.get("status") != "generated":
        raise ValueError("onboarding plan schema is invalid")
    if plan.get("attempt_id") != contract.validate_attempt_id(attempt_id):
        raise ValueError("onboarding plan attempt_id does not match")
    root = repo_root.resolve(strict=True)
    if not contract.same_path(plan.get("repo_root"), root):
        raise ValueError("onboarding plan repo_root does not match")
    topology = plan.get("repository_topology")
    if topology not in REPOSITORY_TOPOLOGIES:
        raise ValueError("onboarding plan repository topology is invalid")
    requested_bgm_mode = plan.get("requested_bgm_mode")
    if requested_bgm_mode not in {"Cpu", "Gpu", "Both"}:
        raise ValueError("onboarding plan requested BGM mode is invalid")
    unsigned = dict(plan)
    supplied_hash = unsigned.pop("plan_sha256")
    if supplied_hash != _sha(unsigned):
        raise ValueError("onboarding plan hash mismatch")
    release_data = release.verify_release(root)
    if plan.get("release") != release_data:
        raise ValueError("onboarding plan release evidence is stale")
    context_validator.validate_context(plan["plan_context"], root, attempt_id)
    baseline = plan.get("baseline")
    result = baseline.get("result") if isinstance(baseline, dict) else None
    if not isinstance(result, dict) or baseline.get("exit_code") not in {1, 2}:
        raise ValueError("onboarding baseline must be a provisional non-acceptance")
    if result.get("attempt_id") != attempt_id or result.get("acceptance_mode") != "read_only_baseline" or result.get("acceptance_eligible") is not False:
        raise ValueError("onboarding baseline identity is invalid")
    names = {item.get("name") for item in result.get("checks", []) if isinstance(item, dict)}
    if not contract.REQUIRED_DOCTOR_CHECKS.issubset(names):
        raise ValueError("onboarding baseline checks are incomplete")
    if not isinstance(plan.get("wheelhouse"), dict) or plan["wheelhouse"].get("status") != "passed":
        raise ValueError("onboarding wheelhouse evidence is invalid")
    cache = plan.get("cache")
    if not isinstance(cache, dict) or cache.get("approval_state") not in {"declared_by_user", "pending_user_approval"}:
        raise ValueError("onboarding cache approval is invalid")
    if cache["approval_state"] == "declared_by_user" and not str(cache.get("approval_reference") or "").strip():
        raise ValueError("declared cache approval requires a reference")
    if plan.get("deployment_request", {}).get("portable_snapshot") != "blocked":
        raise ValueError("portable snapshot must remain blocked")
    if plan["deployment_request"].get("bgm") != {"requested_mode": requested_bgm_mode, "action": "full_probe_decides"}:
        raise ValueError("onboarding plan BGM deployment request is invalid")
    if result.get("requirements", {}).get("bgm_mode") != requested_bgm_mode:
        raise ValueError("onboarding baseline BGM mode is not bound to the plan")
    tests = plan.get("acceptance", {}).get("tests", {})
    if "ran" in tests or any(isinstance(value, int) and value > 0 for value in tests.values()):
        raise ValueError("onboarding plan must not hardcode a test count")
    return {"status": "passed", "attempt_id": attempt_id, "plan_sha256": supplied_hash,
            "proceed_allowed": cache["approval_state"] == "declared_by_user",
            "repository_topology": topology}


def summary(plan: dict[str, Any], repo_root: Path, attempt_id: str, plan_path: Path) -> dict[str, Any]:
    validation = validate_plan(plan, repo_root, attempt_id)
    baseline = plan["baseline"]["result"]
    cache = plan["cache"]
    topology = plan["repository_topology"]
    return {
        "status": "passed",
        "attempt_id": attempt_id,
        "plan_path": str(plan_path.resolve()),
        "operator_mode": "controlled_summary_only",
        "operator_read_set": list(OPERATOR_READ_SET),
        "operator_read_rule": "do_not_open_or_paste_raw_plan_context_or_baseline_unless_validation_fails",
        "evidence": {
            "release_sha256": plan["release"]["release_sha256"],
            "plan_context_sha256": plan["plan_context"]["plan_context_sha256"],
            "plan_sha256": plan["plan_sha256"],
        },
        "repository_topology": topology,
        "writer_scope": REPOSITORY_TOPOLOGIES[topology]["writer_scope"],
        "writer_rule": REPOSITORY_TOPOLOGIES[topology]["rule"],
        "requested_bgm_mode": plan["requested_bgm_mode"],
        "bgm_runtime_status": "pending_strict_doctor",
        "baseline_overall": baseline.get("overall", "not_provided"),
        "baseline_interpretation": "provisional_non_acceptance_full_probe_decides",
        "cache_candidates": {"modelscope": cache["modelscope"], "bgm": cache["bgm"]},
        "target_disk_evidence": [
            {"drive": item["drive"], "free_gib": item["free_gib"], "purposes": item["purposes"]}
            for item in plan["disk_drives"]
        ],
        "cache_approval_state": cache["approval_state"],
        "cache_validation": "pending_bootstrap_and_strict_doctor",
        "cache_approval_scope": "cache_paths_only_not_deployment_authorization",
        "proceed_allowed": validation["proceed_allowed"],
        "next_action": "request_cache_approval_reference" if not validation["proceed_allowed"] else "await_separate_user_proceed_approval",
        "media_processing": "forbidden",
    }


def generate(args: argparse.Namespace) -> dict[str, Any]:
    root = args.repo_root.resolve(strict=True)
    attempt_id = contract.validate_attempt_id(args.attempt_id)
    profile, mode, url = args.sensevoice_profile, args.sensevoice_mode, contract.normalize_sensevoice_url(args.sensevoice_url)
    if profile == "local" and not contract.is_loopback_url(url):
        raise ValueError("local onboarding requires a loopback SenseVoice URL")
    source = args.sensevoice_root.resolve(strict=True) if profile == "local" else None
    if profile == "local" and (not (source / "app.py").is_file() or args.modelscope_cache is None):
        raise ValueError("local onboarding requires app.py and --modelscope-cache")
    if profile == "remote" and (args.sensevoice_root is not None or args.modelscope_cache is not None or mode != "not_applicable"):
        raise ValueError("remote onboarding forbids local SenseVoice inputs")
    release_data = release.verify_release(root)
    context = contract.emit_plan_context(root, profile, source, url, mode, attempt_id)
    context_path, plan_path = expected_paths(root, attempt_id)
    if args.output is not None and not contract.same_path(args.output, plan_path):
        raise ValueError(f"output must be the per-attempt path: {plan_path}")
    _atomic_write(context_path, context)
    context["context_output"] = str(context_path.resolve())
    context_validator.validate_context(context, root, attempt_id)
    baseline = read_only_baseline(root, attempt_id, profile, source, url, mode, args.modelscope_cache, args.bgm_model_cache, args.bgm_mode)
    wheel = wheelhouse.verify(root)
    plan = build_plan(root, attempt_id, context, release_data, baseline, wheel, args.modelscope_cache, args.bgm_model_cache, args.cache_approval_reference, args.repository_topology, args.bgm_mode)
    validate_plan(plan, root, attempt_id)
    _atomic_write(plan_path, plan)
    return {"status": "passed", "attempt_id": attempt_id, "plan_path": str(plan_path.resolve()),
            "context_path": str(context_path.resolve()), "plan_sha256": plan["plan_sha256"],
            "proceed_allowed": bool(args.cache_approval_reference)}


def approve_cache(plan_path: Path, repo_root: Path, attempt_id: str, approval_reference: str) -> dict[str, Any]:
    reference = approval_reference.strip()
    if not reference:
        raise ValueError("cache approval reference is required")
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    validation = validate_plan(plan, repo_root, attempt_id)
    if validation["proceed_allowed"] or plan["cache"]["approval_state"] != "pending_user_approval":
        raise ValueError("cache approval transition requires a pending plan")
    plan["cache"] = {**plan["cache"], "approval_state": "declared_by_user", "approval_reference": reference}
    plan["plan_sha256"] = _sha({key: value for key, value in plan.items() if key != "plan_sha256"})
    validate_plan(plan, repo_root, attempt_id)
    _atomic_write(plan_path, plan)
    return {"status": "passed", "attempt_id": attempt_id, "plan_path": str(plan_path.resolve()),
            "plan_sha256": plan["plan_sha256"], "proceed_allowed": True,
            "approval_transition": "reused_validated_plan_without_new_baseline"}


def main() -> None:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--generate", action="store_true")
    group.add_argument("--validate", type=Path)
    group.add_argument("--summary", type=Path)
    group.add_argument("--approve-cache", type=Path)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--sensevoice-profile", choices=("local", "remote"))
    parser.add_argument("--sensevoice-root", type=Path)
    parser.add_argument("--sensevoice-url")
    parser.add_argument("--sensevoice-mode", choices=("Gpu", "Cpu", "not_applicable"))
    parser.add_argument("--modelscope-cache", type=Path)
    parser.add_argument("--bgm-model-cache", type=Path)
    parser.add_argument("--bgm-mode", choices=("Cpu", "Gpu", "Both"))
    parser.add_argument("--cache-approval-reference")
    parser.add_argument("--repository-topology", choices=tuple(REPOSITORY_TOPOLOGIES))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if args.generate:
            if not all((args.sensevoice_profile, args.sensevoice_url, args.sensevoice_mode, args.bgm_model_cache, args.bgm_mode, args.repository_topology)):
                raise ValueError("--generate requires profile/url/mode/bgm cache/bgm mode/repository topology")
            result = generate(args)
        elif args.validate:
            if any(value is not None for value in (args.sensevoice_profile, args.sensevoice_root, args.sensevoice_url, args.sensevoice_mode, args.modelscope_cache, args.bgm_model_cache, args.bgm_mode, args.cache_approval_reference, args.repository_topology, args.output)):
                raise ValueError("--validate only accepts repo root, attempt id and plan path")
            plan = json.loads(args.validate.read_text(encoding="utf-8-sig"))
            result = validate_plan(plan, args.repo_root, args.attempt_id)
        elif args.summary:
            if any(value is not None for value in (args.sensevoice_profile, args.sensevoice_root, args.sensevoice_url, args.sensevoice_mode, args.modelscope_cache, args.bgm_model_cache, args.bgm_mode, args.cache_approval_reference, args.repository_topology, args.output)):
                raise ValueError("--summary only accepts repo root, attempt id and plan path")
            plan = json.loads(args.summary.read_text(encoding="utf-8-sig"))
            result = summary(plan, args.repo_root, args.attempt_id, args.summary)
        else:
            if any(value is not None for value in (args.sensevoice_profile, args.sensevoice_root, args.sensevoice_url, args.sensevoice_mode, args.modelscope_cache, args.bgm_model_cache, args.bgm_mode, args.repository_topology, args.output)):
                raise ValueError("--approve-cache only accepts repo root, attempt id, plan path and approval reference")
            result = approve_cache(args.approve_cache, args.repo_root, args.attempt_id, args.cache_approval_reference or "")
        code = 0
    except Exception as error:
        result = {"status": "failed", "error": f"{type(error).__name__}:{error}"}
        code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
