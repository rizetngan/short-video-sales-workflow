"""Strict v2.1 contract for environment-onboarding plans and reports."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit, urlunsplit
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import environment_operation_contract as operation_contract  # noqa: E402
SCHEMA_VERSION = "2.1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
ATTEMPT_ID = re.compile(r"^[0-9a-f]{32}$")
UTC_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$")
SENSITIVE_TEXT = re.compile( r"(?i)(?:authorization\s*:\s*bearer|(?:api[_-]?key|token|password|passwd|secret)\s*[=:]\s*\S+|" r"https?://[^/\s:@]+:[^@\s/]+@|sk-[A-Za-z0-9_-]{16,})" )
PLAN_HASH_FILES = ( "项目接入指令.txt", "workflow_spec.json", "docs/environment-deployment.schema.json", "docs/environment-onboarding-plan.schema.json", "requirements-core.txt", "requirements-sensevoice.txt", "requirements-sensevoice-gpu.txt",
    "requirements-sensevoice-cpu.txt", "requirements-bgm-gpu.txt", "requirements-bgm-cpu.txt", "requirements-core.lock.txt", "requirements-sensevoice-gpu.lock.txt",
    "requirements-sensevoice-cpu.lock.txt", "requirements-bgm-gpu.lock.txt", "requirements-bgm-cpu.lock.txt", "scripts/bootstrap_env.ps1", "scripts/doctor.ps1",
    "scripts/start_sensevoice.ps1", "scripts/probe_python_environment.py", "scripts/probe_sensevoice_api.py", "scripts/probe_gradio_client.py",
    "scripts/run_sensevoice_service.py", "scripts/warm_sensevoice_models.py", "scripts/write_environment_report.py", "scripts/environment_report_contract.py", "scripts/environment_operation_contract.py",
    "scripts/environment_onboarding_gate.py", "scripts/environment_onboarding_plan.py", "scripts/environment_onboarding_release.py", "scripts/run_tests_json.py", "scripts/run_workflow.py", "scripts/ensure_bridge_srts.py", "scripts/sensevoice_url.py", "scripts/transcribe_sensevoice_api.py", "scripts/write_environment_emergency.ps1", "scripts/verify_sensevoice_wheelhouse.py", "scripts/validate_environment_plan_context.py", )
TESTS_MANIFEST_KEY = "tests/**"
SENSEVOICE_MANIFEST_KEY = "sensevoice-source/**"
WHEELHOUSE_MANIFEST_KEY = "wheelhouse/sensevoice-cp311-win_amd64/**"
REQUIRED_PASSED_STEPS = { "read_only_baseline", "plan_hash_recheck", "environment_resolution", "sensevoice_api_contract", "strict_doctor", "controller_doctor", "unit_tests", }
REQUIRED_DOCTOR_CHECKS = { "project_root", "workflow_contract", "sensevoice_profile_mode", "host_platform", "disk_space",
    "controller_environment", "sensevoice_source", "sensevoice_environment", "sensevoice_local_service_smoke", "sensevoice_api_contract", "gradio_client_handshake",
    "ffmpeg_encoders", "ffprobe", "project_root_write", "sensevoice_root_write", "bgm_gpu", "bgm_cpu", "bgm_ready", }
class InvalidLauncherError(ValueError):
    """Raised when the helper is not running from an approved stable base Python."""
def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
def same_path(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is right
    return os.path.normcase(str(Path(str(left)).resolve())) == os.path.normcase(str(Path(str(right)).resolve()))
def child_of(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False
def allow_only_keys(value: Any, allowed: set[str], label: str) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    unknown = sorted(str(key) for key in set(value) - allowed)
    if unknown:
        raise ValueError(f"{label} contains unknown keys: {','.join(unknown)}")
def require_keys(value: Any, keys: set[str] | tuple[str, ...], label: str) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    missing = sorted(set(keys) - set(value))
    if missing:
        raise ValueError(f"{label} missing keys: {','.join(missing)}")
def parse_utc(value: Any, label: str) -> datetime:
    text = str(value)
    if not UTC_TIMESTAMP.fullmatch(text):
        raise ValueError(f"{label} must be RFC3339 UTC with a trailing Z")
    parsed = datetime.fromisoformat(text[:-1] + "+00:00")
    if parsed.tzinfo != timezone.utc:
        raise ValueError(f"{label} must be UTC")
    return parsed
def normalize_architecture(value: str) -> str:
    return { "amd64": "X64", "x86_64": "X64", "arm64": "Arm64", "aarch64": "Arm64", "x86": "X86", "i386": "X86", }.get(value.strip().casefold(), value.strip())
def current_host_identity() -> dict[str, str]:
    raw_arch = os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine() or "unknown"
    return { "computer_name": (os.environ.get("COMPUTERNAME") or platform.node()).strip(), "os": (os.environ.get("OS") or platform.system()).strip(), "architecture": normalize_architecture(raw_arch), }
def host_fingerprint(host: dict[str, Any]) -> str:
    identity = { "computer_name": str(host["computer_name"]).strip().casefold(), "os": str(host["os"]).strip().casefold(), "architecture": str(host["architecture"]).strip().casefold(), }
    if not all(identity.values()):
        raise ValueError("host identity fields must be non-empty")
    return hashlib.sha256(canonical_bytes(identity)).hexdigest()
def per_host_latest_path(repo_root: Path, fingerprint: str) -> Path:
    if not SHA256.fullmatch(str(fingerprint)):
        raise ValueError("host fingerprint must be lowercase SHA-256")
    return repo_root / "日志" / "environment-deployment" / f"{fingerprint}.json"
def validate_attempt_id(value: Any) -> str:
    text = str(value)
    if not ATTEMPT_ID.fullmatch(text):
        raise ValueError("attempt_id must be 32 lowercase hexadecimal characters")
    return text
def validate_launcher(repo_root: Path) -> dict[str, Any]:
    executable = Path(sys.executable).resolve()
    base_raw = getattr(sys, "_base_executable", None) or sys.executable
    base = Path(base_raw).resolve()
    portable_root = (repo_root / "portable").resolve()
    portable_base = (portable_root / "python311" / "python.exe").resolve()
    portable_env = child_of(executable, portable_root / "env-seeds") or child_of(executable, portable_root / "runtime")
    portable_launcher = portable_env and same_path(base, portable_base) and portable_base.is_file()
    reasons: list[str] = []
    system_name = platform.system()
    architecture = normalize_architecture(os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine())
    if os.name != "nt" or system_name.casefold() != "windows":
        reasons.append("host_os_must_be_windows")
    if architecture != "X64":
        reasons.append("host_architecture_must_be_x64")
    if sys.version_info[:2] != (3, 11):
        reasons.append("python_must_be_3_11")
    if not same_path(sys.prefix, sys.base_prefix) and not portable_launcher:
        reasons.append("python_must_be_stable_base_not_venv")
    if not base.is_file():
        reasons.append("base_executable_missing")
    if not same_path(executable, base) and not portable_launcher:
        reasons.append("executable_does_not_match_base_executable")
    if reasons:
        raise InvalidLauncherError(";".join(sorted(set(reasons))))
    return { "executable": str(executable), "base_executable": str(base), "python_version": platform.python_version(), "os": "Windows", "architecture": architecture, "stable_base": True, }
def tree_manifest_sha256(tree_root: Path, *, relative_prefix: str, source_only: bool = False) -> str:
    if not tree_root.is_dir():
        raise ValueError(f"manifest directory is missing: {tree_root}")
    entries: list[dict[str, str]] = []
    excluded = {"__pycache__", ".git", ".cache", "models", "model", "logs", "outputs"}
    source_suffixes = {".py", ".txt", ".toml", ".json", ".yaml", ".yml"}
    for path in sorted(tree_root.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if not path.is_file() or path.suffix in {".pyc", ".pyo"}:
            continue
        relative = path.relative_to(tree_root)
        if any(part.casefold() in excluded or part.casefold().startswith(".venv") for part in relative.parts):
            continue
        if source_only and path.name != "app.py" and path.suffix.casefold() not in source_suffixes:
            continue
        if path.is_symlink() or not child_of(path.resolve(), tree_root.resolve()):
            raise ValueError(f"manifest contains unsafe path: {path}")
        entries.append({"path": f"{relative_prefix}/{relative.as_posix()}", "sha256": str(sha256_file(path))})
    if not entries:
        raise ValueError(f"manifest is empty: {tree_root}")
    return hashlib.sha256(canonical_bytes(entries)).hexdigest()
def build_plan_hashes(repo_root: Path, sensevoice_root: Path | None = None) -> dict[str, str]:
    repo_root = repo_root.resolve(strict=True)
    hashes: dict[str, str] = {}
    for relative in PLAN_HASH_FILES:
        digest = sha256_file(repo_root / relative)
        if digest is None:
            raise ValueError(f"required plan file is missing: {relative}")
        hashes[relative] = digest
    hashes[TESTS_MANIFEST_KEY] = tree_manifest_sha256(repo_root / "tests", relative_prefix="tests")
    hashes[WHEELHOUSE_MANIFEST_KEY] = tree_manifest_sha256(
        repo_root / "wheelhouse" / "sensevoice-cp311-win_amd64",
        relative_prefix="wheelhouse/sensevoice-cp311-win_amd64",
    )
    if sensevoice_root is not None:
        root = sensevoice_root.resolve(strict=True)
        if not (root / "app.py").is_file():
            raise ValueError(f"SenseVoice source manifest requires app.py: {root}")
        hashes[SENSEVOICE_MANIFEST_KEY] = tree_manifest_sha256(root, relative_prefix="sensevoice-source", source_only=True)
    return hashes
def load_workflow_spec(repo_root: Path) -> dict[str, Any]:
    try:
        value = json.loads((repo_root / "workflow_spec.json").read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot load workflow_spec.json: {error}") from error
    if not isinstance(value, dict):
        raise ValueError("workflow_spec.json must contain an object")
    return value
def normalize_sensevoice_url(value: Any) -> str:
    raw = str(value).strip().rstrip("/")
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("sensevoice.api_url must be a credential-free absolute HTTP(S) base URL")
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("sensevoice.api_url contains an invalid port") from error
    if any(unquote(segment) in {".", ".."} for segment in parsed.path.split("/")):
        raise ValueError("sensevoice.api_url contains a dot path segment")
    host = parsed.hostname.lower()
    host = f"[{host}]" if ":" in host else host
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    authority = host if port in {None, default_port} else f"{host}:{port}"
    return urlunsplit((parsed.scheme.lower(), authority, parsed.path.rstrip("/"), "", ""))
def is_loopback_url(value: Any) -> bool:
    host = urlsplit(normalize_sensevoice_url(value)).hostname or ""
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
def normalize_plan_hashes(value: Any, repo_root: Path) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("plan_hashes must be an object")
    normalized: dict[str, str] = {}
    for supplied_name, digest in value.items():
        name = str(supplied_name)
        if name.replace("\\", "/") in {TESTS_MANIFEST_KEY, SENSEVOICE_MANIFEST_KEY}:
            relative = name.replace("\\", "/")
        else:
            path = Path(name)
            if path.is_absolute():
                try:
                    relative = path.resolve().relative_to(repo_root).as_posix()
                except ValueError as error:
                    raise ValueError(f"plan hash path is outside repo_root: {name}") from error
            else:
                relative = Path(name.replace("\\", "/")).as_posix()
        if relative in normalized:
            raise ValueError(f"duplicate normalized plan hash key: {relative}")
        if not SHA256.fullmatch(str(digest)):
            raise ValueError(f"invalid plan hash for {name}")
        normalized[relative] = str(digest)
    return normalized
def _profile_contract( profile: str, sensevoice_root: Path | None, sensevoice_url: str, sensevoice_mode: str ) -> tuple[Path | None, str]:
    if profile == "local":
        if sensevoice_root is None:
            raise ValueError("local plan context requires --sensevoice-root")
        resolved_sense = sensevoice_root.resolve(strict=True)
        if sensevoice_mode not in {"Gpu", "Cpu"}:
            raise ValueError("local plan context requires Gpu or Cpu mode")
    elif profile == "remote":
        if sensevoice_root is not None:
            raise ValueError("remote plan context forbids --sensevoice-root")
        if sensevoice_mode != "not_applicable":
            raise ValueError("remote plan context requires not_applicable mode")
        resolved_sense = None
    else:
        raise ValueError("--sensevoice-profile must be local or remote")
    canonical_url = normalize_sensevoice_url(sensevoice_url)
    if canonical_url != sensevoice_url:
        raise ValueError("plan context SenseVoice URL must already be canonical")
    if profile == "local" and not is_loopback_url(canonical_url):
        raise ValueError("local plan context requires a loopback SenseVoice URL")
    return resolved_sense, canonical_url
def _build_plan_context( repo_root: Path, profile: str, sensevoice_root: Path | None, sensevoice_url: str, sensevoice_mode: str, attempt_id: str, launcher_path: str, identity: dict[str, str] | None = None, ) -> dict[str, Any]:
    attempt_id = validate_attempt_id(attempt_id)
    resolved_repo = repo_root.resolve(strict=True)
    resolved_sense, canonical_url = _profile_contract( profile, sensevoice_root, sensevoice_url, sensevoice_mode )
    identity = identity or current_host_identity()
    fingerprint = host_fingerprint(identity)
    plan_hashes = build_plan_hashes(resolved_repo, resolved_sense)
    spec = load_workflow_spec(resolved_repo)
    latest = per_host_latest_path(resolved_repo, fingerprint)
    history = resolved_repo / "日志" / "environment_deployment.jsonl"
    sense_template = { "profile": profile, "root": str(resolved_sense) if resolved_sense else None, "api_url": canonical_url, "requested_mode": sensevoice_mode,
        "local_runtime_ready": False, "local_runtime_mode": "unknown" if profile == "local" else "not_applicable", "service_mode": "unknown" if profile == "local" else "remote",
        "service_origin": "unknown" if profile == "local" else "remote", "api_contract_sha256": None, "process_id": None, }
    resources = { "disk_drives": [], "write_probe": { "repo_root": "not_run", "sensevoice_root": "not_run" if profile == "local" else "not_applicable", },
        "network_required": False, "network_result": "not_checked", "network_evidence": [], "dependency_source": "reused_only", "gpu": {
            "required": False, "result": "not_checked", "nvidia_smi": "not_checked", "device": None, "driver_version": None, }, }
    staging = { "schema_version": SCHEMA_VERSION, "attempt_id": attempt_id, "deployment_profile": "environment-onboarding", "status": "blocked",
        "started_at_utc": "", "completed_at_utc": "", "repo_root": str(resolved_repo), "launcher": launcher_path, "workflow": { "version": spec.get("workflow_version"),
            "spec_sha256": plan_hashes["workflow_spec.json"], "access_instruction_sha256": plan_hashes["项目接入指令.txt"], },
        "host": {**identity, "powershell_version": "", "fingerprint_sha256": fingerprint}, "sensevoice": sense_template, "resources": resources, "plan_hashes": plan_hashes,
        "steps": [], "environments": { "controller": None, "sensevoice": None, "bgm_gpu": None, "bgm_cpu": None, "selected_bgm": None, },
        "operations": {"bootstrap": None, "sensevoice_start": None}, "doctor": {"overall": "not_run", "exit_code": None, "result": None},
        "tests": {"passed": 0, "failed": 0, "skipped": 0, "exit_code": None}, "failure": None, "next_action": "", }
    context: dict[str, Any] = { "schema_version": SCHEMA_VERSION, "context_status": "generated", "attempt_id": attempt_id, "repo_root": str(resolved_repo),
        "sensevoice_profile": profile, "sensevoice_root": str(resolved_sense) if resolved_sense else None, "sensevoice_url": canonical_url, "sensevoice_mode": sensevoice_mode,
        "workflow_version": spec.get("workflow_version"), "python_launcher": launcher_path, "plan_hashes": plan_hashes, "host_fingerprint_inputs": identity,
        "host_fingerprint_sha256": fingerprint, "per_host_latest": str(latest), "history": str(history), "required_step_names": sorted(REQUIRED_PASSED_STEPS), "staging_template": staging, }
    context_hash = hashlib.sha256(canonical_bytes(context)).hexdigest()
    context["plan_context_sha256"] = context_hash
    staging["plan_context_sha256"] = context_hash
    return context
def emit_plan_context( repo_root: Path, profile: str, sensevoice_root: Path | None, sensevoice_url: str, sensevoice_mode: str, attempt_id: str, *,
    launcher_probe: Callable[[Path], dict[str, Any]] = validate_launcher, ) -> dict[str, Any]:
    evidence = launcher_probe(repo_root)
    require_keys( evidence, {"executable", "base_executable", "python_version", "os", "architecture", "stable_base"}, "launcher evidence", )
    if evidence.get("stable_base") is not True:
        raise InvalidLauncherError("launcher evidence is not a stable base")
    return _build_plan_context( repo_root, profile, sensevoice_root, sensevoice_url, sensevoice_mode, attempt_id, str(Path(str(evidence["executable"])).resolve()), )
def validate_sensevoice(report: dict[str, Any], passed: bool) -> None:
    sense = report["sensevoice"]
    keys = { "profile", "root", "api_url", "requested_mode", "local_runtime_ready", "local_runtime_mode", "service_mode", "service_origin", "api_contract_sha256", "process_id", }
    allow_only_keys(sense, keys, "sensevoice")
    require_keys(sense, keys, "sensevoice")
    profile = sense["profile"]
    if profile not in {"local", "remote"}:
        raise ValueError("sensevoice.profile must be local or remote")
    if sense["api_url"] != normalize_sensevoice_url(sense["api_url"]):
        raise ValueError("sensevoice.api_url must already be canonical")
    if sense["api_contract_sha256"] is not None and not SHA256.fullmatch(str(sense["api_contract_sha256"])):
        raise ValueError("sensevoice.api_contract_sha256 must be null or lowercase SHA-256")
    if sense["process_id"] is not None and (type(sense["process_id"]) is not int or sense["process_id"] <= 0):
        raise ValueError("sensevoice.process_id must be null or a positive integer")
    if profile == "remote":
        exact = { "root": None, "requested_mode": "not_applicable", "local_runtime_ready": False, "local_runtime_mode": "not_applicable", "service_mode": "remote", "service_origin": "remote", "process_id": None, }
        if any(sense[key] != value for key, value in exact.items()):
            raise ValueError("remote profile fields are inconsistent")
    else:
        if not is_loopback_url(sense["api_url"]):
            raise ValueError("local profile requires a loopback SenseVoice URL")
        if sense["requested_mode"] not in {"Gpu", "Cpu"} or not isinstance(sense["root"], str) or not Path(sense["root"]).is_absolute():
            raise ValueError("local profile fields are invalid")
        if passed:
            mode = sense["requested_mode"].lower()
            if sense["local_runtime_ready"] is not True or sense["local_runtime_mode"] != mode:
                raise ValueError("passed local profile requires its requested runtime mode")
            if sense["service_origin"] not in {"preexisting", "started_by_attempt"}:
                raise ValueError("passed local profile requires a ready service origin")
            if sense["service_origin"] == "started_by_attempt" and ( sense["service_mode"] != mode or sense["process_id"] is None ):
                raise ValueError("started local service must match runtime mode and include PID")
def valid_environment_name(name: str, prefix: str) -> bool:
    return name.casefold() in {prefix.casefold(), f"{prefix}-v3_2".casefold()} or re.fullmatch( re.escape(prefix) + r"-recovery-\d{8}T\d{6}Z(?:-\d+)?", name, re.IGNORECASE ) is not None
def _validate_lock(lock: Any, lock_path: Path, label: str) -> None:
    keys = { "path", "sha256", "required_count", "hashed_requirements", "hash_count", "all_requirements_hashed", "included_files", "mismatches", }
    allow_only_keys(lock, keys, label)
    require_keys(lock, keys, label)
    if not same_path(lock["path"], lock_path) or lock["sha256"] != sha256_file(lock_path):
        raise ValueError(f"{label} path/hash is invalid")
    integers = (lock["required_count"], lock["hashed_requirements"], lock["hash_count"])
    if any(type(item) is not int or item < 0 for item in integers):
        raise ValueError(f"{label} counts are invalid")
    if ( lock["required_count"] < 1 or lock["hashed_requirements"] != lock["required_count"] or lock["hash_count"] < lock["hashed_requirements"] or lock["all_requirements_hashed"] is not True or lock["mismatches"] != [] ):
        raise ValueError(f"{label} does not prove a complete hashed lock")
    if not isinstance(lock["included_files"], list):
        raise ValueError(f"{label}.included_files must be an array")
    include_keys = { "path", "sha256", "required_count", "hashed_requirements", "hash_count", "all_requirements_hashed", }
    for index, item in enumerate(lock["included_files"]):
        allow_only_keys(item, include_keys, f"{label}.included_files[{index}]")
        require_keys(item, include_keys, f"{label}.included_files[{index}]")
        if not Path(str(item["path"])).is_absolute() or not SHA256.fullmatch(str(item["sha256"])):
            raise ValueError(f"{label}.included_files[{index}] identity is invalid")
        if ( type(item["required_count"]) is not int or item["required_count"] < 1 or item["hashed_requirements"] != item["required_count"]
            or type(item["hash_count"]) is not int or item["hash_count"] < item["hashed_requirements"] or item["all_requirements_hashed"] is not True ):
            raise ValueError(f"{label}.included_files[{index}] is not fully hashed")
def validate_probe( entry: Any, kind: str, environment_root: Path, prefix: str, spec: dict[str, Any], repo_root: Path, requested_mode: str | None = None, ) -> tuple[str, dict[str, Any]]:
    allow_only_keys(entry, {"path", "python", "probe", "action"}, f"environments.{kind}")
    require_keys(entry, {"path", "python", "probe", "action"}, f"environments.{kind}")
    actions = {"reused_ready", "create", "create_recovery", "reused_and_warmed_model"}
    if entry["action"] not in actions:
        raise ValueError(f"environments.{kind}.action is invalid")
    python = Path(str(entry["python"]))
    if not python.is_absolute() or python.name.casefold() != "python.exe" or not python.is_file():
        raise ValueError(f"environments.{kind}.python must be an existing absolute python.exe")
    resolved = python.resolve()
    environment = resolved.parent.parent
    if not same_path(entry["path"], environment):
        raise ValueError(f"environments.{kind}.path does not match its python executable")
    if not same_path(environment.parent, environment_root) or not valid_environment_name(environment.name, prefix):
        raise ValueError(f"environments.{kind}.python is outside its allowed environment root")
    probe = entry["probe"]
    common = { "schema_version", "status", "kind", "python_executable", "python_version", "pip_version", "pip_check_exit_code", "pip_check_output", "read_only", "packages", "lock", "errors", }
    extras = { "controller": {"imports"}, "sensevoice": { "missing_modules", "imports", "requested_mode", "actual_mode", "cuda_available",
            "torch_cuda", "deferred_checks", "app_path", "model_ready", "models", }, "bgm-gpu": { "providers", "cuda_available", "torch_cuda", "model_cache", "model_ready",
            "model_load_requested", "model_loaded", "model_bytes", "model_sha256", "expected_model_bytes", "expected_model_sha256", "deferred_checks", }, "bgm-cpu": {
            "providers", "cuda_available", "torch_cuda", "model_cache", "model_ready", "model_load_requested", "model_loaded", "model_bytes", "model_sha256", "expected_model_bytes", "expected_model_sha256", "deferred_checks", }, }
    allow_only_keys(probe, common | extras[kind], f"environments.{kind}.probe")
    require_keys(probe, common, f"environments.{kind}.probe")
    if ( probe["schema_version"] != "1.0" or probe["status"] != "passed" or probe["kind"] != kind or not same_path(probe["python_executable"], resolved)
        or not re.fullmatch(r"3\.11\.\d+(?:[^\s]*)?", str(probe["python_version"])) or probe["pip_version"] != spec["environment"]["pip_version"]
        or probe["pip_check_exit_code"] != 0 or probe["read_only"] is not False or str(probe["pip_check_output"]).strip() != "No broken requirements found." or probe["errors"] != [] ):
        raise ValueError(f"environments.{kind} probe identity/runtime is invalid")
    lock_names = { "controller": "requirements-core.lock.txt", "bgm-gpu": "requirements-bgm-gpu.lock.txt", "bgm-cpu": "requirements-bgm-cpu.lock.txt", }
    lock_name = lock_names.get(kind, f"requirements-sensevoice-{str(requested_mode).lower()}.lock.txt")
    _validate_lock(probe["lock"], (repo_root / lock_name).resolve(), f"environments.{kind}.probe.lock")
    expected_key = { "controller": "core_packages", "sensevoice": "sensevoice", "bgm-gpu": "bgm_gpu", "bgm-cpu": "bgm_cpu", }[kind]
    expected = spec["environment"][expected_key]
    if kind == "sensevoice":
        expected = expected["packages"]
    if not isinstance(probe["packages"], dict) or set(probe["packages"]) != set(expected):
        raise ValueError(f"environments.{kind} package set mismatch")
    for name, version in expected.items():
        actual = probe["packages"].get(name)
        if actual != version and not ( kind == "sensevoice" and name in {"torch", "torchaudio"} and str(actual).startswith(version) ):
            raise ValueError(f"environments.{kind} package version mismatch: {name}")
    if kind == "controller":
        allow_only_keys(probe.get("imports"), {"docx", "gradio_client"}, "controller probe imports")
        if any(probe["imports"].get(name) != "passed" for name in ("docx", "gradio_client")):
            raise ValueError("controller probe imports are incomplete")
    elif kind == "sensevoice":
        if ( probe.get("model_ready") is not True or probe.get("missing_modules") != [] or probe.get("requested_mode") != requested_mode
            or probe.get("actual_mode") != str(requested_mode).lower() or probe.get("deferred_checks") != [] ):
            raise ValueError("SenseVoice probe mode/modules/models are incomplete")
        models = probe.get("models")
        contracts = spec["environment"]["sensevoice"]["models"]
        if not isinstance(models, dict) or set(models) != set(contracts):
            raise ValueError("SenseVoice probe model set mismatch")
        for model_id, detail in models.items():
            contract = contracts[model_id]
            marker = Path(str(detail.get("path"))) / contract["marker"]
            if ( detail.get("ready") is not True or detail.get("actual_bytes") != contract["bytes"] or detail.get("actual_sha256") != contract["sha256"] or not marker.is_file()
                or marker.stat().st_size != contract["bytes"] or sha256_file(marker) != contract["sha256"] ):
                raise ValueError(f"SenseVoice model content evidence mismatch: {model_id}")
        if requested_mode == "Gpu" and probe.get("cuda_available") is not True:
            raise ValueError("SenseVoice GPU probe lacks CUDA")
    else:
        provider = "CUDAExecutionProvider" if kind == "bgm-gpu" else "CPUExecutionProvider"
        if probe.get("model_ready") is not True or provider not in probe.get("providers", []):
            raise ValueError(f"{kind} probe provider/model is incomplete")
        if kind == "bgm-gpu" and probe.get("cuda_available") is not True:
            raise ValueError("BGM GPU probe lacks CUDA")
    return str(resolved), probe
def validate_environment_shapes(environments: Any) -> None:
    keys = {"controller", "sensevoice", "bgm_gpu", "bgm_cpu", "selected_bgm"}
    allow_only_keys(environments, keys, "environments")
    for field in keys - {"selected_bgm"}:
        entry = environments.get(field)
        if entry is not None:
            allow_only_keys(entry, {"path", "python", "probe", "action"}, f"environments.{field}")
def validate_passed_environments( report: dict[str, Any], repo_root: Path, spec: dict[str, Any] ) -> dict[str, Any]:
    environments = report["environments"]
    require_keys(environments, {"controller", "sensevoice", "bgm_gpu", "bgm_cpu", "selected_bgm"}, "environments")
    controller, controller_probe = validate_probe( environments["controller"], "controller", repo_root, ".venv-controller", spec, repo_root )
    sense_path = None
    sense_probe = None
    sense = report["sensevoice"]
    if sense["profile"] == "local":
        sense_root = Path(sense["root"]).resolve(strict=True)
        sense_path, sense_probe = validate_probe( environments["sensevoice"], "sensevoice", sense_root, ".venv-sensevoice", spec, repo_root, sense["requested_mode"], )
    elif environments["sensevoice"] is not None:
        raise ValueError("remote profile cannot report a local SenseVoice environment")
    bgm_paths: dict[str, str | None] = {"gpu": None, "cpu": None}
    bgm_probes: dict[str, dict[str, Any] | None] = {"gpu": None, "cpu": None}
    for mode, kind, prefix in (("gpu", "bgm-gpu", ".venv-bgm-gpu"), ("cpu", "bgm-cpu", ".venv-bgm")):
        entry = environments[f"bgm_{mode}"]
        if entry is not None:
            bgm_paths[mode], bgm_probes[mode] = validate_probe( entry, kind, repo_root, prefix, spec, repo_root )
    selected = environments["selected_bgm"]
    if selected not in {"gpu", "cpu"} or bgm_paths[selected] is None:
        raise ValueError("passed report requires one selected ready BGM environment")
    if bgm_paths["gpu"] is not None and selected != "gpu":
        raise ValueError("ready BGM GPU must be selected")
    return { "controller": controller, "controller_probe": controller_probe, "sensevoice": sense_path, "sensevoice_probe": sense_probe,
        "bgm_gpu": bgm_paths["gpu"], "bgm_gpu_probe": bgm_probes["gpu"], "bgm_cpu": bgm_paths["cpu"], "bgm_cpu_probe": bgm_probes["cpu"], "bgm": bgm_paths[selected], "selected_bgm": selected, }
def _canonical_drive(path_value: Any) -> str:
    path = Path(str(path_value))
    if not path.is_absolute():
        raise ValueError(f"disk evidence path must be absolute: {path_value}")
    anchor = path.resolve().anchor
    if not anchor:
        raise ValueError(f"cannot determine drive for path: {path_value}")
    return os.path.normcase(str(Path(anchor)))
def _resource_expectations( report: dict[str, Any], spec: dict[str, Any] ) -> dict[str, dict[str, set[str]]]:
    expected: dict[str, dict[str, set[str]]] = {}
    def add(path: Any, purpose: str, requirement: str | None = None) -> None:
        resolved = str(Path(str(path)).resolve())
        drive = _canonical_drive(resolved)
        bucket = expected.setdefault(drive, {"paths": set(), "purposes": set(), "requirements": set()})
        bucket["paths"].add(resolved)
        bucket["purposes"].add(purpose)
        if requirement:
            bucket["requirements"].add(requirement)
    add(report["repo_root"], "project_root")
    environments = report["environments"]
    mapping = { "controller": ("controller_environment", "controller_create"), "sensevoice": ("sensevoice_environment", "sensevoice_create"),
        "bgm_gpu": ("bgm_gpu_environment", "bgm_gpu_create"), "bgm_cpu": ("bgm_cpu_environment", "bgm_cpu_create"), }
    for field, (purpose, requirement) in mapping.items():
        entry = environments.get(field)
        if not isinstance(entry, dict):
            continue
        add(entry["path"], purpose, requirement if entry["action"] in {"create", "create_recovery"} else None)
    doctor_result = report.get("doctor", {}).get("result")
    if not isinstance(doctor_result, dict):
        doctor_result = {}
    sense = report["sensevoice"]
    if sense["profile"] == "local":
        add(sense["root"], "sensevoice_root")
        model_cache = doctor_result.get("modelscope_cache")
        if not model_cache:
            raise ValueError("local passed report requires doctor modelscope_cache")
        sense_entry = environments.get("sensevoice") or {}
        requirement = None
        if sense_entry.get("action") in {"create", "create_recovery", "reused_and_warmed_model"}:
            requirement = "sensevoice_model_cache"
        add(model_cache, "modelscope_cache", requirement)
    bgm_cache = doctor_result.get("bgm_model_cache")
    if not bgm_cache:
        selected = environments.get(f"bgm_{environments.get('selected_bgm')}") or {}
        bgm_cache = selected.get("probe", {}).get("model_cache")
    if not bgm_cache:
        raise ValueError("passed report requires a BGM model cache path")
    bgm_needs_model = any( isinstance(environments.get(field), dict) and environments[field]["action"] in {"create", "create_recovery", "reused_and_warmed_model"} for field in ("bgm_gpu", "bgm_cpu") )
    add(bgm_cache, "bgm_model_cache", "bgm_model_cache" if bgm_needs_model else None)
    return expected
def _validate_resource_shape(resources: Any) -> None:
    keys = { "disk_drives", "write_probe", "network_required", "network_result", "network_evidence", "dependency_source", "gpu", }
    allow_only_keys(resources, keys, "resources")
    require_keys(resources, keys, "resources")
    if not isinstance(resources["disk_drives"], list):
        raise ValueError("resources.disk_drives must be an array")
    drive_keys = { "drive", "free_before_gib", "free_after_gib", "required_gib", "reserve_gib", "requirement_keys", "purposes", "paths", "status", }
    seen: set[str] = set()
    for index, item in enumerate(resources["disk_drives"]):
        label = f"resources.disk_drives[{index}]"
        allow_only_keys(item, drive_keys, label)
        require_keys(item, drive_keys, label)
        drive = _canonical_drive(item["drive"])
        if drive in seen:
            raise ValueError("resources.disk_drives contains duplicate drives")
        seen.add(drive)
        if any(type(item[key]) not in {int, float} or item[key] < 0 for key in ( "free_before_gib", "free_after_gib", "required_gib", "reserve_gib" )):
            raise ValueError(f"{label} numeric values are invalid")
        if item["reserve_gib"] < 5 or item["status"] not in {"passed", "failed"} or any(not Path(str(path)).is_absolute() for path in item["paths"]):
            raise ValueError(f"{label} reserve/status/paths are invalid")
        allowed_requirements = {"controller_create", "sensevoice_create", "sensevoice_model_cache", "bgm_gpu_create", "bgm_cpu_create", "bgm_model_cache"}
        if not set(item["requirement_keys"]).issubset(allowed_requirements): raise ValueError(f"{label}.requirement_keys contains an unknown budget")
        for key in ("requirement_keys", "purposes", "paths"):
            if not isinstance(item[key], list) or item[key] != sorted(set(item[key]), key=str.casefold):
                raise ValueError(f"{label}.{key} must be a sorted unique array")
    allow_only_keys(resources["write_probe"], {"repo_root", "sensevoice_root"}, "resources.write_probe")
    require_keys(resources["write_probe"], {"repo_root", "sensevoice_root"}, "resources.write_probe")
    allow_only_keys(resources["gpu"], {"required", "result", "nvidia_smi", "device", "driver_version"}, "resources.gpu")
    require_keys(resources["gpu"], {"required", "result", "nvidia_smi", "device", "driver_version"}, "resources.gpu")
    if not isinstance(resources["network_evidence"], list):
        raise ValueError("resources.network_evidence must be an array")
    for index, item in enumerate(resources["network_evidence"]):
        allow_only_keys(item, {"name", "target", "status"}, f"resources.network_evidence[{index}]")
        require_keys(item, {"name", "target", "status"}, f"resources.network_evidence[{index}]")
def validate_passed_resources( report: dict[str, Any], spec: dict[str, Any], env: dict[str, Any] ) -> dict[str, dict[str, Any]]:
    resources = report["resources"]
    _validate_resource_shape(resources)
    expected = _resource_expectations(report, spec)
    records: dict[str, dict[str, Any]] = { _canonical_drive(item["drive"]): item for item in resources["disk_drives"] }
    if set(records) != set(expected):
        raise ValueError("resources.disk_drives does not cover the exact environment/cache drive set")
    reserve = float(spec["environment"]["minimum_free_disk_gib"])
    budgets = spec["environment"]["disk_requirements_gib"]
    for drive, contract in expected.items():
        item = records[drive]
        expected_keys = sorted(contract["requirements"], key=str.casefold)
        expected_purposes = sorted(contract["purposes"], key=str.casefold)
        expected_paths = sorted(contract["paths"], key=str.casefold)
        required = reserve + sum(float(budgets[key]) for key in expected_keys)
        if ( item["requirement_keys"] != expected_keys or item["purposes"] != expected_purposes or item["paths"] != expected_paths or float(item["reserve_gib"]) != reserve
            or float(item["required_gib"]) != required or item["free_before_gib"] < required or item["free_after_gib"] < reserve or item["status"] != "passed" ):
            raise ValueError(f"disk evidence/budget mismatch for drive {drive}")
    write = resources["write_probe"]
    expected_write = { "repo_root": "passed", "sensevoice_root": "passed" if report["sensevoice"]["profile"] == "local" else "not_applicable", }
    if write != expected_write:
        raise ValueError("passed write probes are inconsistent with profile")
    if type(resources["network_required"]) is not bool:
        raise ValueError("resources.network_required must be boolean")
    expected_network = "passed" if resources["network_required"] else "not_required"
    if resources["network_result"] != expected_network:
        raise ValueError("network result does not match network_required")
    deployment_writes = any(item["requirement_keys"] for item in records.values())
    expected_source = "network" if resources["network_required"] else ( "offline_cache" if deployment_writes else "reused_only" )
    if resources["dependency_source"] != expected_source:
        raise ValueError("dependency_source conflicts with deployment actions/network")
    evidence = resources["network_evidence"]
    if bool(evidence) != resources["network_required"] or any(item.get("status") != "passed" for item in evidence):
        raise ValueError("network_evidence conflicts with network_required")
    for item in evidence:
        normalize_sensevoice_url(item["target"])
    gpu = resources["gpu"]
    required_gpu = report["sensevoice"]["requested_mode"] == "Gpu" or env["selected_bgm"] == "gpu"
    if gpu.get("required") is not required_gpu:
        raise ValueError("GPU resource requirement is inconsistent with selected modes")
    if required_gpu:
        if gpu.get("result") != "passed" or gpu.get("nvidia_smi") != "passed" or not gpu.get("device") or not gpu.get("driver_version"):
            raise ValueError("passed GPU plan requires complete nvidia-smi evidence")
    elif gpu != { "required": False, "result": "not_required", "nvidia_smi": "not_required", "device": None, "driver_version": None, }:
        raise ValueError("CPU-only report contains inconsistent GPU evidence")
    return records
def verify_current_disk_reserves(report: dict[str, Any]) -> None:
    for item in report["resources"]["disk_drives"]:
        drive = str(Path(str(item["drive"])).resolve())
        try:
            current_gib = shutil.disk_usage(drive).free / (1024 ** 3)
        except OSError as error:
            raise ValueError(f"cannot recheck free disk for {drive}: {error}") from error
        if current_gib < float(item["reserve_gib"]):
            raise ValueError(f"current free disk is below reserve for {drive}")
def _validate_operations_shape(operations: Any, attempt_id: str) -> None:
    operation_contract.validate_operations_shape(operations, attempt_id)
def validate_operations( report: dict[str, Any], disk_records: dict[str, dict[str, Any]] ) -> None:
    operation_contract.validate_operations(report, disk_records)
def validate_doctor_shape(result: Any, label: str) -> None:
    keys = { "schema_version", "attempt_id", "timestamp_utc", "project_root", "environment_root",
        "workflow_version", "workflow_spec_sha256", "sensevoice_profile", "sensevoice_mode", "sensevoice_url", "modelscope_cache", "bgm_model_cache", "acceptance_mode",
        "acceptance_eligible", "requirements", "overall", "selected", "checks", "next_action", }
    allow_only_keys(result, keys, label)
    require_keys(result, keys, label)
    validate_attempt_id(result["attempt_id"])
    requirement_keys = {"require_sensevoice", "require_bgm", "bgm_mode", "no_write_probe", "allow_system_python"}
    allow_only_keys(result["requirements"], requirement_keys, f"{label}.requirements")
    require_keys(result["requirements"], requirement_keys, f"{label}.requirements")
    if result["requirements"]["bgm_mode"] not in {"Any", "Cpu", "Gpu", "Both"}:
        raise ValueError(f"{label}.requirements.bgm_mode is invalid")
    selected_keys = { "controller_python", "sensevoice_python", "bgm_gpu_python", "bgm_cpu_python", "bgm_python", "api_contract_sha256", }
    allow_only_keys(result["selected"], selected_keys, f"{label}.selected")
    require_keys(result["selected"], selected_keys, f"{label}.selected")
    if not isinstance(result["checks"], list):
        raise ValueError(f"{label}.checks must be an array")
    for index, check in enumerate(result["checks"]):
        allow_only_keys(check, {"name", "status", "detail"}, f"{label}.checks[{index}]")
        require_keys(check, {"name", "status", "detail"}, f"{label}.checks[{index}]")
def validate_doctor_detail_keys( by_name: dict[str, dict[str, Any]], spec: dict[str, Any], sense: dict[str, Any], *, strict: bool = True ) -> None:
    allowed: dict[str, set[str]] = { "workflow_contract": {"workflow_version", "schema_version", "workflow_spec_sha256"}, "sensevoice_profile_mode": {"profile", "mode", "rule"},
        "host_platform": {"os", "architecture", "powershell_version", "supported_architectures", "supported"}, "disk_space": {"drives"},
        "controller_environment": {"selected_python", "probe", "rejected_candidates", "system_python_allowed"},
        "sensevoice_environment": {"profile", "requested_mode", "selected_python", "probe", "rejected_candidates", "local_runtime_required"},
        "sensevoice_local_service_smoke": {"process_id", "port", "api_contract_sha256", "preload_model", "stopped_by_doctor"}, "sensevoice_api_contract": {
            "schema_version", "status", "error_code", "api_url", "api_name", "gradio_version", "contract_sha256", "expected_contract_sha256", "parameter_count", "return_count",
            "required_exports", "mismatches", "actual_contract", "error", "final_urls", }, "gradio_client_handshake": {"schema_version", "status", "api_url", "api_name", "parameter_count", "return_count"},
        "ffmpeg_encoders": {"executable", "required", "libx264", "aac"}, "bgm_gpu": {"reason", "selected_python", "probe", "rejected_candidates"},
        "bgm_cpu": {"reason", "selected_python", "probe", "rejected_candidates"}, "bgm_ready": {"gpu", "cpu", "requested_mode", "provisional", "selected_python", "model"}, }
    for name, keys in allowed.items():
        detail = by_name[name]["detail"]
        if isinstance(detail, dict):
            allow_only_keys(detail, keys, f"doctor check {name}.detail")
    if not strict:
        return
    handshake = by_name["gradio_client_handshake"]["detail"]
    contract = spec["environment"]["sensevoice"]["api_contract"]
    if ( not isinstance(handshake, dict) or handshake.get("status") != "passed" or handshake.get("api_url") != sense["api_url"]
        or handshake.get("api_name") != spec["environment"]["sensevoice"]["api_name"] or handshake.get("parameter_count") != len(contract["parameter_names"])
        or handshake.get("return_count") != len(contract["return_components"]) ):
        raise ValueError("gradio_client handshake evidence is incomplete")
def validate_doctor_disk_evidence( detail: Any, disk_records: dict[str, dict[str, Any]], value_key: str, minimum_gib: float, ) -> None:
    allow_only_keys(detail, {"drives"}, "doctor disk_space.detail")
    require_keys(detail, {"drives"}, "doctor disk_space.detail")
    if not isinstance(detail["drives"], list) or not detail["drives"]:
        raise ValueError("doctor disk_space.drives must be a non-empty array")
    actual: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(detail["drives"]):
        label = f"doctor disk_space.drives[{index}]"
        allow_only_keys(item, {"drive", "free_gib", "required_gib"}, label)
        require_keys(item, {"drive", "free_gib", "required_gib"}, label)
        drive = _canonical_drive(item["drive"])
        if drive in actual or type(item["free_gib"]) not in {int, float} or type(item["required_gib"]) not in {int, float}:
            raise ValueError("doctor disk_space contains duplicate/invalid drive evidence")
        actual[drive] = item
    if set(actual) != set(disk_records):
        raise ValueError("doctor disk drive set conflicts with environment/cache drives")
    for drive, item in actual.items():
        if float(item["required_gib"]) != float(minimum_gib) or float(item["free_gib"]) != float(disk_records[drive][value_key]):
            raise ValueError(f"doctor disk result conflicts with report drive {drive}")
def _doctor_checks(result: dict[str, Any], spec: dict[str, Any], sense: dict[str, Any], strict: bool) -> dict[str, dict[str, Any]]:
    checks: dict[str, dict[str, Any]] = {}
    for check in result["checks"]:
        if check["name"] in checks:
            raise ValueError(f"duplicate doctor check: {check['name']}")
        if check["status"] not in {"pass", "warn", "fail", "skip"}:
            raise ValueError(f"doctor check has invalid status: {check['name']}")
        checks[check["name"]] = check
    if set(checks) != REQUIRED_DOCTOR_CHECKS:
        raise ValueError("doctor check set is not exact")
    validate_doctor_detail_keys(checks, spec, sense, strict=strict)
    return checks
def validate_passed_steps( report: dict[str, Any], spec: dict[str, Any], started: datetime, completed: datetime, disk_records: dict[str, dict[str, Any]], ) -> None:
    steps = report["steps"]
    by_name = {step["name"]: step for step in steps}
    if len(by_name) != len(steps) or set(by_name) != REQUIRED_PASSED_STEPS:
        raise ValueError("passed report step set is not exact")
    baseline = by_name["read_only_baseline"]
    if baseline["status"] != "observed" or baseline["exit_code"] not in {1, 2} or not isinstance(baseline.get("result"), dict):
        raise ValueError("read_only_baseline must be observed with exit_code=1/2 and embedded result")
    result = baseline["result"]
    validate_doctor_shape(result, "steps.read_only_baseline.result")
    if result["attempt_id"] != report["attempt_id"]:
        raise ValueError("read_only_baseline AttemptId mismatch")
    final_requirements = report["doctor"]["result"]["requirements"]
    bgm_mode = final_requirements.get("bgm_mode")
    expected_requirements = { "require_sensevoice": True, "require_bgm": True, "bgm_mode": bgm_mode, "no_write_probe": True, "allow_system_python": False, }
    expected_overall = "fail" if baseline["exit_code"] == 1 else "warn"
    if ( result["overall"] != expected_overall or result["acceptance_mode"] != "read_only_baseline" or result["acceptance_eligible"] is not False or result["requirements"] != expected_requirements ):
        raise ValueError("read_only_baseline result is not provisional")
    final = report["doctor"]["result"]
    baseline_time = parse_utc(result["timestamp_utc"], "read_only_baseline.timestamp_utc")
    final_time = parse_utc(final["timestamp_utc"], "doctor.result.timestamp_utc")
    sense = report["sensevoice"]
    expected_mode = sense["requested_mode"] if sense["profile"] == "local" else "Any"
    if not ( started <= baseline_time <= final_time <= completed and same_path(result["project_root"], report["repo_root"])
        and same_path(result["environment_root"], report["repo_root"]) and result["workflow_spec_sha256"] == report["workflow"]["spec_sha256"]
        and result["sensevoice_profile"] == sense["profile"] and result["sensevoice_mode"] == expected_mode and result["sensevoice_url"] == sense["api_url"]
        and result["modelscope_cache"] == final["modelscope_cache"] and result["bgm_model_cache"] == final["bgm_model_cache"] ):
        raise ValueError("read_only_baseline is not bound to this attempt/profile/cache")
    checks = _doctor_checks(result, spec, sense, strict=False)
    derived = "fail" if any(item["status"] == "fail" for item in checks.values()) else ( "warn" if any(item["status"] == "warn" for item in checks.values()) else "pass" )
    if derived != result["overall"]:
        raise ValueError("read_only_baseline overall conflicts with checks")
    validate_doctor_disk_evidence(
        checks["disk_space"]["detail"], disk_records, "free_before_gib",
        float(spec["environment"]["minimum_free_disk_gib"]),
    )
    host = checks["host_platform"]["detail"]
    workflow = checks["workflow_contract"]["detail"]
    profile = checks["sensevoice_profile_mode"]["detail"]
    if ( not same_path(checks["project_root"]["detail"], report["repo_root"]) or any(str(host.get(key)) != str(report["host"][key]) for key in ("os", "architecture", "powershell_version"))
        or host.get("supported_architectures") != spec["environment"]["supported_architectures"] or host.get("supported") is not True or workflow.get("workflow_spec_sha256") != report["workflow"]["spec_sha256"]
        or profile.get("profile") != sense["profile"] or profile.get("mode") != expected_mode ):
        raise ValueError("read_only_baseline host/disk/profile/contract evidence mismatch")
    for name, step in by_name.items():
        if name == "read_only_baseline":
            continue
        if step["status"] != "passed" or step["exit_code"] != 0 or "result" in step:
            raise ValueError(f"formal step must be passed/exit0 without result: {name}")
def _expected_api_contract(spec: dict[str, Any]) -> tuple[dict[str, Any], str]:
    sense = spec["environment"]["sensevoice"]
    contract = sense["api_contract"]
    actual = { "gradio_version": contract["gradio_version"], "api_name": sense["api_name"], "parameter_names": contract["parameter_names"], "parameter_components": contract["parameter_components"],
        "required_parameters": contract["required_parameters"], "parameter_defaults": contract["parameter_defaults"], "language_choices": contract["language_choices"], "export_format_choices": contract["export_format_choices"],
        "required_exports_supported": sense["exports"], "return_components": contract["return_components"],
        "return_labels": contract["return_labels"], "return_python_types": contract["return_python_types"], "api_visibility": contract["api_visibility"], }
    return actual, hashlib.sha256(canonical_bytes(actual)).hexdigest()
def validate_passed_doctor( report: dict[str, Any], env: dict[str, Any], spec: dict[str, Any], started: datetime, completed: datetime, disk_records: dict[str, dict[str, Any]], ) -> None:
    doctor = report["doctor"]
    result = doctor["result"]
    validate_doctor_shape(result, "doctor.result")
    bgm_mode = result["requirements"].get("bgm_mode")
    expected_requirements = { "require_sensevoice": True, "require_bgm": True, "bgm_mode": bgm_mode, "no_write_probe": False, "allow_system_python": False, }
    if ( doctor["overall"] != "pass" or doctor["exit_code"] != 0 or result["overall"] != "pass" or result["next_action"] != "none" or result["attempt_id"] != report["attempt_id"]
        or result["acceptance_mode"] != "strict" or result["acceptance_eligible"] is not True or result["requirements"] != expected_requirements
        or bgm_mode not in {"Cpu", "Gpu", "Both"} ):
        raise ValueError("passed report requires one matching strict doctor pass")
    sense = report["sensevoice"]
    expected_mode = sense["requested_mode"] if sense["profile"] == "local" else "Any"
    if not ( same_path(result["project_root"], report["repo_root"]) and same_path(result["environment_root"], report["repo_root"])
        and result["workflow_version"] == report["workflow"]["version"] and result["workflow_spec_sha256"] == report["workflow"]["spec_sha256"]
        and result["sensevoice_profile"] == sense["profile"] and result["sensevoice_mode"] == expected_mode and result["sensevoice_url"] == sense["api_url"] ):
        raise ValueError("doctor result conflicts with report")
    doctor_time = parse_utc(result["timestamp_utc"], "doctor.result.timestamp_utc")
    if not started <= doctor_time <= completed:
        raise ValueError("doctor timestamp must fall within attempt interval")
    selected = result["selected"]
    if ((bgm_mode == "Gpu" and env["selected_bgm"] != "gpu")
        or (bgm_mode == "Cpu" and env["selected_bgm"] != "cpu")
        or (bgm_mode == "Both" and (env["selected_bgm"] != "gpu" or env["bgm_gpu"] is None or env["bgm_cpu"] is None))):
        raise ValueError("doctor BGM mode conflicts with selected environments")
    expected_selected = { "controller_python": env["controller"], "sensevoice_python": env["sensevoice"], "bgm_gpu_python": env["bgm_gpu"], "bgm_cpu_python": env["bgm_cpu"],
        "bgm_python": env["bgm"], "api_contract_sha256": sense["api_contract_sha256"], }
    for key, value in expected_selected.items():
        if (not same_path(selected[key], value)) if key.endswith("python") else (selected[key] != value):
            raise ValueError("doctor selected environments/API hash conflict with report")
    checks = _doctor_checks(result, spec, sense, strict=True)
    if any(item["status"] in {"warn", "fail"} for item in checks.values()):
        raise ValueError("strict doctor contains warn/fail")
    allowed_skips: set[str] = set()
    if sense["profile"] == "remote":
        allowed_skips |= {"sensevoice_source", "sensevoice_environment", "sensevoice_local_service_smoke", "sensevoice_root_write"}
    if env["bgm_gpu"] is None:
        allowed_skips.add("bgm_gpu")
    if env["bgm_cpu"] is None:
        allowed_skips.add("bgm_cpu")
    actual_skips = {name for name, item in checks.items() if item["status"] == "skip"}
    if actual_skips != allowed_skips or any(item["status"] != "pass" for name, item in checks.items() if name not in allowed_skips):
        raise ValueError("strict doctor contains unexpected skips")
    controller = checks["controller_environment"]["detail"]
    if ( controller.get("system_python_allowed") is not False or not same_path(controller.get("selected_python"), env["controller"]) or canonical_bytes(controller.get("probe")) != canonical_bytes(env["controller_probe"]) ):
        raise ValueError("doctor controller evidence conflicts with environments")
    for mode in ("gpu", "cpu"):
        if env[f"bgm_{mode}"] is None:
            continue
        detail = checks[f"bgm_{mode}"]["detail"]
        if ( not same_path(detail.get("selected_python"), env[f"bgm_{mode}"]) or canonical_bytes(detail.get("probe")) != canonical_bytes(env[f"bgm_{mode}_probe"]) ):
            raise ValueError(f"doctor BGM {mode} evidence conflicts")
    selected_probe = env[f"bgm_{env['selected_bgm']}_probe"]
    model = Path(str(selected_probe.get("model_cache"))) / spec["environment"]["bgm_model"]
    if ( selected_probe.get("model_load_requested") is not True or selected_probe.get("model_loaded") is not True
        or selected_probe.get("model_bytes") != spec["environment"]["bgm_model_bytes"] or selected_probe.get("model_sha256") != spec["environment"]["bgm_model_sha256"]
        or not model.is_file() or sha256_file(model) != spec["environment"]["bgm_model_sha256"] ):
        raise ValueError("selected BGM model was not content-verified and loaded")
    actual_api, expected_hash = _expected_api_contract(spec)
    api = checks["sensevoice_api_contract"]["detail"]
    if ( not isinstance(api, dict) or api.get("status") != "passed" or api.get("mismatches") != [] or api.get("actual_contract") != actual_api or api.get("contract_sha256") != expected_hash
        or api.get("expected_contract_sha256") != expected_hash or sense["api_contract_sha256"] != expected_hash or api.get("api_url") != sense["api_url"] ):
        raise ValueError("doctor API contract evidence is incomplete or inconsistent")
    validate_doctor_disk_evidence(
        checks["disk_space"]["detail"], disk_records, "free_after_gib",
        float(spec["environment"]["minimum_free_disk_gib"]),
    )
    if sense["profile"] == "local":
        detail = checks["sensevoice_environment"]["detail"]
        smoke = checks["sensevoice_local_service_smoke"]["detail"]
        if ( not same_path(detail.get("selected_python"), env["sensevoice"]) or canonical_bytes(detail.get("probe")) != canonical_bytes(env["sensevoice_probe"])
            or smoke.get("preload_model") is not True or smoke.get("api_contract_sha256") != sense["api_contract_sha256"] or smoke.get("stopped_by_doctor") is not True ):
            raise ValueError("local SenseVoice strict doctor evidence is incomplete")
def _validate_steps_shape(report: dict[str, Any]) -> None:
    if not isinstance(report["steps"], list) or not report["steps"]:
        raise ValueError("steps must contain at least one result")
    names: set[str] = set()
    for index, step in enumerate(report["steps"]):
        allowed = {"name", "status", "exit_code", "summary", "result"}
        allow_only_keys(step, allowed, f"steps[{index}]")
        require_keys(step, {"name", "status", "exit_code"}, f"steps[{index}]")
        if not isinstance(step["name"], str) or not step["name"].strip() or step["name"] in names:
            raise ValueError(f"steps[{index}] name is empty or duplicate")
        names.add(step["name"])
        if step["status"] not in {"passed", "failed", "blocked", "skipped", "not_run", "observed"}:
            raise ValueError(f"steps[{index}] has invalid status")
        if step["exit_code"] is not None and type(step["exit_code"]) is not int:
            raise ValueError(f"steps[{index}].exit_code must be integer or null")
        if "result" in step:
            if step["name"] != "read_only_baseline":
                raise ValueError("only read_only_baseline may embed a step result")
            validate_doctor_shape(step["result"], f"steps[{index}].result")
def _validate_tests(value: Any) -> None:
    keys = {"passed", "failed", "skipped", "exit_code"}
    allow_only_keys(value, keys, "tests")
    require_keys(value, keys, "tests")
    for key in ("passed", "failed", "skipped"):
        if type(value[key]) is not int or value[key] < 0:
            raise ValueError(f"tests.{key} must be a non-negative integer")
    if value["exit_code"] is not None and type(value["exit_code"]) is not int:
        raise ValueError("tests.exit_code must be integer or null")
def _validate_doctor_wrapper(value: Any) -> None:
    allow_only_keys(value, {"overall", "exit_code", "result"}, "doctor")
    require_keys(value, {"overall", "exit_code", "result"}, "doctor")
    if value["overall"] not in {"pass", "warn", "fail", "not_run"}:
        raise ValueError("doctor.overall is invalid")
    if value["exit_code"] is not None and type(value["exit_code"]) is not int:
        raise ValueError("doctor.exit_code must be integer or null")
    result = value["result"]
    if isinstance(result, dict):
        if "acceptance_mode" in result:
            validate_doctor_shape(result, "doctor.result")
        else:
            keys = {"schema_version", "attempt_id", "timestamp_utc", "overall", "error_code", "error", "checks", "next_action"}
            allow_only_keys(result, keys, "doctor.result.exception")
            require_keys(result, keys, "doctor.result.exception")
def validate(report: dict[str, Any], *, root: Path) -> None:
    root_keys = { "schema_version", "attempt_id", "deployment_profile", "status", "started_at_utc", "completed_at_utc", "repo_root", "launcher", "workflow", "host", "sensevoice",
        "resources", "plan_hashes", "plan_context_sha256", "steps", "environments", "operations", "doctor", "tests", "failure", "next_action", }
    allow_only_keys(report, root_keys, "report staging input")
    require_keys(report, root_keys, "report")
    if SENSITIVE_TEXT.search(canonical_bytes(report).decode("utf-8")):
        raise ValueError("report contains a credential-like secret")
    if report["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"schema_version must be {SCHEMA_VERSION}")
    attempt_id = validate_attempt_id(report["attempt_id"])
    if report["deployment_profile"] != "environment-onboarding":
        raise ValueError("deployment_profile must be environment-onboarding")
    if report["status"] not in {"passed", "failed", "blocked"}:
        raise ValueError("invalid status")
    started = parse_utc(report["started_at_utc"], "started_at_utc")
    completed = parse_utc(report["completed_at_utc"], "completed_at_utc")
    if completed < started:
        raise ValueError("completed_at_utc precedes started_at_utc")
    repo_root = Path(str(report["repo_root"]))
    launcher = Path(str(report["launcher"]))
    if not repo_root.is_absolute() or not launcher.is_absolute():
        raise ValueError("repo_root and launcher must be absolute")
    workflow_keys = {"version", "spec_sha256", "access_instruction_sha256"}
    allow_only_keys(report["workflow"], workflow_keys, "workflow")
    require_keys(report["workflow"], workflow_keys, "workflow")
    if any(not SHA256.fullmatch(str(report["workflow"][key])) for key in ("spec_sha256", "access_instruction_sha256")):
        raise ValueError("workflow hashes must be lowercase SHA-256")
    normalized_hashes = normalize_plan_hashes(report["plan_hashes"], repo_root)
    if report["plan_context_sha256"] is not None and not SHA256.fullmatch(str(report["plan_context_sha256"])):
        raise ValueError("plan_context_sha256 must be null or lowercase SHA-256")
    validate_sensevoice(report, report["status"] == "passed")
    host_keys = {"computer_name", "os", "architecture", "powershell_version", "fingerprint_sha256"}
    allow_only_keys(report["host"], host_keys, "host")
    require_keys(report["host"], host_keys, "host")
    if report["host"]["fingerprint_sha256"] != host_fingerprint(report["host"]):
        raise ValueError("host.fingerprint_sha256 does not match host identity")
    _validate_resource_shape(report["resources"])
    validate_environment_shapes(report["environments"])
    _validate_operations_shape(report["operations"], attempt_id)
    _validate_steps_shape(report)
    _validate_doctor_wrapper(report["doctor"])
    if isinstance(report["doctor"]["result"], dict) and report["doctor"]["result"].get("attempt_id") != attempt_id:
        raise ValueError("doctor result AttemptId mismatch")
    if any(isinstance(step.get("result"), dict) and step["result"].get("attempt_id") != attempt_id for step in report["steps"]):
        raise ValueError("step result AttemptId mismatch")
    _validate_tests(report["tests"])
    if report["status"] == "passed":
        resolved_repo = repo_root.resolve(strict=True)
        if not same_path(resolved_repo, root):
            raise ValueError("passed report repo_root must be the helper repository root")
        sense_root = Path(report["sensevoice"]["root"]) if report["sensevoice"]["profile"] == "local" else None
        expected_hashes = build_plan_hashes(resolved_repo, sense_root)
        if normalized_hashes != expected_hashes:
            missing = sorted(set(expected_hashes) - set(normalized_hashes))
            extra = sorted(set(normalized_hashes) - set(expected_hashes))
            drift = sorted( name for name in set(expected_hashes) & set(normalized_hashes) if expected_hashes[name] != normalized_hashes[name] )
            raise ValueError(f"plan_hashes whitelist/drift mismatch: missing={missing};extra={extra};drift={drift}")
        if ( report["workflow"]["spec_sha256"] != expected_hashes["workflow_spec.json"] or report["workflow"]["access_instruction_sha256"] != expected_hashes["项目接入指令.txt"] ):
            raise ValueError("workflow hashes do not match plan_hashes")
        spec = load_workflow_spec(resolved_repo)
        if report["workflow"]["version"] != spec.get("workflow_version"):
            raise ValueError("workflow.version does not match workflow_spec.json")
        identity = {key: report["host"][key] for key in ("computer_name", "os", "architecture")}
        expected_context = _build_plan_context( resolved_repo, report["sensevoice"]["profile"], sense_root, report["sensevoice"]["api_url"], report["sensevoice"]["requested_mode"], attempt_id, str(launcher.resolve()), identity, )
        if report["plan_context_sha256"] != expected_context["plan_context_sha256"]:
            raise ValueError("report is not bound to the current approved plan context")
        if report["tests"]["passed"] <= 0 or report["tests"]["failed"] != 0 or report["tests"]["exit_code"] != 0:
            raise ValueError("passed report requires successful tests")
        if report["failure"] is not None or report["next_action"] != "none":
            raise ValueError("passed report requires failure=null and next_action=none")
        env = validate_passed_environments(report, resolved_repo, spec)
        disk_records = validate_passed_resources(report, spec, env)
        validate_operations(report, disk_records)
        validate_passed_steps(report, spec, started, completed, disk_records)
        validate_passed_doctor(report, env, spec, started, completed, disk_records)
    else:
        if not isinstance(report["failure"], dict):
            raise ValueError("failed/blocked report requires a failure object")
        allow_only_keys(report["failure"], {"stage", "error_code", "summary"}, "failure")
        require_keys(report["failure"], {"stage", "error_code", "summary"}, "failure")
        if not str(report["next_action"]).strip():
            raise ValueError("failed/blocked report requires one next_action")
