"""Strict operation-evidence contract for environment onboarding reports."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _same_path(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is right
    return os.path.normcase(str(Path(str(left)).resolve())) == os.path.normcase(
        str(Path(str(right)).resolve())
    )


def _canonical_drive(value: Any) -> str:
    path = Path(str(value))
    if not path.is_absolute():
        raise ValueError(f"disk evidence path must be absolute: {value}")
    anchor = path.resolve().anchor
    if not anchor:
        raise ValueError(f"cannot determine drive for path: {value}")
    return os.path.normcase(str(Path(anchor)))


def _allow_only(value: Any, keys: set[str], label: str) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    unknown = set(value) - keys
    if unknown:
        raise ValueError(f"{label} contains unknown fields: {sorted(unknown)}")


def _require(value: dict[str, Any], keys: set[str], label: str) -> None:
    missing = keys - set(value)
    if missing:
        raise ValueError(f"{label} is missing fields: {sorted(missing)}")


def validate_operations_shape(operations: Any, attempt_id: str) -> None:
    _allow_only(operations, {"bootstrap", "sensevoice_start"}, "operations")
    _require(operations, {"bootstrap", "sensevoice_start"}, "operations")
    allowed_statuses = {
        "passed", "failed", "blocked", "no_changes", "already_running", "started"
    }
    for name in ("bootstrap", "sensevoice_start"):
        value = operations[name]
        if value is None:
            continue
        keys = {"attempt_id", "exit_code", "status", "result"}
        _allow_only(value, keys, f"operations.{name}")
        _require(value, keys, f"operations.{name}")
        if (
            value["attempt_id"] != attempt_id
            or type(value["exit_code"]) is not int
            or value["exit_code"] < 0
            or value["status"] not in allowed_statuses
        ):
            raise ValueError(f"operations.{name} AttemptId/exit/status is invalid")
        result = value["result"]
        if (
            not isinstance(result, dict)
            or result.get("attempt_id") != attempt_id
            or result.get("status") != value["status"]
        ):
            raise ValueError(f"operations.{name} result AttemptId/status mismatch")


def _passed_result(value: Any, label: str, attempt_id: str) -> dict[str, Any]:
    keys = {"attempt_id", "exit_code", "status", "result"}
    _allow_only(value, keys, label)
    _require(value, keys, label)
    if (
        value["attempt_id"] != attempt_id
        or value["exit_code"] != 0
        or value["status"] not in {"passed", "already_running", "started"}
    ):
        raise ValueError(f"{label} AttemptId/exit/status mismatch")
    result = value["result"]
    if not isinstance(result, dict) or result.get("attempt_id") != attempt_id:
        raise ValueError(f"{label}.result AttemptId mismatch")
    if result.get("status") != value["status"]:
        raise ValueError(f"{label} wrapper/result status mismatch")
    return result


def _requested_environment_keys(requests: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    if requests["controller"]:
        keys.add("controller")
    if requests["sensevoice"]:
        keys.add("sensevoice")
    if requests["bgm_mode"] in {"Gpu", "Both"}:
        keys.add("bgm_gpu")
    if requests["bgm_mode"] in {"Cpu", "Both"}:
        keys.add("bgm_cpu")
    return keys


def _validate_bootstrap(
    operation: Any,
    report: dict[str, Any],
    disk_records: dict[str, dict[str, Any]],
) -> None:
    environments = report["environments"]
    needs_bootstrap = any(
        isinstance(environments.get(field), dict)
        and environments[field]["action"] != "reused_ready"
        for field in ("controller", "sensevoice", "bgm_gpu", "bgm_cpu")
    )
    if operation is None:
        if needs_bootstrap:
            raise ValueError("operations.bootstrap is required for created/repaired environments")
        return
    result = _passed_result(operation, "operations.bootstrap", report["attempt_id"])
    if operation["status"] != "passed":
        raise ValueError("operations.bootstrap must be passed")
    result_keys = {
        "schema_version", "status", "project_root", "environment_root",
        "workflow_version", "attempt_id", "launcher", "gpu_driver", "requests",
        "sensevoice_root", "modelscope_cache", "bgm_model_cache", "environments",
        "preserved_stale_environments", "created_environment_paths", "disk_checks",
        "api_contract_ready", "api_probe", "next_step",
    }
    _allow_only(result, result_keys, "operations.bootstrap.result")
    _require(result, result_keys, "operations.bootstrap.result")
    if result["schema_version"] != "2.0" or not _same_path(
        result["project_root"], report["repo_root"]
    ) or not _same_path(result["environment_root"], report["repo_root"]):
        raise ValueError("bootstrap roots/schema conflict with report")
    if result["workflow_version"] != report["workflow"]["version"]:
        raise ValueError("bootstrap workflow version conflicts with report")
    launcher_keys = {
        "executable", "base_executable", "version", "stable_base", "venv_smoke"
    }
    _allow_only(result["launcher"], launcher_keys, "bootstrap launcher")
    _require(result["launcher"], launcher_keys, "bootstrap launcher")
    if (
        not _same_path(result["launcher"]["executable"], report["launcher"])
        or result["launcher"]["stable_base"] is not True
        or result["launcher"]["venv_smoke"] != "passed"
    ):
        raise ValueError("bootstrap launcher evidence conflicts with report")

    request_keys = {
        "controller", "sensevoice", "sensevoice_profile", "sensevoice_url",
        "modelscope_cache", "bgm_model_cache", "sensevoice_mode",
        "warm_sensevoice_model", "bgm_mode", "warm_model",
    }
    requests = result["requests"]
    _allow_only(requests, request_keys, "bootstrap requests")
    _require(requests, request_keys, "bootstrap requests")
    if any(type(requests[key]) is not bool for key in (
        "controller", "sensevoice", "warm_sensevoice_model", "warm_model"
    )) or requests["bgm_mode"] not in {"None", "Gpu", "Cpu", "Both"}:
        raise ValueError("bootstrap request types/modes are invalid")
    sense = report["sensevoice"]
    expected_mode = sense["requested_mode"] if sense["profile"] == "local" else "Any"
    if (
        requests["sensevoice_profile"] != sense["profile"]
        or requests["sensevoice_url"] != sense["api_url"]
        or requests["sensevoice_mode"] != expected_mode
        or (sense["profile"] == "remote" and requests["sensevoice"])
    ):
        raise ValueError("bootstrap SenseVoice request conflicts with report")
    doctor = report["doctor"]["result"]
    expected_modelscope = doctor.get("modelscope_cache") if requests["sensevoice"] else None
    expected_bgm_cache = doctor.get("bgm_model_cache") if requests["bgm_mode"] != "None" else None
    if (
        requests["modelscope_cache"] != expected_modelscope
        or result["modelscope_cache"] != expected_modelscope
        or requests["bgm_model_cache"] != expected_bgm_cache
        or result["bgm_model_cache"] != expected_bgm_cache
    ):
        raise ValueError("bootstrap cache evidence conflicts with strict doctor")
    expected_root = sense["root"] if sense["profile"] == "local" else None
    if not _same_path(result["sensevoice_root"], expected_root):
        raise ValueError("bootstrap SenseVoice root conflicts with report")

    requested_keys = _requested_environment_keys(requests)
    changed_keys = {
        field for field in ("controller", "sensevoice", "bgm_gpu", "bgm_cpu")
        if isinstance(environments.get(field), dict)
        and environments[field]["action"] != "reused_ready"
    }
    if not changed_keys.issubset(requested_keys):
        raise ValueError("bootstrap requests omit a created/repaired environment")
    raw_environments = result["environments"]
    _allow_only(raw_environments, requested_keys, "bootstrap environments")
    _require(raw_environments, requested_keys, "bootstrap environments")
    for field in requested_keys:
        if _canonical_bytes(raw_environments[field]) != _canonical_bytes(
            environments.get(field)
        ):
            raise ValueError(f"bootstrap environment evidence conflicts: {field}")
    if requests["controller"] != ("controller" in requested_keys):
        raise ValueError("bootstrap controller request/environment mismatch")
    if requests["sensevoice"] != ("sensevoice" in requested_keys):
        raise ValueError("bootstrap SenseVoice request/environment mismatch")
    if "sensevoice" in requested_keys and (
        raw_environments["sensevoice"]["action"] != "reused_ready"
        and requests["warm_sensevoice_model"] is not True
    ):
        raise ValueError("bootstrap SenseVoice model warm evidence is missing")
    if any(
        raw_environments[field]["action"] != "reused_ready"
        for field in requested_keys & {"bgm_gpu", "bgm_cpu"}
    ) and requests["warm_model"] is not True:
        raise ValueError("bootstrap BGM model warm evidence is missing")

    expected_created = {
        os.path.normcase(str(Path(raw["path"]).resolve()))
        for raw in raw_environments.values()
        if raw["action"] in {"create", "create_recovery"}
    }
    created = result["created_environment_paths"]
    if not isinstance(created, list) or len(created) != len(set(map(str, created))):
        raise ValueError("bootstrap created_environment_paths is invalid")
    actual_created = {
        os.path.normcase(str(Path(str(path)).resolve())) for path in created
    }
    if actual_created != expected_created:
        raise ValueError("bootstrap created paths conflict with environment actions")
    if not isinstance(result["preserved_stale_environments"], list):
        raise ValueError("bootstrap preserved_stale_environments must be an array")
    for index, item in enumerate(result["preserved_stale_environments"]):
        label = f"bootstrap preserved_stale_environments[{index}]"
        _allow_only(item, {"kind", "path", "reason"}, label)
        _require(item, {"kind", "path", "reason"}, label)
        kind_key = {"bgm-gpu": "bgm_gpu", "bgm-cpu": "bgm_cpu"}.get(
            item["kind"], item["kind"]
        )
        if kind_key not in requested_keys or not Path(str(item["path"])).is_absolute():
            raise ValueError("bootstrap preserved environment evidence is invalid")
    if type(result["api_contract_ready"]) is not bool or not isinstance(result["next_step"], str):
        raise ValueError("bootstrap API/next-step evidence is invalid")

    aggregates: dict[str, dict[str, Any]] = {}
    if not isinstance(result["disk_checks"], list):
        raise ValueError("bootstrap disk_checks must be an array")
    for index, check in enumerate(result["disk_checks"]):
        allowed = {"purpose", "purposes", "path", "drive", "required_gib", "free_gib", "status"}
        _allow_only(check, allowed, f"bootstrap disk_checks[{index}]")
        if check.get("status") != "passed":
            raise ValueError("bootstrap contains a failed disk check")
        if check.get("purpose") == "aggregate_prewrite":
            drive = _canonical_drive(check.get("drive"))
            if drive in aggregates or set(check) != {
                "purpose", "purposes", "drive", "required_gib", "free_gib", "status"
            }:
                raise ValueError("bootstrap aggregate disk check shape is invalid")
            aggregates[drive] = check
        elif set(check) != {"purpose", "path", "drive", "required_gib", "free_gib", "status"}:
            raise ValueError("bootstrap disk check shape is invalid")
    if needs_bootstrap and not aggregates:
        raise ValueError("bootstrap operation lacks aggregate prewrite disk evidence")
    expected_drives = {
        drive for drive, record in disk_records.items() if record["requirement_keys"]
    }
    if needs_bootstrap:
        expected_drives.add(_canonical_drive(report["repo_root"]))
    if set(aggregates) != expected_drives:
        raise ValueError("bootstrap aggregate disk drive set conflicts with planned writes")
    for drive, check in aggregates.items():
        record = disk_records.get(drive)
        if record is None or check["free_gib"] > record["free_before_gib"] + 0.1:
            raise ValueError("bootstrap disk evidence is not bound to resources.disk_drives")
        if check["free_gib"] < check["required_gib"] or check["required_gib"] < record["required_gib"]:
            raise ValueError("bootstrap aggregate disk budget is weaker than report budget")


def _validate_start(operation: Any, report: dict[str, Any]) -> None:
    sense = report["sensevoice"]
    if sense["profile"] == "remote":
        if operation is not None:
            raise ValueError("remote report requires operations.sensevoice_start=null")
        return
    if operation is None:
        raise ValueError("local report requires operations.sensevoice_start evidence")
    result = _passed_result(
        operation, "operations.sensevoice_start", report["attempt_id"]
    )
    if operation["status"] not in {"already_running", "started"}:
        raise ValueError("local SenseVoice start must be already_running or started")
    common = {
        "schema_version", "attempt_id", "status", "service_origin", "api_url",
        "api_contract_sha256", "requested_mode", "actual_mode", "service_mode",
        "modelscope_cache", "listener", "process_id", "next_step",
    }
    started_extra = {
        "local_runtime_mode", "python", "config", "stdout_log", "stderr_log"
    }
    allowed = common | (started_extra if operation["status"] == "started" else set())
    _allow_only(result, allowed, "operations.sensevoice_start.result")
    _require(result, allowed, "operations.sensevoice_start.result")
    doctor = report["doctor"]["result"]
    if (
        result["schema_version"] != "2.0"
        or result["api_url"] != sense["api_url"]
        or result["api_contract_sha256"] != sense["api_contract_sha256"]
        or result["requested_mode"] != sense["requested_mode"]
        or result["modelscope_cache"] != doctor.get("modelscope_cache")
        or type(result["process_id"]) is not int
        or result["process_id"] < 1
    ):
        raise ValueError("SenseVoice start result conflicts with report")
    listener = result["listener"]
    listener_keys = {"process_id", "process_name", "executable"}
    _allow_only(listener, listener_keys, "operations.sensevoice_start.result.listener")
    _require(listener, listener_keys, "operations.sensevoice_start.result.listener")
    if listener["process_id"] != result["process_id"] or sense["process_id"] != result["process_id"]:
        raise ValueError("SenseVoice start listener/PID conflicts with report")
    if operation["status"] == "started":
        expected_mode = str(sense["requested_mode"]).lower()
        entry = report["environments"].get("sensevoice") or {}
        if (
            sense["service_origin"] != "started_by_attempt"
            or result["service_origin"] != "started_by_attempt"
            or result["actual_mode"] != expected_mode
            or result["local_runtime_mode"] != expected_mode
            or result["service_mode"] != expected_mode
            or not _same_path(result["python"], entry.get("python"))
            or any(not Path(str(result[key])).is_absolute() for key in (
                "config", "stdout_log", "stderr_log"
            ))
        ):
            raise ValueError("started SenseVoice operation mode/path/origin mismatch")
    elif (
        sense["service_origin"] != "preexisting"
        or result["service_origin"] != "preexisting"
        or result["actual_mode"] != "unknown"
        or result["service_mode"] != "unknown"
    ):
        raise ValueError("already-running SenseVoice operation evidence mismatch")


def validate_operations(
    report: dict[str, Any], disk_records: dict[str, dict[str, Any]]
) -> None:
    operations = report["operations"]
    _allow_only(operations, {"bootstrap", "sensevoice_start"}, "operations")
    _require(operations, {"bootstrap", "sensevoice_start"}, "operations")
    _validate_bootstrap(operations["bootstrap"], report, disk_records)
    _validate_start(operations["sensevoice_start"], report)
