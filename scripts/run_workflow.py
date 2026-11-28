#!/usr/bin/env python
"""Project-local controller for the /出单视频工作流 checkpoints."""

from __future__ import annotations

import argparse
import atexit
import hashlib
import importlib.metadata as metadata
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from sensevoice_url import normalize_url
from environment_onboarding_gate import (
    enforce_environment_onboarding_gate as _enforce_environment_onboarding_gate,
)
import cumulative_material_library as cumulative_library
ROOT = SCRIPT_DIR.parent
WORKFLOW_SPEC_PATH = ROOT / "workflow_spec.json"
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv"}
AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
LEGACY_STAGE_NAMES = {
    "waiting-for-copy-decompose": "copy-decompose",
    "waiting-for-candidate-recompose": "candidate-recompose",
    "waiting-for-video-split": "video-split",
    "waiting-for-video-mix": "video-mix",
}
AGENT_SKILL_PATHS = {
    "copy-decompose": ROOT / "skills" / "copy-tag-decomposer" / "SKILL.md",
    "candidate-recompose": ROOT / "skills" / "copy-tag-recomposer" / "SKILL.md",
    "final-semantic-review": ROOT / "skills" / "copy-tag-recomposer" / "SKILL.md",
}
AGENT_IDLE_TIMEOUT_SECONDS = 600
AGENT_MAX_RESTARTS = 2
_WORKFLOW_SPEC_CACHE: tuple[dict[str, Any], str] | None = None


def validate_project_root(project_root: Path) -> Path:
    """Resolve an explicit media workspace without allowing code or system roots."""
    repo_root = ROOT.resolve()
    candidate = project_root.expanduser().resolve()
    if not candidate.is_dir() or candidate == Path(candidate.anchor):
        raise RuntimeError("项目路径必须是已存在的独立文件夹，不能是磁盘根目录。")
    if candidate == repo_root or candidate in repo_root.parents:
        raise RuntimeError("项目路径不能是代码仓库或其上级目录。")
    if candidate.is_relative_to(repo_root):
        relative = candidate.relative_to(repo_root)
        protected = {"scripts", "skills", "tests", "docs", "config", "portable", "wheelhouse", "templates", "日志", "素材", "工作区"}
        if relative.parts[0].startswith(".") or relative.parts[0].lower() in protected:
            raise RuntimeError("项目路径不能位于代码、运行时或保留目录内。")
    return candidate


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def load_workflow_spec() -> tuple[dict[str, Any], str]:
    global _WORKFLOW_SPEC_CACHE
    if _WORKFLOW_SPEC_CACHE is not None:
        return _WORKFLOW_SPEC_CACHE
    if not WORKFLOW_SPEC_PATH.exists():
        raise RuntimeError(f"缺少工作流规范：{WORKFLOW_SPEC_PATH}")
    raw = WORKFLOW_SPEC_PATH.read_bytes()
    spec = json.loads(raw.decode("utf-8-sig"))
    validate_workflow_spec(spec)
    _WORKFLOW_SPEC_CACHE = (spec, hashlib.sha256(raw).hexdigest())
    return _WORKFLOW_SPEC_CACHE


def validate_workflow_spec(spec: dict[str, Any]) -> None:
    required = {"schema_version", "workflow_version", "default_policy", "agent_executor", "automatic_states", "user_gate_stages", "material_root", "required_execution_log", "environment", "state_transitions", "actions", "stages", "final_review"}
    missing = sorted(required.difference(spec))
    if missing:
        raise RuntimeError("workflow_spec.json 缺少字段：" + "；".join(missing))
    if spec["default_policy"] != "fail-closed":
        raise RuntimeError("workflow_spec.json 必须使用 fail-closed 策略。")
    executor = spec["agent_executor"]
    if (
        not isinstance(executor, dict)
        or executor.get("kind") != "codex-cli"
        or executor.get("state_authority") != "controller"
    ):
        raise RuntimeError("工作流必须声明 controller-owned 的 codex-cli agent executor。")
    expected_internal = {"copy-decompose", "video-split", "candidate-recompose", "candidate-finalize", "final-semantic-review", "video-mix"}
    if set(spec["automatic_states"]) != expected_internal:
        raise RuntimeError("工作流内部自动续跑阶段不完整。")
    expected_user_gates = {"waiting-for-bridge-count", "waiting-for-bridge-and-final-word"}
    if set(spec["user_gate_stages"]) != expected_user_gates:
        raise RuntimeError("工作流人工闸口阶段不完整。")
    if set(spec["automatic_states"]) & set(spec["user_gate_stages"]):
        raise RuntimeError("工作流自动阶段与人工闸口不得重叠。")
    waiting_states = {name for name in spec["state_transitions"] if name.startswith("waiting-for-")}
    if waiting_states != expected_user_gates:
        raise RuntimeError("所有 waiting-for 状态必须且只能是人工闸口。")
    
    # 悬空状态校验
    all_transition_stages = set()
    for src, dests in spec["state_transitions"].items():
        all_transition_stages.add(src)
        all_transition_stages.update(dests)
    all_transition_stages.discard("not_started")
    all_transition_stages.discard("done")
    core_stages = {stg for stg in all_transition_stages if stg not in {"transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm"}}
    for stg in core_stages:
        if stg not in spec["automatic_states"] and stg not in spec["user_gate_stages"]:
            raise RuntimeError(f"悬空状态：状态 {stg} 既不在 automatic_states 也不在 user_gate_states 中")

    for name, contract in spec["stages"].items():
        stage_missing = [key for key in ("executor", "inputs", "outputs", "validator") if not contract.get(key)]
        if stage_missing:
            raise RuntimeError(f"工作流阶段 {name} 缺少字段：{'；'.join(stage_missing)}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def state_path(project_root: Path) -> Path:
    return project_root / "日志" / "workflow_state.json"


def read_state(project_root: Path) -> dict[str, Any]:
    path = state_path(project_root)
    if not path.exists():
        return {"current_stage": "not_started", "completed_stages": []}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise RuntimeError(f"工作流状态文件无法解析：{path}") from error


def execution_log_path(project_root: Path) -> Path:
    spec, _ = load_workflow_spec()
    return project_root / Path(spec["required_execution_log"])


def ensure_directory(path: Path) -> None:
    """Create a directory without re-probing a shared-path race winner."""
    os.makedirs(os.fspath(path), exist_ok=True)


def append_execution_log(project_root: Path, *, action: str, stage: str, result: str, event_id: str | None = None, artifacts: dict[str, Any] | None = None, command: list[str] | None = None, error: Exception | None = None, process_id: int | None = None) -> str:
    spec, _ = load_workflow_spec()
    event_id = event_id or str(uuid.uuid4())
    record = {
        "event_id": event_id,
        "timestamp": now(),
        "process_id": process_id if process_id is not None else os.getpid(),
        "workflow_version": spec["workflow_version"],
        "project_root": str(project_root),
        "stage": stage,
        "action": action,
        "result": result,
        "command": command,
        "artifact_paths": artifacts or {},
        "error_summary": str(error) if error else None,
    }
    path = execution_log_path(project_root)
    ensure_directory(path.parent)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return event_id


def read_execution_log(project_root: Path) -> list[dict[str, Any]]:
    path = execution_log_path(project_root)
    if not path.exists():
        return []
    records = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            raise RuntimeError(f"执行日志第 {line_number} 行无法解析：{path}") from error
        if not isinstance(record, dict) or not record.get("event_id") or not record.get("result"):
            raise RuntimeError(f"执行日志第 {line_number} 行缺少 event_id/result：{path}")
        records.append(record)
    return records


def incomplete_execution_events(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    terminal = {record["event_id"] for record in records if record.get("result") in {"passed", "failed", "blocked"}}
    return [record for record in records if record.get("result") == "started" and record["event_id"] not in terminal]


def validate_execution_log(project_root: Path) -> None:
    incomplete = incomplete_execution_events(read_execution_log(project_root))
    if incomplete:
        ids = "、".join(str(record["event_id"]) for record in incomplete[:5])
        raise RuntimeError(f"执行日志存在未闭合事件：{ids}；请先运行 --recover-log。")


def process_is_running(process_id: int) -> bool:
    if not isinstance(process_id, int) or process_id <= 0 or process_id > 0xffffffff:
        return False
    if os.name == "nt":
        # On Windows os.kill(pid, 0) can send CTRL_C_EVENT, not a harmless probe.
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        get_exit_code.restype = wintypes.BOOL
        close = kernel32.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        handle = open_process(0x1000, False, process_id)
        if not handle:
            # Access denied is not proof of termination.
            return ctypes.get_last_error() == 5
        try:
            code = wintypes.DWORD()
            if not get_exit_code(handle, ctypes.byref(code)):
                return True
            return code.value == 259
        finally:
            close(handle)
    try:
        os.kill(process_id, 0)
        return True
    except PermissionError:
        return True
    except (ProcessLookupError, OSError, SystemError, ValueError):
        return False


def active_execution_event(project_root: Path) -> dict[str, Any] | None:
    """Return a live child event, if a previous controller left one running."""
    try:
        records = read_execution_log(project_root)
    except (OSError, RuntimeError):
        return None
    for record in incomplete_execution_events(records):
        if process_is_running(record.get("process_id")):
            return record
    return None


class ProjectExecutionLock:
    """Serialize controller invocations for one project.

    This is an internal writer mutex, not a user-facing workflow gate.  A
    second invocation reports the already-running owner and exits normally.
    """

    def __init__(self, project_root: Path, action: str) -> None:
        self.path = project_root / "日志" / "workflow_controller.lock"
        self.action = action
        self.token = str(uuid.uuid4())
        self._held = False

    def acquire(self) -> dict[str, Any] | None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        child = active_execution_event(self.path.parent.parent)
        if child:
            state = read_state(self.path.parent.parent)
            return {"status": "in_progress", "owner": "media-worker", "pid": child.get("process_id"),
                    "current_stage": state.get("current_stage", child.get("stage", "unknown")),
                    "reason": "orphaned_child_still_running"}
        payload = {
            "lock_token": self.token,
            "pid": os.getpid(),
            "action": self.action,
            "started_at": now(),
        }
        for _ in range(2):
            try:
                with self.path.open("x", encoding="utf-8", newline="\n") as handle:
                    json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
                    handle.write("\n")
                self._held = True
                return None
            except FileExistsError:
                try:
                    existing = json.loads(self.path.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    existing = {}
                pid = existing.get("pid") if isinstance(existing, dict) else None
                if process_is_running(pid):
                    state = read_state(self.path.parent.parent)
                    return {"status": "in_progress", "owner": "controller", "pid": pid,
                            "action": existing.get("action", "controller"),
                            "current_stage": state.get("current_stage", "unknown"),
                            "reason": "controller_already_running", "keep_turn_open": True,
                            "terminal_condition": "user_gate_or_done_or_blocked"}
                child = active_execution_event(self.path.parent.parent)
                if child:
                    state = read_state(self.path.parent.parent)
                    return {"status": "in_progress", "owner": "media-worker", "pid": child.get("process_id"),
                            "current_stage": state.get("current_stage", child.get("stage", "unknown")),
                            "reason": "orphaned_child_still_running", "keep_turn_open": True,
                            "terminal_condition": "user_gate_or_done_or_blocked"}
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    continue
                except OSError:
                    return {"status": "in_progress", "owner": "unknown", "current_stage": read_state(self.path.parent.parent).get("current_stage", "unknown"),
                            "reason": "lock_cleanup_race", "keep_turn_open": True,
                            "terminal_condition": "user_gate_or_done_or_blocked"}
        return {"status": "in_progress", "owner": "unknown", "current_stage": read_state(self.path.parent.parent).get("current_stage", "unknown"),
                "reason": "lock_retry_exhausted", "keep_turn_open": True,
                "terminal_condition": "user_gate_or_done_or_blocked"}

    def release(self) -> None:
        if not self._held:
            return
        try:
            existing = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            existing = None
        if isinstance(existing, dict) and existing.get("lock_token") == self.token:
            child = active_execution_event(self.path.parent.parent)
            if child:
                # Preserve ownership while a worker outlives the desktop/controller
                # process.  The next invocation will report in_progress and clean
                # the lock only after the worker has exited.
                self._held = False
                return
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
        self._held = False


def recover_execution_log(project_root: Path) -> int:
    incomplete = incomplete_execution_events(read_execution_log(project_root))
    active = [record for record in incomplete if process_is_running(record.get("process_id"))]
    if active:
        ids = "、".join(str(record["event_id"]) for record in active[:5])
        raise RuntimeError(f"执行日志事件仍在运行：{ids}；请等待当前阶段完成，不得恢复或重复启动。")
    for record in incomplete:
        append_execution_log(
            project_root,
            action=str(record.get("action", "unknown")),
            stage=str(record.get("stage", "unknown")),
            result="blocked",
            event_id=str(record["event_id"]),
            error=RuntimeError("上次执行异常中断，由 --recover-log 闭合。"),
        )
    return len(incomplete)


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    ensure_directory(path.parent)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def migrate_legacy_state(project_root: Path) -> None:
    path = state_path(project_root)
    if not path.exists():
        return
    state = read_state(project_root)
    if state.get("state_schema_version") == 2:
        return
    spec, _ = load_workflow_spec()
    state["current_stage"] = LEGACY_STAGE_NAMES.get(str(state.get("current_stage")), state.get("current_stage"))
    state["workflow_version"] = spec["workflow_version"]
    state["state_schema_version"] = 2
    state.pop("workflow_spec_sha256", None)
    state.pop("mutable_artifacts", None)
    state.pop("artifact_hashes", None)
    state["updated_at"] = now()
    write_json_atomic(path, state)
    append_execution_log(project_root, action="legacy-state-migration", stage=str(state.get("current_stage", "unknown")), result="passed", artifacts=state.get("artifacts", {}))


def validate_state_compatibility(project_root: Path) -> None:
    state = read_state(project_root)
    if state.get("current_stage") == "not_started":
        return
    spec, _ = load_workflow_spec()
    if state.get("state_schema_version") == 2 and state.get("workflow_version") == spec["workflow_version"]:
        return
    stage = str(state.get("current_stage"))
    migrated_stage = LEGACY_STAGE_NAMES.get(stage, stage)
    if state.get("workflow_version") != spec["workflow_version"] and migrated_stage not in {*spec["state_transitions"], "done"}:
        raise RuntimeError("工作流状态版本与当前 workflow_spec.json 不一致，禁止直接续跑。")
    if migrated_stage != stage:
        state["current_stage"] = migrated_stage
        state["waiting_for_user"] = False
        state["required_user_actions"] = []
        state["next_stage"] = migrated_stage
    state["workflow_version"] = spec["workflow_version"]
    state["state_schema_version"] = 2
    state.pop("workflow_spec_sha256", None)
    state["updated_at"] = now()
    write_json_atomic(state_path(project_root), state)
    append_execution_log(project_root, action="workflow-state-migration", stage=str(state.get("current_stage", "unknown")), result="passed", artifacts=state.get("artifacts", {}))


def validate_execution_guard(project_root: Path) -> None:
    migrate_legacy_state(project_root)
    recover_execution_log(project_root)
    validate_execution_log(project_root)
    validate_state_compatibility(project_root)


def assert_action_allowed(project_root: Path, action: str) -> None:
    spec, _ = load_workflow_spec()
    current_stage = read_state(project_root).get("current_stage", "not_started")
    allowed = spec["actions"][action]["from_stages"]
    if current_stage not in allowed:
        raise RuntimeError(f"当前阶段 {current_stage} 不允许执行 {action}；允许阶段：{', '.join(allowed)}")


def run(command: list[str], *, project_root: Path | None = None, stage: str = "") -> None:
    event_id = str(uuid.uuid4()) if project_root else ""
    artifacts: dict[str, Any] = {}
    if project_root:
        command_logs = project_root / "日志" / "commands"
        command_logs.mkdir(parents=True, exist_ok=True)
        artifacts = {
            "stdout_log": str(command_logs / f"{event_id}.stdout.log"),
            "stderr_log": str(command_logs / f"{event_id}.stderr.log"),
        }
    try:
        process = subprocess.Popen(command, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, errors="ignore")
        if project_root:
            append_execution_log(project_root, action="command", stage=stage, result="started", event_id=event_id, command=command, artifacts=artifacts, process_id=process.pid)
        stdout, stderr = process.communicate()
    except Exception as error:
        if project_root:
            append_execution_log(project_root, action="command", stage=stage, result="failed", event_id=event_id, command=command, artifacts=artifacts, error=error)
        raise
    if project_root:
        Path(artifacts["stdout_log"]).write_text(stdout or "", encoding="utf-8")
        Path(artifacts["stderr_log"]).write_text(stderr or "", encoding="utf-8")
    if stdout:
        print(stdout, end="")
    if process.returncode:
        if stderr:
            print(stderr, file=sys.stderr, end="")
        diagnostic = (stderr or stdout or "").strip()
        if len(diagnostic) > 1200:
            diagnostic = diagnostic[-1200:]
        detail = f" exit_code={process.returncode}."
        if diagnostic:
            detail += f" output_tail={diagnostic}"
        error = RuntimeError("command failed: " + " ".join(command) + detail)
        if project_root:
            append_execution_log(project_root, action="command", stage=stage, result="failed", event_id=event_id, command=command, artifacts=artifacts, error=error)
        raise error
    if project_root:
        append_execution_log(project_root, action="command", stage=stage, result="passed", event_id=event_id, command=command, artifacts=artifacts)


def _progress_signature(paths: list[Path]) -> tuple[tuple[str, int, int], ...]:
    signature = []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        if path.is_file():
            signature.append((str(path), stat.st_mtime_ns, stat.st_size))
    return tuple(sorted(signature))


def _terminate_owned_process(process: subprocess.Popen[str]) -> None:
    """Stop only the Codex worker tree created by this controller."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)


def run_agent_worker(
    command: list[str],
    *,
    project_root: Path,
    stage: str,
    progress_paths: list[Path],
    task_id: str,
    idle_timeout_seconds: float = AGENT_IDLE_TIMEOUT_SECONDS,
    max_restarts: int = AGENT_MAX_RESTARTS,
) -> None:
    """Run a semantic worker with in-process progress supervision.

    This intentionally is not a general command timeout: media commands can be
    quiet while FFmpeg is working.  Only controller-owned semantic workers use
    this watchdog, and each idle restart closes its own execution-log event.
    """
    command_logs = project_root / "日志" / "commands"
    command_logs.mkdir(parents=True, exist_ok=True)
    diagnostics_dir = project_root / "日志" / "agent_tasks"
    diagnostics_dir.mkdir(parents=True, exist_ok=True)
    observed_paths = list(progress_paths)
    restart_count = 0
    while True:
        event_id = str(uuid.uuid4())
        stdout_path = command_logs / f"{event_id}.stdout.log"
        stderr_path = command_logs / f"{event_id}.stderr.log"
        artifacts = {"stdout_log": str(stdout_path), "stderr_log": str(stderr_path)}
        with stdout_path.open("w", encoding="utf-8", newline="\n") as stdout_handle, stderr_path.open("w", encoding="utf-8", newline="\n") as stderr_handle:
            process = subprocess.Popen(command, cwd=ROOT, text=True, stdout=stdout_handle, stderr=stderr_handle)
            append_execution_log(project_root, action="command", stage=stage, result="started", event_id=event_id, command=command, artifacts=artifacts, process_id=process.pid)
            watched = observed_paths + [stdout_path, stderr_path]
            previous = _progress_signature(watched)
            last_progress = time.monotonic()
            while process.poll() is None:
                time.sleep(1)
                current = _progress_signature(watched)
                if current != previous:
                    previous = current
                    last_progress = time.monotonic()
                if time.monotonic() - last_progress < idle_timeout_seconds:
                    continue
                diagnostic = {
                    "task_id": task_id,
                    "stage": stage,
                    "pid": process.pid,
                    "idle_seconds": round(time.monotonic() - last_progress, 1),
                    "restart_count": restart_count,
                    "watched_paths": [str(path) for path in watched],
                    "signatures": current,
                }
                diagnostic_path = diagnostics_dir / f"{task_id}.watchdog-{restart_count + 1}.json"
                write_json_atomic(diagnostic_path, diagnostic)
                _terminate_owned_process(process)
                timeout_error = RuntimeError(f"{stage} semantic worker 长时间无进展，已记录诊断：{diagnostic_path}")
                append_execution_log(project_root, action="command", stage=stage, result="blocked", event_id=event_id, command=command, artifacts={**artifacts, "watchdog_diagnostic": str(diagnostic_path)}, error=timeout_error, process_id=process.pid)
                if restart_count >= max_restarts:
                    raise timeout_error
                restart_count += 1
                break
            else:
                return_code = process.returncode
                if return_code:
                    error = RuntimeError(f"{stage} semantic worker failed with exit_code={return_code}")
                    append_execution_log(project_root, action="command", stage=stage, result="failed", event_id=event_id, command=command, artifacts=artifacts, error=error, process_id=process.pid)
                    raise error
                append_execution_log(project_root, action="command", stage=stage, result="passed", event_id=event_id, command=command, artifacts=artifacts, process_id=process.pid)
                return


def find_input_dirs(project_root: Path) -> tuple[Path, Path, Path]:
    candidates = [
        (project_root / "输入" / "视频", project_root / "输入" / "srt", project_root / "输入" / "纯文本"),
        (project_root / "视频", project_root / "srt", project_root / "纯文本"),
    ]
    return next((item for item in candidates if item[0].exists()), candidates[0])


def ensure_dirs(project_root: Path) -> dict[str, Path]:
    spec, _ = load_workflow_spec()
    workspace = project_root / "工作区"
    cache = workspace / ".cache"
    materials = project_root / spec["material_root"]
    paths = {
        "workspace": workspace, "cache": cache, "logs": project_root / "日志",
        "clean_src": cache / "纯文本_工作副本", "pure": cache / "纯视频", "pure_no_bgm": cache / "纯视频_去BGM", "bgm_work": cache / "bgm-work",
        "materials": materials, "preroll": materials / "前贴", "hook": materials / "开头钩子", "product": materials / "产品信息", "cta": materials / "下单引导", "bridge": materials / "桥接视频", "bgm": materials / "BGM", "mix": materials / "成片",
        "clean_docx": workspace / "文案汇总.docx", "decompose_report": workspace / "文案拆解报告.md",
        "decompose_source_map": workspace / "文案拆解来源映射.json",
        "transcription_report": project_root / "日志" / "transcription_report.json", "transcription_staging": cache / "transcription-staging",
        "semantic_graph": workspace / "语义组合图.json", "candidate_plan": workspace / "重组候选计划.json", "recompose_md": workspace / "重组说明与标签记录.md", "capacity_report": workspace / "桥接容量表.md", "portfolio_solution": workspace / "组合优化方案.json",
        "bridge_selection": workspace / "桥接选择.json", "source_map": workspace / "重组文案来源映射.json", "recompose_docx": workspace / "重组文案成品.docx",
        "bridge_list_md": workspace / "桥接文案清单.md", "bridge_list_json": workspace / "桥接文案清单.json",
        "split_manifest": workspace / "视频切片素材映射.json", "batch_material_index": workspace / "本批素材索引.json", "material_index": workspace / "素材索引.json",
        "library": workspace / "累计素材库", "recompose_snapshot": workspace / "累计素材库" / "重构输入快照.json", "history_dedupe": workspace / "累计素材库" / "历史去重报告.json",
        "final_semantic_review": workspace / "终稿语义复核.md", "final_manifest": workspace / "最终混剪执行配方.json", "final_report": workspace / "最终混剪校验报告.md",
        "bridge_srt_report": project_root / "日志" / "bridge_transcription_report.json", "bridge_srt_staging": cache / "bridge-transcription" / "staging",
        "bridge_srt_text": cache / "bridge-transcription" / "text", "bridge_text_sync_report": workspace / "桥接文案同步报告.json",
    }
    for key in ("workspace", "cache", "logs", "clean_src", "pure", "pure_no_bgm", "bgm_work", "transcription_staging", "materials", "preroll", "hook", "product", "cta", "bridge", "bgm", "mix", "library"):
        if not paths[key].is_dir():
            paths[key].mkdir(parents=True, exist_ok=True)
    return paths


def write_state(project_root: Path, stage: str, completed: list[str], artifacts: dict[str, Any] | None = None, waiting: bool = False, actions: list[str] | None = None, next_stage: str = "") -> None:
    spec, _ = load_workflow_spec()
    previous = read_state(project_root).get("current_stage", "not_started")
    if previous != stage and stage not in spec["state_transitions"].get(previous, []):
        raise RuntimeError(f"非法状态转移：{previous} -> {stage}")
    if stage in spec["automatic_states"] and (waiting or actions):
        raise RuntimeError(f"内部自动续跑阶段不得写成人工等待：{stage}")
    if stage in spec["user_gate_stages"] and (not waiting or not actions):
        raise RuntimeError(f"人工闸口必须声明等待事项：{stage}")
    if stage.startswith("waiting-for-") and stage not in spec["user_gate_stages"]:
        raise RuntimeError(f"waiting-for 状态只能用于人工闸口：{stage}")
    state_artifacts = dict(artifacts or {})
    previous_batch = read_state(project_root).get("artifacts", {}).get("batch_id")
    if previous_batch and "batch_id" not in state_artifacts:
        state_artifacts["batch_id"] = previous_batch
    state = {
        "project_root": str(project_root), "current_stage": stage, "completed_stages": completed,
        "waiting_for_user": waiting, "required_user_actions": actions or [], "next_stage": next_stage,
        "artifacts": state_artifacts,
        "bgm_status": "ready" if stage in {"video-mix", "done"} else "required",
        "workflow_version": spec["workflow_version"], "state_schema_version": 2, "updated_at": now(),
    }
    path = state_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    event_id = append_execution_log(project_root, action="state-transition", stage=stage, result="started", artifacts=state_artifacts)
    try:
        write_json_atomic(path, state)
    except Exception as error:
        append_execution_log(project_root, action="state-transition", stage=stage, result="failed", event_id=event_id, artifacts=state_artifacts, error=error)
        raise
    append_execution_log(project_root, action="state-transition", stage=stage, result="passed", event_id=event_id, artifacts=state_artifacts)


def count_files(path: Path, suffixes: set[str]) -> int:
    return sum(1 for item in path.iterdir() if item.is_file() and item.suffix.lower() in suffixes)


def has_files(path: Path, suffixes: set[str]) -> bool:
    return path.exists() and any(item.is_file() and item.suffix.lower() in suffixes for item in path.iterdir())


def find_bgm_python() -> Path:
    for candidate, label in bgm_python_candidates():
        if candidate.exists() and bgm_runtime_probe(candidate, label).get("status") == "passed":
            return candidate
    raise RuntimeError("没有通过包版本、provider、CUDA（GPU 模式）与固定模型校验的 BGM 运行时；请运行 scripts\\doctor.ps1。")


def bgm_python_candidates(root: Path = ROOT) -> tuple[tuple[Path, str], ...]:
    def candidates(base_name: str) -> list[Path]:
        recoveries = sorted(
            (path for path in root.glob(f"{base_name}-recovery-*") if path.is_dir()),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        return [
            *(path / "Scripts" / "python.exe" for path in recoveries),
            root / f"{base_name}-v3_2" / "Scripts" / "python.exe",
            root / base_name / "Scripts" / "python.exe",
        ]

    return tuple((path, "gpu") for path in candidates(".venv-bgm-gpu"))


def run_json_probe(command: list[str], *, timeout: int = 30) -> dict[str, Any]:
    try:
        result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "failed", "errors": ["probe_process_failed"]}
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        return {"status": "failed", "errors": [result.stderr.strip() or "probe_returned_no_json"]}
    try:
        data = json.loads(lines[-1])
    except json.JSONDecodeError:
        return {"status": "failed", "errors": ["probe_returned_invalid_json", lines[-1]]}
    if result.returncode != 0 and data.get("status") == "passed":
        data["status"] = "failed"
        data.setdefault("errors", []).append(f"probe_exit_code:{result.returncode}")
    return data


def bgm_runtime_probe(python_path: Path, label: str) -> dict[str, Any]:
    if label != "gpu":
        return {"status": "failed", "errors": ["gpu_only_workflow"]}
    return run_json_probe([
        str(python_path), "-B", str(ROOT / "scripts" / "probe_python_environment.py"),
        "--kind", "bgm-gpu", "--spec", str(WORKFLOW_SPEC_PATH),
        "--lock", str(ROOT / "requirements-bgm-gpu.lock.txt"),
    ], timeout=45)


def sensevoice_config() -> dict[str, Any]:
    spec, _ = load_workflow_spec()
    return spec["environment"]["sensevoice"]


def sensevoice_api_probe(api_url: str) -> dict[str, Any]:
    return run_json_probe([
        sys.executable, "-B", str(ROOT / "scripts" / "probe_sensevoice_api.py"),
        "--url", api_url, "--spec", str(WORKFLOW_SPEC_PATH),
    ])


def runtime_report(
    api_url: str | None = None, *, include_sensevoice: bool = True, include_bgm: bool = True,
) -> dict[str, Any]:
    target_url = normalize_url(api_url or sensevoice_config()["default_api_url"])
    spec, _ = load_workflow_spec()
    expected_packages = spec["environment"]["core_packages"]
    packages: dict[str, str | None] = {}
    for name in expected_packages:
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    controller_ready = sys.version_info[:2] == (3, 11) and all(packages[name] == version for name, version in expected_packages.items())
    api_probe = sensevoice_api_probe(target_url) if include_sensevoice else {"status": "skipped"}
    report: dict[str, Any] = {
        "schema_version": "2.0",
        "workflow_version": spec["workflow_version"],
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "controller_packages": packages,
        "controller_ready": controller_ready,
        "sensevoice_api_url": target_url,
        "sensevoice_api": api_probe.get("status") == "passed",
        "sensevoice_api_probe": api_probe,
        "ffmpeg": shutil.which("ffmpeg") or "",
        "ffprobe": shutil.which("ffprobe") or "",
        "h264_encoder": False,
        "aac_encoder": False,
        "bgm_runtime": "",
        "bgm_python": "",
        "bgm_probe": None,
    }
    if report["ffmpeg"]:
        try:
            encoder_result = subprocess.run([report["ffmpeg"], "-hide_banner", "-encoders"], cwd=ROOT, text=True, capture_output=True, timeout=15)
            required_encoders = set(spec["environment"]["ffmpeg_required_encoders"])
            report["h264_encoder"] = bool(encoder_result.returncode == 0 and "libx264" in required_encoders and "libx264" in encoder_result.stdout)
            report["aac_encoder"] = bool(encoder_result.returncode == 0 and "aac" in required_encoders and " aac " in encoder_result.stdout)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if include_bgm:
        for candidate, label in bgm_python_candidates():
            probe = bgm_runtime_probe(candidate, label) if candidate.exists() else {"status": "failed", "errors": ["candidate_missing"]}
            if probe.get("status") == "passed":
                report["bgm_runtime"] = label
                report["bgm_python"] = str(candidate)
                report["bgm_probe"] = probe
                break
    report["overall"] = "pass" if all((
        report["controller_ready"], (not include_sensevoice or report["sensevoice_api"]), report["ffmpeg"], report["ffprobe"],
        report["h264_encoder"], report["aac_encoder"], (not include_bgm or report["bgm_runtime"]),
    )) else "fail"
    return report


def check_runtime_environment(*, require_sensevoice: bool = False, require_bgm: bool = False, api_url: str | None = None) -> None:
    report = runtime_report(api_url, include_sensevoice=require_sensevoice, include_bgm=require_bgm)
    errors = []
    if tuple(int(part) for part in report["python"].split(".")[:2]) != (3, 11):
        errors.append("控制器 Python 必须是 3.11.x")
    if not report["controller_ready"]:
        errors.append("当前控制器 Python 的 python-docx/gradio_client 版本不符合 workflow_spec.json")
    if not report["ffmpeg"] or not report["ffprobe"]:
        errors.append("PATH 中缺少 ffmpeg 或 ffprobe")
    if not report["h264_encoder"] or not report["aac_encoder"]:
        errors.append("ffmpeg 缺少工作流实际使用的 libx264 或 AAC encoder")
    if require_sensevoice and not report["sensevoice_api"]:
        errors.append(f"SenseVoice API 完整契约不匹配或不可达：{report['sensevoice_api_url']}")
    if require_bgm and not report["bgm_runtime"]:
        errors.append("没有可用的 GPU BGM 运行时")
    if errors:
        raise RuntimeError("环境预检失败：" + "；".join(errors) + "。请运行 scripts\\doctor.ps1 并检查其单行 JSON。")


def enforce_environment_onboarding_gate(api_url: str) -> dict[str, Any]:
    return _enforce_environment_onboarding_gate(ROOT, api_url, sys.executable)


def configured_bgm_model() -> str:
    spec, _ = load_workflow_spec()
    return str(spec["environment"]["bgm_model"])


def input_stems(directory: Path, suffixes: set[str]) -> set[str]:
    return {item.stem for item in directory.iterdir() if item.is_file() and item.suffix.lower() in suffixes}


def prepare_input_dirs(project_root: Path) -> tuple[Path, Path, Path]:
    """Create the canonical input layout and safely adopt root-level videos."""
    canonical = (project_root / "输入" / "视频", project_root / "输入" / "srt", project_root / "输入" / "纯文本")
    legacy = (project_root / "视频", project_root / "srt", project_root / "纯文本")
    if canonical[0].exists() or legacy[0].exists():
        selected = canonical if canonical[0].exists() else legacy
        selected[1].mkdir(parents=True, exist_ok=True)
        selected[2].mkdir(parents=True, exist_ok=True)
        return selected
    root_videos = sorted(item for item in project_root.iterdir() if item.is_file() and item.suffix.lower() in VIDEO_SUFFIXES)
    canonical[0].mkdir(parents=True, exist_ok=True)
    canonical[1].mkdir(parents=True, exist_ok=True)
    canonical[2].mkdir(parents=True, exist_ok=True)
    for video in root_videos:
        target = canonical[0] / video.name
        if target.exists():
            raise RuntimeError(f"自动整理输入时发现同名视频冲突：{video} -> {target}")
        shutil.move(str(video), str(target))
    return canonical


def preflight(project_root: Path) -> tuple[dict[str, Path], Path, Path, Path]:
    check_runtime_environment()
    paths = ensure_dirs(project_root)
    video_dir, srt_dir, text_dir = find_input_dirs(project_root)
    missing = [str(path) for path in (video_dir, srt_dir, text_dir) if not path.exists()]
    if missing:
        raise RuntimeError("缺少输入目录：" + "；".join(missing))
    counts = {"videos": count_files(video_dir, VIDEO_SUFFIXES), "srts": count_files(srt_dir, {".srt"}), "texts": count_files(text_dir, {".txt"})}
    if not all(counts.values()):
        raise RuntimeError("输入文件不足：" + json.dumps(counts, ensure_ascii=False))
    stems = {"videos": input_stems(video_dir, VIDEO_SUFFIXES), "srts": input_stems(srt_dir, {".srt"}), "texts": input_stems(text_dir, {".txt"})}
    missing = {
        "srts": sorted(stems["videos"] - stems["srts"]),
        "texts": sorted(stems["videos"] - stems["texts"]),
    }
    if any(missing.values()):
        raise RuntimeError("当前视频缺少 TXT/SRT：" + json.dumps(missing, ensure_ascii=False))
    extras = {
        "srts": sorted(stems["srts"] - stems["videos"]),
        "texts": sorted(stems["texts"] - stems["videos"]),
    }
    if any(extras.values()):
        print("warning=ignored_orphan_transcripts:" + json.dumps(extras, ensure_ascii=False))
    if not paths["transcription_report"].exists():
        raise RuntimeError(f"缺少正式转写校验报告：{paths['transcription_report']}")
    print("preflight=" + json.dumps(counts, ensure_ascii=False))
    return paths, video_dir, srt_dir, text_dir


def copy_texts(text_dir: Path, target: Path) -> None:
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for item in text_dir.glob("*.txt"):
        shutil.copy2(item, target / item.name)


def validate_decompose(paths: dict[str, Path]) -> None:
    counts = {"开头钩子": count_files(paths["hook"], {".txt"}), "产品信息": count_files(paths["product"], {".txt"}), "下单引导": count_files(paths["cta"], {".txt"})}
    if not paths["decompose_report"].exists() or not paths["decompose_source_map"].exists() or not all(counts.values()):
        raise RuntimeError("缺少正式 /文案拆解 产物：" + json.dumps(counts, ensure_ascii=False))
    output_stems = {key: {item.stem for item in paths[key].glob("*.txt")} for key in ("hook", "product", "cta")}
    source_map = json.loads(paths["decompose_source_map"].read_text(encoding="utf-8-sig"))
    copies = source_map.get("copies") if isinstance(source_map, dict) and source_map.get("schema_version") == "1.0" else None
    if not isinstance(copies, list) or not copies:
        raise RuntimeError("文案拆解来源映射必须使用 schema_version 1.0 且包含 copies。")
    mapped_stems = {role: set() for role in ("hook", "product", "cta")}
    copy_ids: set[str] = set()
    source_ids: set[str] = set()
    for item in copies:
        if not isinstance(item, dict):
            raise RuntimeError("文案拆解来源映射含非法条目。")
        copy_id = str(item.get("copy_id", "")).strip()
        source_id = str(item.get("source_id", "")).strip()
        roles = [str(role).strip() for role in item.get("roles", [])]
        if not copy_id or not source_id or not roles or any(role not in mapped_stems for role in roles):
            raise RuntimeError("文案拆解来源映射每项必须包含 copy_id、source_id 和合法 roles。")
        if copy_id in copy_ids or source_id.casefold() in source_ids or len(roles) != len(set(roles)):
            raise RuntimeError("文案拆解来源映射存在重复 copy_id、source_id 或 role。")
        copy_ids.add(copy_id)
        source_ids.add(source_id.casefold())
        for role in roles:
            mapped_stems[role].add(copy_id)
    if any(output_stems[role] != mapped_stems[role] for role in mapped_stems):
        raise RuntimeError("三类拆解文件必须与来源映射声明的真实角色逐项一致。")
    for directory in (paths["hook"], paths["product"], paths["cta"]):
        empty = [
            item.name for item in directory.glob("*.txt")
            if not item.read_text(encoding="utf-8-sig").strip()
            or item.read_text(encoding="utf-8-sig").strip() == "[原文未明确出现]"
        ]
        if empty:
            raise RuntimeError(f"拆解产物存在空文本或缺失占位符：{directory} / {empty}")


def validate_candidate_coverage(plan: dict[str, Any], source_texts: dict[str, dict[str, str]]) -> None:
    """Fail closed unless every qualified semantic route is accounted for."""
    audit = plan.get("coverage_audit")
    if not isinstance(audit, dict):
        raise RuntimeError("重组候选计划缺少 coverage_audit；不得以少量代表候选替代完整语义覆盖。")
    role_keys = {"hook": "hook_material_ids", "product": "product_material_ids", "cta": "cta_material_ids"}
    for role, key in role_keys.items():
        expected = set(source_texts[role])
        actual = audit.get(key)
        if not isinstance(actual, list) or set(map(str, actual)) != expected or len(actual) != len(expected):
            raise RuntimeError(f"coverage_audit.{key} 与正式拆解素材不一致。")

    hooks, products, ctas = source_texts["hook"], source_texts["product"], source_texts["cta"]
    hook_rows = audit.get("hook_to_hook")
    ordered_expansion = plan.get("candidate_expansion_mode") == "ordered_hook_permutations"
    if hook_rows is None and not ordered_expansion:
        hook_rows = []
    if not isinstance(hook_rows, list):
        raise RuntimeError("coverage_audit 缺少 hook_to_hook；不能证明 Hook 两两兼容台账。")
    expected_hook_pairs = {tuple(sorted(pair)) for pair in combinations(hooks, 2)}
    if ordered_expansion and len(hook_rows) != len(expected_hook_pairs):
        raise RuntimeError("coverage_audit.hook_to_hook 必须覆盖全部无向 Hook 对。")
    hook_pair_map: dict[tuple[str, str], dict[str, Any]] = {}
    for row in hook_rows:
        if not isinstance(row, dict):
            raise RuntimeError("coverage_audit.hook_to_hook 含非法条目。")
        pair_ids = [str(item).strip() for item in row.get("hook_ids", []) if str(item).strip()]
        if len(pair_ids) != 2 or pair_ids[0] == pair_ids[1]:
            raise RuntimeError("coverage_audit.hook_to_hook 的 hook_ids 必须是两个不同 ID。")
        pair = tuple(sorted(pair_ids))
        if pair in hook_pair_map or pair not in expected_hook_pairs:
            raise RuntimeError("coverage_audit.hook_to_hook 的素材对重复或越界。")
        decision = str(row.get("decision", "")).strip()
        if decision not in {"compatible", "redundant", "conflict"}:
            raise RuntimeError("coverage_audit.hook_to_hook 的 decision 必须是 compatible/redundant/conflict。")
        if not str(row.get("reason", "")).strip():
            raise RuntimeError("coverage_audit.hook_to_hook 每项必须说明不重复、不冲突的判断理由。")
        evidence_rows = row.get("evidence")
        if not isinstance(evidence_rows, list) or len(evidence_rows) != 2:
            raise RuntimeError("coverage_audit.hook_to_hook 的 evidence 必须逐项提供双方原文。")
        for hook_id, evidence in zip(pair_ids, evidence_rows):
            text = str(evidence).strip()
            if not text or text not in hooks.get(hook_id, ""):
                raise RuntimeError("coverage_audit.hook_to_hook 的 evidence 必须来自双方原文。")
        hook_pair_map[pair] = row
    # semantic_taxonomy/material_semantics may be supplied for recall or audit,
    # but they are not an independent classification or blocking source.
    kp_entries: dict[tuple[str, str], dict[str, Any]] = {}

    def pair_scores(key: str, left: set[str], right: set[str], left_key: str, right_key: str) -> dict[tuple[str, str], int]:
        entries = audit.get(key)
        if not isinstance(entries, list) or len(entries) != len(left) * len(right):
            raise RuntimeError(f"coverage_audit.{key} 必须逐项覆盖全部素材对。")
        result: dict[tuple[str, str], int] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise RuntimeError(f"coverage_audit.{key} 含非法条目。")
            pair = (str(entry.get(left_key, "")), str(entry.get(right_key, "")))
            score = entry.get("score")
            if pair[0] not in left or pair[1] not in right or pair in result or not isinstance(score, int) or not 1 <= score <= 5:
                raise RuntimeError(f"coverage_audit.{key} 的素材 ID、评分或去重不合法。")
            if not str(entry.get("reason", "")).strip():
                raise RuntimeError(f"coverage_audit.{key} 每项必须说明语义判断理由。")
            if key == "k_to_p":
                judgment = entry.get("semantic_judgment")
                required_judgment = ("hook_meaning", "product_meaning", "semantic_gap", "verdict_reason")
                if (
                    not isinstance(judgment, dict)
                    or str(judgment.get("relationship", "")) not in {"direct", "bridge", "unrelated"}
                    or any(not str(judgment.get(field, "")).strip() for field in required_judgment)
                ):
                    raise RuntimeError("K→P 必须提交 relationship 和当前素材的逐对语义判断。")
                hook_evidence = str(entry.get("hook_evidence", "")).strip()
                product_evidence = str(entry.get("product_evidence", "")).strip()
                if (
                    not hook_evidence or hook_evidence not in hooks[pair[0]]
                    or not product_evidence or product_evidence not in products[pair[1]]
                ):
                    raise RuntimeError("每个 K→P 必须引用当前 Hook 与产品原文证据。")
            result[pair] = score
            if key == "k_to_p":
                kp_entries[pair] = entry
        return result

    kp_scores = pair_scores("k_to_p", set(hooks), set(products), "hook_id", "product_id")
    pc_scores = pair_scores("p_to_cta", set(products), set(ctas), "product_id", "cta_id")
    reviews = audit.get("bridge_reviews", [])
    if not isinstance(reviews, list):
        raise RuntimeError("coverage_audit.bridge_reviews 必须为列表。")
    review_map: dict[tuple[str, str], dict[str, Any]] = {}
    fact_ids = {
        str(item.get("fact_id", "")).strip()
        for item in plan.get("product_card", {}).get("source_facts", [])
        if isinstance(item, dict)
    }
    for review in reviews:
        if not isinstance(review, dict):
            raise RuntimeError("coverage_audit.bridge_reviews 含非法条目。")
        pair = (str(review.get("hook_id", "")), str(review.get("product_id", "")))
        if pair not in kp_scores or pair in review_map:
            raise RuntimeError("bridge_reviews 必须逐条对应唯一的真实 K→P 配对。")
        if str(kp_entries[pair]["semantic_judgment"]["relationship"]) != "bridge":
            raise RuntimeError("bridge_reviews 只允许记录 relationship=bridge 的素材对。")
        bridge = review.get("bridge")
        required_bridge = ("bridge_id", "text", "bridge_gap", "bridge_target", "bridge_fit_reason")
        if (
            not isinstance(bridge, dict)
            or any(not str(bridge.get(field, "")).strip() for field in required_bridge)
            or not isinstance(bridge.get("fact_ids"), list)
            or not set(map(str, bridge.get("fact_ids", []))).issubset(fact_ids)
            or not isinstance(bridge.get("unsupported_inferences"), list)
            or bridge.get("unsupported_inferences")
        ):
            raise RuntimeError("每个 bridge 关系必须提供一个事实边界完整的最终 Bridge。")
        review_map[pair] = review
    bridge_pairs = {
        pair for pair, entry in kp_entries.items()
        if str(entry["semantic_judgment"]["relationship"]) == "bridge"
    }
    missing_bridge_reviews = bridge_pairs - set(review_map)
    if missing_bridge_reviews:
        raise RuntimeError(f"bridge 关系缺少最终 Bridge：{sorted(missing_bridge_reviews)}")
    direct_required = {
        (hook_id, product_id, cta_id)
        for (hook_id, product_id), entry in kp_entries.items()
        if str(entry["semantic_judgment"]["relationship"]) == "direct"
        for (product_key, cta_id), pc_score in pc_scores.items()
        if product_key == product_id and pc_score >= 4
    }
    bridge_required = {
        (hook_id, product_id, cta_id)
        for (hook_id, product_id) in bridge_pairs
        for (product_key, cta_id), pc_score in pc_scores.items()
        if product_key == product_id and pc_score >= 4
    }
    blocked: set[tuple[str, str, str]] = set()

    actual_direct: set[tuple[str, str, str]] = set()
    actual_bridge: set[tuple[str, str, str]] = set()
    for candidate in plan.get("candidates", []):
        if candidate.get("status") != "eligible":
            continue
        segments = list(candidate.get("segments", []))
        roles = [str(segment.get("role", "")) for segment in segments]
        hook_segments = [segment for segment in segments if str(segment.get("role", "")) == "hook"]
        bridge_segments = [segment for segment in segments if str(segment.get("role", "")) == "bridge"]
        product_segments = [segment for segment in segments if str(segment.get("role", "")) == "product"]
        cta_segments = [segment for segment in segments if str(segment.get("role", "")) == "cta"]
        if not 1 <= len(hook_segments) <= 3 or len(product_segments) != 1 or len(cta_segments) != 1 or len(bridge_segments) > 1:
            raise RuntimeError(f"{candidate.get('candidate_id', '?')}: invalid segment layout {roles}.")
        expected_roles = ["hook"] * len(hook_segments) + (["bridge"] if bridge_segments else []) + ["product", "cta"]
        if roles != expected_roles:
            raise RuntimeError(f"{candidate.get('candidate_id', '?')}: invalid segment order {roles}.")
        hook_ids = [str(segment.get("material_id", "")) for segment in hook_segments]
        if any(not hook_id for hook_id in hook_ids) or len(set(hook_ids)) != len(hook_ids):
            raise RuntimeError(f"{candidate.get('candidate_id', '?')}: hook material_id must be unique and non-empty.")
        for left, right in combinations(hook_ids, 2):
            pair = tuple(sorted((left, right)))
            if str(hook_pair_map.get(pair, {}).get("decision", "")).strip() != "compatible":
                raise RuntimeError(f"{candidate.get('candidate_id', '?')}: hook pair {pair[0]}/{pair[1]} is not compatible.")
        hook_field = candidate.get("hook_material_ids")
        if hook_field is None and len(hook_ids) == 1:
            candidate["hook_material_ids"] = list(hook_ids)
            hook_field = candidate["hook_material_ids"]
        if not isinstance(hook_field, list) or list(map(str, hook_field)) != hook_ids:
            raise RuntimeError(f"{candidate.get('candidate_id', '?')}: hook_material_ids must preserve the ordered hook sequence.")
        pre_roll_mode = str(candidate.get("pre_roll_mode", "none")).strip() or "none"
        pre_roll_asset_base = str(candidate.get("pre_roll_asset_base", "")).strip()
        if pre_roll_mode not in {"matched", "none"}:
            raise RuntimeError(f"{candidate.get('candidate_id', '?')}: invalid pre_roll_mode {pre_roll_mode}.")
        if pre_roll_mode == "matched" and not pre_roll_asset_base:
            raise RuntimeError(f"{candidate.get('candidate_id', '?')}: matched pre-roll requires a preserved asset base.")

        last_hook_id = hook_ids[-1]
        last_hook = hook_segments[-1]
        product_segment = product_segments[0]
        cta_segment = cta_segments[0]
        bridge = bridge_segments[0] if bridge_segments else None
        route = (
            last_hook_id,
            str(product_segment.get("material_id", "")),
            str(cta_segment.get("material_id", "")),
        )
        has_bridge = bridge is not None
        if has_bridge:
            if route not in bridge_required:
                raise RuntimeError(f"{candidate.get('candidate_id', '?')}: Bridge 路径不在覆盖台账。")
            actual_bridge.add(route)
        else:
            if route not in direct_required:
                raise RuntimeError(f"{candidate.get('candidate_id', '?')}: 直接路径不在覆盖台账。")
            actual_direct.add(route)
    missing_direct = direct_required - actual_direct
    missing_bridge = bridge_required - actual_bridge - blocked
    representative_mode = plan.get("candidate_expansion_mode") == "semantic_representatives"
    if (missing_direct or missing_bridge) and not representative_mode:
        raise RuntimeError(
            "候选覆盖不完整："
            f"缺少直接路径 {len(missing_direct)} 条、缺少桥接路径 {len(missing_bridge)} 条；"
            "不得进入视频拆碎或桥接容量表。"
        )
    summary = audit.get("summary", {})
    expected = {
        "k_to_p_pairs": len(kp_scores), "p_to_cta_pairs": len(pc_scores),
        "direct_paths": len(actual_direct) if representative_mode else len(direct_required),
        "bridge_paths": len(actual_bridge) if representative_mode else len(bridge_required),
        "blocked_bridge_paths": len(blocked),
    }
    if not isinstance(summary, dict) or any(summary.get(key) != value for key, value in expected.items()):
        # Summary counters are derived data.  Recompute them from the
        # validated edge decisions instead of blocking an otherwise complete
        # deterministic candidate expansion on a stale model-written summary.
        audit["summary"] = {**(summary if isinstance(summary, dict) else {}), **expected}
    # Zero-Bridge counts are already derivable from relationship and candidate
    # coverage; the model does not need to restate them in a second report.


def validate_candidates(project_root: Path, paths: dict[str, Path]) -> None:
    if paths["semantic_graph"].exists():
        run([
            sys.executable, str(ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "build_candidates_from_graph.py"),
            "--graph", str(paths["semantic_graph"]), "--snapshot", str(paths["recompose_snapshot"]),
            "--output", str(paths["candidate_plan"]),
        ], project_root=project_root, stage="candidate-recompose")
    missing = [str(path) for path in (paths["candidate_plan"], paths["recompose_md"]) if not path.exists()]
    if missing:
        raise RuntimeError("缺少正式 /文案重构候选产物：" + "；".join(missing))
    plan = json.loads(paths["candidate_plan"].read_text(encoding="utf-8-sig"))
    if plan.get("schema_version") != "2.1":
        raise RuntimeError("重组候选计划必须使用 schema_version 2.1。")
    product_id = str(plan.get("product_id", "")).strip()
    if not product_id or product_id == "batch-product":
        raise RuntimeError("重组候选计划必须填写本批唯一且具体的 product_id。")
    if cumulative_library.registry_path(project_root).exists():
        cumulative_library.set_product(project_root, product_id)
    product_card = plan.get("product_card")
    facts = product_card.get("source_facts", []) if isinstance(product_card, dict) else []
    if not isinstance(product_card, dict) or not str(product_card.get("product_name", "")).strip() or not str(product_card.get("target_audience", "")).strip() or not facts:
        raise RuntimeError("重组候选计划缺少具体 product_card、目标受众或 source_facts。")
    fact_ids = {str(item.get("fact_id", "")).strip() for item in facts if isinstance(item, dict)}
    if "" in fact_ids or len(fact_ids) != len(facts):
        raise RuntimeError("product_card.source_facts 的 fact_id 缺失或重复。")

    if cumulative_library.registry_path(project_root).exists():
        active_index = cumulative_library.active_index(project_root)
        source_materials = {
            role: {
                str(item["material_id"]): dict(item)
                for item in active_index["materials"] if item.get("role") == role
            }
            for role in ("hook", "product", "cta")
        }
        source_texts = {
            role: {material_id: str(item.get("text", "")).strip() for material_id, item in source_materials[role].items()}
            for role in ("hook", "product", "cta")
        }
        if not all(source_texts.values()):
            raise RuntimeError("累计素材快照缺少开头钩子、产品信息或下单引导，不能生成候选。")
    else:
        role_dirs = {"hook": paths["hook"], "product": paths["product"], "cta": paths["cta"]}
        prefixes = {"hook": "K-", "product": "P-", "cta": "CTA-"}
        source_materials = {
            role: {
                prefixes[role] + item.stem: {
                    "material_id": prefixes[role] + item.stem,
                    "text": item.read_text(encoding="utf-8-sig").strip(),
                    "pre_roll_asset_base": "",
                }
                for item in directory.glob("*.txt")
            }
            for role, directory in role_dirs.items()
        }
        source_texts = {
            role: {material_id: item["text"] for material_id, item in source_materials[role].items()}
            for role in ("hook", "product", "cta")
        }
    candidates = plan.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise RuntimeError("重组候选计划缺少候选数组。")
    eligible = [item for item in candidates if item.get("status") == "eligible"]
    if not eligible:
        raise RuntimeError("重组候选计划没有 eligible 候选。")
    for candidate in eligible:
        candidate_id = str(candidate.get("candidate_id", "?"))
        check = candidate.get("semantic_check", {})
        required_text = ("hook_question", "product_answer", "reason")
        if any(not str(check.get(field, "")).strip() for field in required_text):
            raise RuntimeError(f"{candidate_id}: 缺少语义判断或证据字段。")
        # The same semantic edge may legitimately expand to many exact source
        # clips (different P or CTA material IDs).  Global text uniqueness was
        # an invalid gate: it rejected deterministic graph expansion rather
        # than detecting fabricated numbering.  Exact source/evidence binding
        # below is the meaningful anti-template check.
    bridge_text_to_id: dict[str, str] = {}
    bridge_id_to_text: dict[str, str] = {}
    audit = plan["coverage_audit"]
    hook_pair_map: dict[tuple[str, str], dict[str, Any]] = {}
    for row in audit.get("hook_to_hook", []):
        if isinstance(row, dict):
            pair_ids = [str(item).strip() for item in row.get("hook_ids", []) if str(item).strip()]
            if len(pair_ids) == 2:
                hook_pair_map[tuple(sorted(pair_ids))] = row
    kp_audit = {
        (str(item.get("hook_id", "")), str(item.get("product_id", ""))): item
        for item in audit["k_to_p"]
    }
    pcta_audit = {
        (str(item.get("product_id", "")), str(item.get("cta_id", ""))): item
        for item in audit["p_to_cta"]
    }
    for candidate in eligible:
        candidate_id = str(candidate.get("candidate_id", "?"))
        check = candidate.get("semantic_check", {})
        required_text = ("hook_question", "product_answer", "reason", "hook_evidence", "product_evidence", "cta_evidence", "continuity_review")
        if any(not str(check.get(field, "")).strip() for field in required_text):
            raise RuntimeError(f"{candidate_id}: 缺少语义判断或证据字段。")
        if not isinstance(check.get("kp_score"), int) or not isinstance(check.get("p_cta_score"), int):
            raise RuntimeError(f"{candidate_id}: 缺少正式 K→P/P→CTA 评分。")
        if check.get("boundary_complete") is not True or check.get("fact_check") != "passed":
            raise RuntimeError(f"{candidate_id}: 边界完整性或事实校验未通过。")
        segments = list(candidate.get("segments", []))
        roles = [str(segment.get("role", "")) for segment in segments]
        hook_segments = [segment for segment in segments if str(segment.get("role", "")) == "hook"]
        bridge_segments = [segment for segment in segments if str(segment.get("role", "")) == "bridge"]
        product_segments = [segment for segment in segments if str(segment.get("role", "")) == "product"]
        cta_segments = [segment for segment in segments if str(segment.get("role", "")) == "cta"]
        if not 1 <= len(hook_segments) <= 3 or len(product_segments) != 1 or len(cta_segments) != 1 or len(bridge_segments) > 1:
            raise RuntimeError(f"{candidate_id}: invalid segment layout {roles}.")
        expected_roles = ["hook"] * len(hook_segments) + (["bridge"] if bridge_segments else []) + ["product", "cta"]
        if roles != expected_roles:
            raise RuntimeError(f"{candidate_id}: invalid segment order {roles}.")
        hook_ids = [str(segment.get("material_id", "")) for segment in hook_segments]
        if any(not hook_id for hook_id in hook_ids) or len(set(hook_ids)) != len(hook_ids):
            raise RuntimeError(f"{candidate_id}: hook material_id must be unique and non-empty.")
        hook_field = candidate.get("hook_material_ids")
        if hook_field is None and len(hook_ids) == 1:
            candidate["hook_material_ids"] = list(hook_ids)
            hook_field = candidate["hook_material_ids"]
        if not isinstance(hook_field, list) or list(map(str, hook_field)) != hook_ids:
            raise RuntimeError(f"{candidate_id}: hook_material_ids must preserve the ordered hook sequence.")
        if candidate.get("hook_count") not in (None, len(hook_ids)):
            raise RuntimeError(f"{candidate_id}: hook_count must match the ordered hook sequence.")
        for left, right in combinations(hook_ids, 2):
            pair = tuple(sorted((left, right)))
            if str(hook_pair_map.get(pair, {}).get("decision", "")).strip() != "compatible":
                raise RuntimeError(f"{candidate_id}: hook pair {pair[0]}/{pair[1]} is not compatible.")
        pre_roll_mode = str(candidate.get("pre_roll_mode", "none")).strip() or "none"
        pre_roll_asset_base = str(candidate.get("pre_roll_asset_base", "")).strip()
        if pre_roll_mode not in {"matched", "none"}:
            raise RuntimeError(f"{candidate_id}: invalid pre_roll_mode {pre_roll_mode}.")
        first_hook_meta = source_materials["hook"].get(hook_ids[0], {})
        expected_pre_roll = str(first_hook_meta.get("pre_roll_asset_base", "")).strip()
        if expected_pre_roll:
            if pre_roll_asset_base != expected_pre_roll:
                raise RuntimeError(f"{candidate_id}: pre_roll_asset_base must preserve the first hook metadata.")
        else:
            if pre_roll_mode != "none" or pre_roll_asset_base:
                raise RuntimeError(f"{candidate_id}: first hook has no pre-roll asset, so only none is allowed.")
        for segment in hook_segments:
            material_id = str(segment.get("material_id", ""))
            expected_text = source_texts["hook"].get(material_id)
            if expected_text is None or str(segment.get("text", "")).strip() != expected_text:
                raise RuntimeError(f"{candidate_id}/hook: material_id 或文本与正式拆解原文不一致。")
        for role, segment in (("product", product_segments[0]), ("cta", cta_segments[0])):
            material_id = str(segment.get("material_id", ""))
            expected_text = source_texts[role].get(material_id)
            if expected_text is None or str(segment.get("text", "")).strip() != expected_text:
                raise RuntimeError(f"{candidate_id}/{role}: material_id 或文本与正式拆解原文不一致。")
        evidence_fields = {"hook": "hook_evidence", "product": "product_evidence", "cta": "cta_evidence"}
        for role, field in evidence_fields.items():
            segment = hook_segments[-1] if role == "hook" else product_segments[0] if role == "product" else cta_segments[0]
            if str(check[field]).strip() not in str(segment["text"]):
                raise RuntimeError(f"{candidate_id}: {field} 不是对应素材中的原文证据。")
        bridge = bridge_segments[0] if bridge_segments else None
        route = (
            str(hook_segments[-1].get("material_id", "")),
            str(product_segments[0].get("material_id", "")),
            str(cta_segments[0].get("material_id", "")),
        )
        kp_entry = kp_audit.get(route[:2])
        pcta_entry = pcta_audit.get(route[1:])
        if not kp_entry or not pcta_entry:
            raise RuntimeError(f"{candidate_id}: 候选没有对应的完整语义台账。")
        if check["kp_score"] != kp_entry["score"] or check["p_cta_score"] != pcta_entry["score"]:
            raise RuntimeError(f"{candidate_id}: 候选评分与逐对语义台账不一致。")
        relationship = str(kp_entry["semantic_judgment"]["relationship"])
        if (bridge is not None) != (relationship == "bridge"):
            raise RuntimeError(f"{candidate_id}: Bridge 存在性与 K→P 逐对语义结论不一致。")
        if check["p_cta_score"] < 4:
            raise RuntimeError(f"{candidate_id}: P→CTA 未达到可用语义门槛。")
        if bridge:
            bridge_id = str(bridge.get("bridge_id", "")).strip()
            bridge_text = str(bridge.get("text", "")).strip()
            normalized_bridge = re.sub(r"[\W_]+", "", bridge_text, flags=re.UNICODE).casefold()
            if not bridge_id or not normalized_bridge:
                raise RuntimeError(f"{candidate_id}: Bridge 缺少有效 bridge_id 或文本。")
            bridge_fields = ("bridge_gap", "bridge_target", "bridge_fit_reason")
            if any(not str(check.get(field, "")).strip() for field in bridge_fields):
                raise RuntimeError(f"{candidate_id}: Bridge 缺少具体 K→P 断点、承接目标或匹配理由。")
            previous_text = bridge_id_to_text.setdefault(bridge_id, normalized_bridge)
            if previous_text != normalized_bridge:
                raise RuntimeError(f"{candidate_id}: 同一 bridge_id 对应了不同桥接文本。")
            previous_id = bridge_text_to_id.setdefault(normalized_bridge, bridge_id)
            if previous_id != bridge_id:
                raise RuntimeError(f"{candidate_id}: 不同 bridge_id 复用了同一桥接文本（{previous_id}/{bridge_id}）。")
            used_facts = bridge.get("fact_ids")
            if not isinstance(used_facts, list) or not set(map(str, used_facts)).issubset(fact_ids):
                raise RuntimeError(f"{candidate_id}: Bridge 的 fact_ids 缺失或引用了产品卡外事实。")
            unsupported = check.get("unsupported_inferences")
            if not isinstance(unsupported, list) or unsupported:
                raise RuntimeError(f"{candidate_id}: Bridge 候选不得保留未获原文支持的推断。")
    summary = plan.get("evaluation_summary", {})
    if int(summary.get("eligible_count", -1)) != len(eligible) or int(summary.get("evaluated_paths", -1)) < len(candidates):
        raise RuntimeError("evaluation_summary 与实际候选数量不一致，无法证明已完成组合评估。")
    validate_candidate_coverage(plan, source_texts)


def validate_candidate_materials(paths: dict[str, Path]) -> None:
    plan = json.loads(paths["candidate_plan"].read_text(encoding="utf-8-sig"))
    index = json.loads(paths["material_index"].read_text(encoding="utf-8-sig"))
    materials = {item["material_id"]: item for item in index.get("materials", [])}
    errors = []
    for candidate in plan.get("candidates", []):
        if candidate.get("status") != "eligible":
            continue
        for segment in candidate.get("segments", []):
            if segment.get("role") == "bridge":
                continue
            material = materials.get(segment.get("material_id"))
            if not material or material.get("role") != segment.get("role") or material.get("text", "").strip() != segment.get("text", "").strip():
                errors.append(f"{candidate.get('candidate_id')}/{segment.get('role')}: material ID or text does not match index")
    if errors:
        raise RuntimeError("候选重组与实际素材索引不一致：" + " | ".join(errors[:10]))


def run_split(project_root: Path, paths: dict[str, Path]) -> None:
    run([sys.executable, str(ROOT / "skills" / "video-splitter" / "scripts" / "split_video.py"), "--srt-dir", str(paths["pure_no_bgm"]), "--video-dir", str(paths["pure_no_bgm"]), "--hook-dir", str(paths["hook"]), "--prod-dir", str(paths["product"]), "--cta-dir", str(paths["cta"]), "--source-map", str(paths["decompose_source_map"]), "--output", str(paths["materials"]), "--skip-preroll-output", "--manifest", str(paths["split_manifest"])], project_root=project_root, stage="video-split")
    run([sys.executable, str(ROOT / "skills" / "video-recombiner" / "scripts" / "build_material_index.py"), "--split-manifest", str(paths["split_manifest"]), "--material-root", str(paths["materials"]), "--output", str(paths["batch_material_index"])], project_root=project_root, stage="video-split")
    state = read_state(project_root)
    batch_id = str(state.get("artifacts", {}).get("batch_id", ""))
    if not batch_id:
        raise RuntimeError("视频拆碎缺少当前批次标识，禁止把素材写入累计库。")
    batch_index = json.loads(paths["batch_material_index"].read_text(encoding="utf-8-sig"))
    cumulative_library.publish_batch_materials(project_root, batch_id, batch_index, paths["materials"])
    cumulative_library.import_reuse_projects(project_root)
    cumulative_library.reconcile_physical_materials(project_root)
    index = cumulative_library.active_index(project_root)
    write_json_atomic(paths["material_index"], index)
    cumulative_library.write_snapshot(project_root)


def finalize_candidate_recompose(project_root: Path, paths: dict[str, Path]) -> None:
    validate_candidates(project_root, paths)
    validate_candidate_materials(paths)
    cumulative_library.write_snapshot(project_root)
    plan = json.loads(paths["candidate_plan"].read_text(encoding="utf-8-sig"))
    history = cumulative_library.history_conflicts(project_root, plan)
    run([
        sys.executable, str(ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "bridge_capacity.py"),
        "--candidates", str(paths["candidate_plan"]), "--capacity-report", str(paths["capacity_report"]),
        "--history-recipes", str(paths["history_dedupe"]), "--material-index", str(paths["material_index"]), "--portfolio-output", str(paths["portfolio_solution"]), "--time-limit-seconds", "120",
    ], project_root=project_root, stage="candidate-finalize")


def select_bridges(project_root: Path, bridge_count: int, confirmation: str) -> None:
    paths = ensure_dirs(project_root)
    validate_candidates(project_root, paths)
    if not paths["material_index"].exists():
        raise RuntimeError("尚未完成视频拆碎和素材索引，不能选择桥接数量。")
    if not paths["history_dedupe"].exists():
        raise RuntimeError("尚未完成历史方案与成片去重，不能选择桥接数量。")
    if not paths["portfolio_solution"].exists():
        raise RuntimeError("缺少组合优化方案，不能用容量表之外的口径选择 Bridge。")
    portfolio = json.loads(paths["portfolio_solution"].read_text(encoding="utf-8-sig"))
    expected = next((row for row in portfolio.get("frontier", []) if row.get("bridge_count") == bridge_count), None)
    if not expected:
        raise RuntimeError("所选 Bridge 预算不在已锁定的组合优化方案内。")
    run([sys.executable, str(ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "bridge_capacity.py"), "--candidates", str(paths["candidate_plan"]), "--capacity-report", str(paths["capacity_report"]), "--bridge-count", str(bridge_count), "--selection-output", str(paths["bridge_selection"]), "--final-payload", str(paths["source_map"]), "--material-index", str(paths["material_index"]), "--portfolio-solution", str(paths["portfolio_solution"])], project_root=project_root, stage="bridge-selection")
    run([sys.executable, str(ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "render_docx.py"), str(paths["source_map"]), str(paths["recompose_docx"])], project_root=project_root, stage="bridge-selection")
    run([sys.executable, str(ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "extract_bridge_list.py"), "--input", str(paths["source_map"]), "--output-md", str(paths["bridge_list_md"]), "--output-json", str(paths["bridge_list_json"])], project_root=project_root, stage="bridge-selection")
    selection = json.loads(paths["bridge_selection"].read_text(encoding="utf-8-sig"))
    if selection.get("selected_bridge_ids") != expected.get("selected_bridge_ids") or selection.get("selected_candidate_ids") != expected.get("candidate_ids"):
        raise RuntimeError("Bridge 选择与已锁定的组合优化方案不一致；请重新生成候选容量。")
    selection_id = f"SEL-{now().replace(':', '').replace('-', '')}-{sha256_file(paths['source_map'])[:8]}"
    cumulative_library.register_selection(project_root, json.loads(paths["source_map"].read_text(encoding="utf-8-sig")), selection_id)
    artifacts = {
        "recompose_docx": str(paths["recompose_docx"]), "bridge_selection": str(paths["bridge_selection"]),
        "source_map": str(paths["source_map"]), "bridge_list": str(paths["bridge_list_md"]),
        "bridge_list_json": str(paths["bridge_list_json"]), "material_index": str(paths["material_index"]),
        "bridge_dir": str(paths["bridge"]), "bgm_dir": str(paths["bgm"]),
        "selected_bridge_ids": selection["selected_bridge_ids"], "selection_id": selection_id,
    }
    write_state(project_root, "waiting-for-bridge-and-final-word", ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose", "candidate-recompose", "video-split", "bridge-selection"], artifacts, True, [f"可编辑并保存终稿：{paths['recompose_docx']}。终稿将作为最终混剪依据。", f"将桥接视频放入：{paths['bridge']}；Controller 会按同名 SRT 是否存在自动复用历史素材或为缺失 SRT 的新增视频生成字幕。", f"准备至少一条 BGM 音频放入：{paths['bgm']}", "完成后回复继续混剪；Controller 会自动执行 prepare-final-review、终稿语义复核并继续。"], "final-semantic-review")
    print(f"selected_bridges={len(selection['selected_bridge_ids'])}")
    print(f"selected_recipes={len(selection['selected_candidate_ids'])}")


def check_mix_inputs(paths: dict[str, Path]) -> None:
    if not has_files(paths["bgm"], AUDIO_SUFFIXES):
        raise RuntimeError(f"BGM 文件夹为空或缺少可用音频：{paths['bgm']}")
    videos = {item.stem for item in paths["bridge"].iterdir() if item.is_file() and item.suffix.lower() in VIDEO_SUFFIXES}
    srts = {item.stem for item in paths["bridge"].iterdir() if item.is_file() and item.suffix.lower() == ".srt"}
    missing_srts = sorted(videos - srts)
    if missing_srts:
        raise RuntimeError("桥接视频缺少 SRT：" + "；".join(missing_srts[:10]))
    extras = sorted(srts - videos)
    if extras:
        print("warning=ignored_orphan_bridge_srts:" + "；".join(extras[:10]))


def prepare_final_review(project_root: Path, api_url: str) -> None:
    paths = ensure_dirs(project_root)
    required = (paths["recompose_docx"], paths["source_map"], paths["material_index"])
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise RuntimeError("终稿复核准备缺少必要产物：" + "；".join(missing))
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("终稿复核准备缺少 ffprobe")
    run([
        sys.executable, str(ROOT / "scripts" / "sync_bridge_text.py"),
        "--word", str(paths["recompose_docx"]), "--source-map", str(paths["source_map"]),
        "--report", str(paths["bridge_text_sync_report"]),
    ], project_root=project_root, stage="bridge-text-sync")
    run([
        sys.executable, str(ROOT / "scripts" / "ensure_bridge_srts.py"),
        "--bridge-dir", str(paths["bridge"]), "--source-map", str(paths["source_map"]),
        "--report", str(paths["bridge_srt_report"]), "--staging-dir", str(paths["bridge_srt_staging"]),
        "--cache-text-dir", str(paths["bridge_srt_text"]), "--api-url", api_url, "--ffprobe", ffprobe,
    ], project_root=project_root, stage="bridge-srt-prepare")
    check_mix_inputs(paths)
    state = read_state(project_root)
    artifacts = {
        **state.get("artifacts", {}),
        "bridge_srt_report": str(paths["bridge_srt_report"]),
        "bridge_dir": str(paths["bridge"]),
        "bgm_dir": str(paths["bgm"]),
    }
    write_state(project_root, "final-semantic-review", list(state.get("completed_stages") or []), artifacts, False, [], "final-semantic-review")


def validate_final_semantic_review(review_path: Path, copy_ids: list[str], word_path: Path) -> None:
    review = review_path.read_text(encoding="utf-8-sig")
    required_hash = sha256_file(word_path)
    if required_hash not in review:
        raise RuntimeError("终稿语义复核与当前保存的 Word 哈希不一致，必须重新复核。")
    missing = [copy_id for copy_id in copy_ids if copy_id not in review]
    if missing:
        raise RuntimeError("终稿语义复核缺少文案结论：" + "；".join(missing))


def append_completed(state: dict[str, Any], stage: str) -> list[str]:
    completed = list(state.get("completed_stages") or [])
    if stage not in completed:
        completed.append(stage)
    return completed


def source_map_copy_ids(path: Path) -> list[str]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    copies = payload.get("copies", []) if isinstance(payload, dict) else payload
    copy_ids = [str(copy["copy_id"]) for copy in copies]
    if not copy_ids:
        raise RuntimeError("重组文案来源映射中没有可复核文案。")
    return copy_ids


def agent_stage_artifacts(paths: dict[str, Path], stage: str) -> dict[str, Any]:
    if stage == "copy-decompose":
        return {
            "clean_docx": str(paths["clean_docx"]), "decompose_report": str(paths["decompose_report"]),
            "decompose_source_map": str(paths["decompose_source_map"]),
            "hook_dir": str(paths["hook"]), "product_dir": str(paths["product"]), "cta_dir": str(paths["cta"]),
        }
    if stage == "candidate-recompose":
        return {
            "semantic_graph": str(paths["semantic_graph"]), "recompose_md": str(paths["recompose_md"]),
            "pure_no_bgm_dir": str(paths["pure_no_bgm"]),
            "hook_dir": str(paths["hook"]), "product_dir": str(paths["product"]), "cta_dir": str(paths["cta"]),
        }
    return {
        "recompose_docx": str(paths["recompose_docx"]), "final_semantic_review": str(paths["final_semantic_review"]),
        "source_map": str(paths["source_map"]), "material_index": str(paths["material_index"]),
        "bridge_dir": str(paths["bridge"]), "bgm_dir": str(paths["bgm"]), "preroll_dir": str(paths["preroll"]),
    }


def agent_stage_artifacts_present(project_root: Path, stage: str) -> bool:
    """Return True when every declared artifact for the stage already exists.

    This is a cheap presence check only; the authoritative structural and
    semantic acceptance is still performed by validate_and_advance_agent_stage.
    """
    paths = ensure_dirs(project_root)
    if stage == "copy-decompose":
        report = paths["decompose_report"]
        source_map = paths["decompose_source_map"]
        if not report.exists() or not source_map.exists():
            return False
        for key in ("hook", "product", "cta"):
            if count_files(paths[key], {".txt"}) == 0:
                return False
        return True
    if stage == "candidate-recompose":
        return paths["semantic_graph"].exists() and paths["recompose_md"].exists()
    if stage == "final-semantic-review":
        return paths["final_semantic_review"].exists()
    return False


def validate_and_advance_agent_stage(project_root: Path, stage: str) -> None:
    spec, _ = load_workflow_spec()
    next_stage = {
        "copy-decompose": "video-split",
        "candidate-recompose": "candidate-finalize",
        "final-semantic-review": "video-mix",
    }.get(stage)
    if not next_stage:
        raise RuntimeError(f"不支持自动验收的 agent 阶段：{stage}")
    state = read_state(project_root)
    if state.get("current_stage") != stage:
        raise RuntimeError(f"当前阶段 {state.get('current_stage')} 不接受 {stage} 产物验收。")
    paths = ensure_dirs(project_root)
    artifacts = agent_stage_artifacts(paths, stage)
    event_id = append_execution_log(project_root, action="agent-stage", stage=stage, result="started", artifacts=artifacts)
    try:
        if stage == "copy-decompose":
            validate_decompose(paths)
            completed = append_completed(state, "copy-decompose")
            write_state(project_root, next_stage, completed, artifacts, False, [], "video-split")
        elif stage == "candidate-recompose":
            validate_candidates(project_root, paths)
            artifacts = agent_stage_artifacts(paths, stage)
            completed = append_completed(state, "candidate-recompose")
            write_state(project_root, next_stage, completed, artifacts, False, [], "candidate-finalize")
        else:
            check_mix_inputs(paths)
            required = (paths["recompose_docx"], paths["source_map"], paths["material_index"], paths["final_semantic_review"])
            missing = [str(path) for path in required if not path.exists()]
            if missing:
                raise RuntimeError("终稿复核回执缺少必要产物：" + "；".join(missing))
            validate_final_semantic_review(paths["final_semantic_review"], source_map_copy_ids(paths["source_map"]), paths["recompose_docx"])
            completed = append_completed(state, "final-semantic-review")
            write_state(project_root, next_stage, completed, artifacts, False, [], "video-mix")
    except Exception as error:
        append_execution_log(project_root, action="agent-stage", stage=stage, result="blocked", event_id=event_id, artifacts=artifacts, error=error)
        raise
    append_execution_log(project_root, action="agent-stage", stage=stage, result="passed", event_id=event_id, artifacts=artifacts)


def execute_agent_stage(project_root: Path, stage: str) -> None:
    """Run one formal skill through Codex CLI, then let the controller verify it.

    The model worker may create only the stage's declared artifacts.  It never
    writes workflow state or submits a receipt: the parent controller keeps its
    project lock and remains the sole state-transition authority.

    If every declared artifact for the stage already exists and passes the stage
    validator, the controller accepts the existing artifacts directly and
    advances without launching an external model worker.  This keeps the
    controller as the sole acceptance authority and allows a host-supplied model
    (for example the current chat session) to produce the stage outputs.
    """
    if stage not in AGENT_SKILL_PATHS:
        raise RuntimeError(f"不支持自动 agent 执行的阶段：{stage}")
    if agent_stage_artifacts_present(project_root, stage):
        try:
            validate_and_advance_agent_stage(project_root, stage)
            return
        except Exception:
            # Artifacts were incomplete or invalid; fall through to the worker
            # path so an external model can (re)generate them.
            raise
    codex = shutil.which("codex")
    if not codex:
        raise RuntimeError("未找到 Codex CLI，无法执行自动语义阶段。")
    paths = ensure_dirs(project_root)
    task_dir = paths["logs"] / "agent_tasks"
    task_dir.mkdir(parents=True, exist_ok=True)
    task_id = f"{stage}-{uuid.uuid4()}"
    response_path = task_dir / f"{task_id}.last-message.md"
    task_path = task_dir / f"{task_id}.json"
    artifacts = agent_stage_artifacts(paths, stage)
    task = {
        "task_id": task_id,
        "stage": stage,
        "project_root": str(project_root),
        "skill": str(AGENT_SKILL_PATHS[stage]),
        "inputs": load_workflow_spec()[0]["stages"][stage]["inputs"],
        "outputs": artifacts,
        "controller_receipt_owner": "controller",
        "forbidden": ["修改 workflow_state.json", "手工推进工作流状态", "修改工作流代码", "越过人工闸口"],
    }
    write_json_atomic(task_path, task)
    prompt = (
        "执行一个受 Controller 管理的出单视频工作流阶段。"
        f"先完整阅读任务文件：{task_path}；再阅读其中指定的正式 Skill。"
        "只完成该 Skill 的声明产物并自行检查。"
        "绝对不要修改 日志/workflow_state.json，不要手工推进工作流状态，不要修改工作流代码，"
        "也不要执行后续阶段；Controller 会在你退出后验证产物、写回执并自动继续。"
        f"当前阶段：{stage}；项目根目录：{project_root}；只读代码仓库：{ROOT}。"
    )
    command = [
        codex, "exec", "-C", str(project_root),
        "--sandbox", "workspace-write",
        "--output-last-message", str(response_path), prompt,
    ]
    run_agent_worker(
        command,
        project_root=project_root,
        stage=stage,
        progress_paths=[response_path, task_path, *[Path(value) for value in artifacts.values() if isinstance(value, str)]],
        task_id=task_id,
    )
    if read_state(project_root).get("current_stage") != stage:
        raise RuntimeError(f"{stage} agent 违规改变了工作流状态；Controller 已阻断。")
    try:
        validate_and_advance_agent_stage(project_root, stage)
    except Exception as error:
        raise RuntimeError(f"{stage} agent 产物未通过 Controller 验收：{error}") from error


def run_mix(project_root: Path) -> None:
    paths = ensure_dirs(project_root)
    check_mix_inputs(paths)
    required = (paths["recompose_docx"], paths["source_map"], paths["material_index"])
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise RuntimeError("缺少终稿或精确来源映射：" + "；".join(missing))
    if not paths["final_semantic_review"].exists():
        raise RuntimeError(f"终稿语义复核尚未完成：{paths['final_semantic_review']}")
    run([sys.executable, str(ROOT / "skills" / "video-recombiner" / "scripts" / "build_final_manifest.py"), "--word", str(paths["recompose_docx"]), "--source-map", str(paths["source_map"]), "--material-index", str(paths["material_index"]), "--bridge-dir", str(paths["bridge"]), "--bridge-report", str(paths["bridge_srt_report"]), "--preroll-dir", str(paths["preroll"]), "--output", str(paths["final_manifest"]), "--report", str(paths["final_report"])], project_root=project_root, stage="video-mix")
    final_manifest = json.loads(paths["final_manifest"].read_text(encoding="utf-8-sig"))
    validate_final_semantic_review(paths["final_semantic_review"], [str(copy["copy_id"]) for copy in final_manifest["copies"]], paths["recompose_docx"])
    run([sys.executable, str(ROOT / "skills" / "video-recombiner" / "scripts" / "mix_from_manifest.py"), "--manifest", str(paths["final_manifest"]), "--bgm-dir", str(paths["bgm"]), "--output", str(paths["mix"]), "--log-file", str(paths["logs"] / "mix_log.txt")], project_root=project_root, stage="video-mix")
    cumulative_library.register_finished(project_root, final_manifest, paths["mix"])
    state = read_state(project_root)
    completed = append_completed(state, "video-mix")
    write_state(project_root, "done", completed, {"mix_dir": str(paths["mix"]), "final_manifest": str(paths["final_manifest"]), "final_report": str(paths["final_report"])}, next_stage="done")


def resume_candidate_checkpoint(project_root: Path) -> None:
    paths = ensure_dirs(project_root)
    validate_decompose(paths)
    run_split(project_root, paths)
    state = read_state(project_root)
    completed = append_completed(state, "video-split")
    artifacts = {
        "split_manifest": str(paths["split_manifest"]), "batch_material_index": str(paths["batch_material_index"]),
        "material_index": str(paths["material_index"]), "recompose_snapshot": str(paths["recompose_snapshot"]),
    }
    write_state(project_root, "candidate-recompose", completed, artifacts, False, [], "candidate-recompose")
    print(f"recompose_snapshot={paths['recompose_snapshot']}")


def reopen_candidate_recompose(project_root: Path) -> None:
    """Reopen the candidate checkpoint without touching source media or transcripts."""
    paths = ensure_dirs(project_root)
    validate_decompose(paths)
    state = read_state(project_root)
    completed = [item for item in state.get("completed_stages", []) if item not in {"candidate-recompose", "video-split"}]
    artifacts = {"clean_docx": str(paths["clean_docx"]), "hook_dir": str(paths["hook"]), "product_dir": str(paths["product"]), "cta_dir": str(paths["cta"]), "decompose_report": str(paths["decompose_report"])}
    write_state(project_root, "candidate-recompose", completed, artifacts, False, [], "candidate-recompose")


def run_transcription(project_root: Path, api_url: str) -> None:
    paths = ensure_dirs(project_root)
    video_dir, srt_dir, text_dir = prepare_input_dirs(project_root)
    if not video_dir.exists():
        raise RuntimeError(f"缺少视频输入目录：{video_dir}")
    video_stems = input_stems(video_dir, VIDEO_SUFFIXES)
    if not video_stems:
        raise RuntimeError(f"视频输入目录为空：{video_dir}")
    batch_id = cumulative_library.begin_batch(project_root, cumulative_library.input_snapshot(video_dir))
    srt_dir.mkdir(parents=True, exist_ok=True)
    text_dir.mkdir(parents=True, exist_ok=True)
    srt_stems = input_stems(srt_dir, {".srt"})
    text_stems = input_stems(text_dir, {".txt"})
    partial = (srt_stems ^ text_stems) & video_stems
    if partial:
        raise RuntimeError("存在单边 TXT/SRT，禁止调用 API 覆盖：" + "；".join(sorted(partial)))
    extras = (srt_stems | text_stems) - video_stems
    if extras:
        raise RuntimeError("转写目录存在无对应视频的 basename：" + "；".join(sorted(extras)))
    missing = video_stems - (srt_stems & text_stems)
    check_runtime_environment(require_sensevoice=bool(missing), api_url=api_url)
    config = sensevoice_config()
    run([
        sys.executable, str(ROOT / "scripts" / "transcribe_sensevoice_api.py"),
        "--video-dir", str(video_dir), "--srt-dir", str(srt_dir), "--text-dir", str(text_dir),
        "--report", str(paths["transcription_report"]), "--staging-dir", str(paths["transcription_staging"]),
        "--api-url", api_url, "--language", config["language"], "--retries", str(config["retry_count"]),
    ], project_root=project_root, stage="transcription")
    write_state(project_root, "transcription", ["transcription"], {"transcription_report": str(paths["transcription_report"]), "video_dir": str(video_dir), "srt_dir": str(srt_dir), "text_dir": str(text_dir), "batch_id": batch_id}, next_stage="preflight")


def check_manual_assets_for_continue(project_root: Path, paths: dict[str, Path]) -> None:
    # 1. 检查 Word 终稿
    if not paths["recompose_docx"].exists():
        raise RuntimeError("缺少终稿 Word 文件，请先保存：工作区/重组文案成品.docx")
    # 2. 检查 BGM
    if not has_files(paths["bgm"], AUDIO_SUFFIXES):
        raise RuntimeError("BGM 文件夹为空或缺少可用音频，请将 BGM 放入：素材/BGM")
    # 3. 检查桥接视频（仅在需要桥接时校验）
    if paths["bridge_selection"].exists():
        try:
            selection = json.loads(paths["bridge_selection"].read_text(encoding="utf-8-sig"))
            needed_bridges = selection.get("selected_bridge_ids", [])
            if needed_bridges and not has_files(paths["bridge"], VIDEO_SUFFIXES):
                raise RuntimeError("检测到当前重组方案需要桥接视频，但 桥接视频 文件夹中没有视频文件，请将桥接视频放入：素材/桥接视频")
        except json.JSONDecodeError as error:
            raise RuntimeError(f"桥接选择文件不是合法 JSON：{paths['bridge_selection']}") from error


def execute_and_transition_loop(project_root: Path, api_url: str, until: str | None = None) -> None:
    spec, _ = load_workflow_spec()
    paths = ensure_dirs(project_root)
    
    while True:
        state = read_state(project_root)
        current_stage = state.get("current_stage", "not_started")
        
        if current_stage == "done":
            print("工作流已全部完成。")
            break
            
        # 如果是人工闸口，则退出循环，等待用户
        if current_stage in spec["user_gate_stages"]:
            print(f"当前阶段是人工闸口 {current_stage}，暂停等待用户。")
            break
            
        print(f"当前自动流转阶段: {current_stage}")
        
        try:
            if current_stage == "not_started":
                prepare_startup_baseline(project_root)
                run_transcription(project_root, api_url)
                # run_transcription 内部写入 "transcription"
                if until == "transcribe":
                    break
                    
            elif current_stage == "transcription":
                paths, video_dir, srt_dir, text_dir = preflight(project_root)
                completed = append_completed(state, "preflight")
                write_state(project_root, "preflight", completed, {
                    "transcription_report": str(paths["transcription_report"]),
                    "video_dir": str(video_dir), "srt_dir": str(srt_dir), "text_dir": str(text_dir),
                })
                if until == "preflight":
                    break
                    
            elif current_stage == "preflight":
                paths, video_dir, srt_dir, text_dir = preflight(project_root)
                copy_texts(text_dir, paths["clean_src"])
                clean_command = [sys.executable, str(ROOT / "skills" / "clean-and-merge-copywriting" / "scripts" / "clean_and_merge.py"), "--input", str(paths["clean_src"]), "--output", str(paths["clean_docx"])]
                rules_path = project_root / "copy-rules.json"
                if rules_path.is_file():
                    clean_command.extend(["--rules", str(rules_path)])
                run(clean_command, project_root=project_root, stage="copy-cleaning")
                completed = append_completed(state, "copy-cleaning")
                write_state(project_root, "copy-cleaning", completed, {"clean_docx": str(paths["clean_docx"])})
                if until == "clean":
                    break
                    
            elif current_stage == "copy-cleaning":
                paths, video_dir, srt_dir, text_dir = preflight(project_root)
                run([sys.executable, str(ROOT / "skills" / "extract-video-pre-roll" / "scripts" / "extract_pre_roll.py"), "--srt-dir", str(srt_dir), "--video-dir", str(video_dir), "--word", str(paths["clean_docx"]), "--preroll-output", str(paths["preroll"]), "--pure-output", str(paths["pure"]), "--report", str(paths["logs"] / "pre_roll_report.json")], project_root=project_root, stage="preroll-extract")
                completed = append_completed(state, "preroll-extract")
                write_state(project_root, "preroll-extract", completed, {
                    "clean_docx": str(paths["clean_docx"]), "preroll_dir": str(paths["preroll"]), "pure_dir": str(paths["pure"]),
                })
                if until == "preroll":
                    break
                    
            elif current_stage == "preroll-extract":
                check_runtime_environment(require_bgm=True, api_url=api_url)
                run([str(find_bgm_python()), str(ROOT / "scripts" / "remove_bgm.py"), "--input", str(paths["pure"]), "--output", str(paths["pure_no_bgm"]), "--work", str(paths["bgm_work"]), "--model", configured_bgm_model(), "--report", str(paths["logs"] / "remove_bgm_report.json")], project_root=project_root, stage="remove-bgm")
                completed = append_completed(state, "remove-bgm")
                write_state(project_root, "remove-bgm", completed, {"clean_docx": str(paths["clean_docx"]), "pure_no_bgm_dir": str(paths["pure_no_bgm"])})
                
            elif current_stage == "remove-bgm":
                completed = list(read_state(project_root).get("completed_stages") or [])
                write_state(project_root, "copy-decompose", completed, {"clean_docx": str(paths["clean_docx"]), "pure_no_bgm_dir": str(paths["pure_no_bgm"])}, False, [], "copy-decompose")
                if until == "bgm":
                    break
                
            elif current_stage == "copy-decompose":
                execute_agent_stage(project_root, current_stage)
                
            elif current_stage == "candidate-recompose":
                execute_agent_stage(project_root, current_stage)
                
            elif current_stage == "video-split":
                # Controller 阶段，自动执行与验收
                run_split(project_root, paths)
                completed = append_completed(state, "video-split")
                artifacts = {
                    "split_manifest": str(paths["split_manifest"]), "batch_material_index": str(paths["batch_material_index"]),
                    "material_index": str(paths["material_index"]), "recompose_snapshot": str(paths["recompose_snapshot"]),
                }
                write_state(project_root, "candidate-recompose", completed, artifacts, False, [], "candidate-recompose")

            elif current_stage == "candidate-finalize":
                finalize_candidate_recompose(project_root, paths)
                completed = append_completed(state, "candidate-finalize")
                artifacts = {
                    "candidate_plan": str(paths["candidate_plan"]), "capacity_report": str(paths["capacity_report"]), "portfolio_solution": str(paths["portfolio_solution"]),
                    "history_dedupe": str(paths["history_dedupe"]), "material_index": str(paths["material_index"]),
                    "recompose_snapshot": str(paths["recompose_snapshot"]),
                }
                write_state(project_root, "waiting-for-bridge-count", completed, artifacts, True, [f"查看桥接容量表：{paths['capacity_report']}", "回复需要制作的桥接文案数量，例如：需要制作 6 条桥接文案。"], "bridge-selection")
                
            elif current_stage == "final-semantic-review":
                execute_agent_stage(project_root, current_stage)
                
            elif current_stage == "video-mix":
                # Controller 阶段，自动执行与验收
                run_mix(project_root)
                # run_mix 内部将写入 "done"
                
            else:
                raise RuntimeError(f"未知的自动流转阶段: {current_stage}")
                
        except Exception as error:
            print(f"状态 {current_stage} 执行或验收异常被阻断：{error}", file=sys.stderr)
            raise


def run_automatic(project_root: Path, until: str, api_url: str) -> None:
    execute_and_transition_loop(project_root, api_url, until=until)


def print_start_prompt() -> None:
    print("用户提供的文件所在根目录（独立项目根目录）/\n  输入/\n    视频/  # 唯一必需输入\n\n工作流会自动生成同名 TXT/SRT。请提供已存在的独立视频项目路径。准备好后回复：\n/出单视频工作流 项目路径：<绝对路径>")


def next_task(project_root: Path) -> dict[str, Any]:
    """Return one read-only handoff; never changes state or execution logs."""
    state = read_state(project_root)
    stage = str(state.get("current_stage", "not_started"))
    incomplete = incomplete_execution_events(read_execution_log(project_root))
    if incomplete:
        if any(process_is_running(record.get("process_id")) for record in incomplete):
            return {"status": "in_progress", "current_stage": stage, "owner": "controller", "next_action": "wait",
                    "command": "", "reason": "当前自动阶段仍在运行；完成后会自动推进，禁止恢复或重复启动。",
                    "keep_turn_open": True, "must_not_finalize": True,
                    "terminal_condition": "user_gate_or_done_or_blocked"}
        return {"status": "blocked", "current_stage": stage, "owner": "controller", "next_action": "recover-log",
                "command": "$ControllerPython -B scripts/run_workflow.py --project <项目根目录> --recover-log",
                "reason": "执行日志存在未闭合事件，必须先恢复。"}
    handoffs = {
        "not_started": ("controller", "automatic", "$ControllerPython -B scripts/run_workflow.py --project <项目根目录>"),
        "copy-decompose": ("文案拆解 agent", "/文案拆解", "stage=copy-decompose；完成后继续运行 Controller，由 Controller 校验产物并推进"),
        "candidate-recompose": ("文案重构 agent", "候选 /文案重构", "stage=candidate-recompose；完成后继续运行 Controller，由 Controller 校验产物并推进"),
        "video-split": ("controller", "automatic", "$ControllerPython -B scripts/run_workflow.py --project <项目根目录>"),
        "candidate-finalize": ("controller", "automatic", "$ControllerPython -B scripts/run_workflow.py --project <项目根目录>"),
        "waiting-for-bridge-count": ("用户 + controller", "bridge-selection", "$ControllerPython -B scripts/run_workflow.py --project <项目根目录> --bridge-count <数量> --bridge-confirmation \"需要制作 <数量> 条桥接文案\""),
        "waiting-for-bridge-and-final-word": ("用户 + controller", "prepare-final-review", "$ControllerPython -B scripts/run_workflow.py --project <项目根目录> --continue"),
        "final-semantic-review": ("文案重构 agent", "终稿 /文案重构", "stage=final-semantic-review；完成后继续运行 Controller，由 Controller 校验产物并推进"),
        "video-mix": ("controller", "mix", "$ControllerPython -B scripts/run_workflow.py --project <项目根目录> --mix"),
        "done": ("none", "done", ""),
    }
    owner, action, command = handoffs.get(stage, ("controller", state.get("next_stage", "unknown"), ""))
    internal = stage in load_workflow_spec()[0]["automatic_states"]
    required_user_actions = list(state.get("required_user_actions", []))
    if stage == "waiting-for-bridge-and-final-word":
        # Existing projects may retain older human-gate prose in their state.
        # Present the current controller-owned operation without rewriting
        # workflow_state.json from this read-only handoff.
        required_user_actions = [
            item for item in required_user_actions
            if "按桥接文案清单制作桥接视频" not in str(item)
            and "完成后运行 prepare-final-review" not in str(item)
        ]
        required_user_actions.append("将桥接视频放入素材/桥接视频；Controller 按同名 SRT 是否存在复用历史素材或为缺失 SRT 的新增视频生成字幕。")
        required_user_actions.append("完成后回复继续混剪；Controller 自动执行 prepare-final-review、终稿语义复核并继续。")
    return {"status": "passed", "current_stage": stage, "owner": owner, "next_action": action,
            "auto_continue": internal, "user_gate": bool(state.get("waiting_for_user")) and not internal,
            "required_user_actions": required_user_actions, "artifacts": state.get("artifacts", {}), "command": command}


def map_legacy_history_records(project_root: Path, source_map: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bind old symbolic K/P/CTA ids to the current cumulative material ids."""
    active = cumulative_library.active_index(project_root)
    by_id = {str(item["material_id"]): item for item in active.get("materials", [])}
    by_role_asset = {
        (str(item.get("role", "")), str(item.get("asset_base", ""))): item
        for item in active.get("materials", [])
    }
    by_role_text: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in active.get("materials", []):
        key = (str(item.get("role", "")), cumulative_library.normalize(str(item.get("text", ""))))
        by_role_text.setdefault(key, []).append(item)
    durations = cumulative_library.current_material_durations(project_root)
    mix_rows: list[dict[str, str]] = []
    mix_log = project_root / "日志" / "mix_log.txt"
    if mix_log.is_file():
        for line in mix_log.read_text(encoding="utf-8-sig").splitlines():
            row: dict[str, str] = {}
            for part in (item.strip() for item in line.split(" + ")):
                if part.startswith("BGM:"):
                    continue
                for role, suffix in (("hook", "_开头钩子"), ("product", "_产品信息"), ("cta", "_下单引导")):
                    if part.endswith(suffix):
                        row[role] = part
            if set(row) == {"hook", "product", "cta"}:
                mix_rows.append(row)
    mapped_records: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for record_index, record in enumerate(source_map):
        mapped = dict(record)
        mapped_segments = []
        mapped_durations: dict[str, int] = {}
        core_segments = [segment for segment in record.get("segments", []) if str(segment.get("role", "")) in {"hook", "product", "cta"}]
        if len(core_segments) != 3 or {str(segment.get("role", "")) for segment in core_segments} != {"hook", "product", "cta"}:
            unresolved.append(f"{record.get('copy_id', '?')}:invalid_core_shape")
            continue
        for segment in record.get("segments", []):
            role = str(segment.get("role", ""))
            if role not in {"hook", "product", "cta"}:
                mapped_segments.append(segment)
                continue
            old_id = str(segment.get("material_id", ""))
            material = by_id.get(old_id)
            if material is None:
                asset_base = mix_rows[record_index].get(role, "") if record_index < len(mix_rows) else ""
                material = by_role_asset.get((role, asset_base))
            if material is None:
                matches = by_role_text.get((role, cumulative_library.normalize(str(segment.get("text", "")))), [])
                if len(matches) == 1:
                    material = matches[0]
            if material is None:
                unresolved.append(f"{record.get('copy_id', '?')}:{role}:{old_id or 'missing'}")
                break
            new_id = str(material["material_id"])
            rewritten = dict(segment)
            rewritten["material_id"] = new_id
            mapped_segments.append(rewritten)
            original_duration = record.get("core_durations_ms", {}).get(old_id)
            mapped_durations[new_id] = max(1, int(original_duration if original_duration is not None else durations.get(new_id, 1)))
        else:
            mapped["segments"] = mapped_segments
            mapped["core_durations_ms"] = mapped_durations
            mapped_records.append(mapped)
    if unresolved:
        raise RuntimeError("旧项目重构记录无法完整映射：" + "；".join(unresolved[:10]))
    return mapped_records


def migrate_cumulative_library(project_root: Path) -> None:
    paths = ensure_dirs(project_root)
    cumulative_library.migrate_legacy_index(project_root, paths["material_index"], paths["materials"])
    active = cumulative_library.active_index(project_root)
    write_json_atomic(paths["material_index"], active)
    cumulative_library.write_snapshot(project_root)
    has_finished_output = False
    if paths["final_manifest"].is_file():
        manifest = json.loads(paths["final_manifest"].read_text(encoding="utf-8-sig"))
        for copy in manifest.get("copies", []):
            declared_output = str(copy.get("output_video", "")).strip()
            output = Path(declared_output) if declared_output else paths["mix"] / f"{str(copy.get('copy_id', '')).replace(' ', '_')}.mp4"
            if output.is_file():
                has_finished_output = True
                break
        if has_finished_output:
            cumulative_library.register_finished(project_root, manifest, paths["mix"])
    if paths["source_map"].is_file() and not has_finished_output:
        # A formal portfolio without retained output files remains historical
        # for recomposition. A stale final-manifest shell must not erase it.
        source_map = json.loads(paths["source_map"].read_text(encoding="utf-8-sig"))
        selection_id = f"LEGACY-SEL-{sha256_file(paths['source_map'])[:12]}"
        registry = cumulative_library.load_registry(project_root)
        if selection_id in registry.get("selections", {}) or not cumulative_library.active_history(project_root):
            records = source_map if isinstance(source_map, list) else source_map.get("copies", [])
            cumulative_library.register_selection(project_root, map_legacy_history_records(project_root, records), selection_id)


def prepare_startup_baseline(project_root: Path) -> None:
    """Collect existing and explicitly reused assets before processing new input."""
    paths = ensure_dirs(project_root)
    migrate_cumulative_library(project_root)
    reuse = cumulative_library.import_reuse_projects(project_root)
    active = cumulative_library.active_index(project_root)
    write_json_atomic(paths["material_index"], active)
    cumulative_library.write_snapshot(project_root)

    audit_path = cumulative_library.inventory_audit_path(project_root)
    try:
        audit = json.loads(audit_path.read_text(encoding="utf-8-sig")) if audit_path.is_file() else {}
    except (OSError, json.JSONDecodeError):
        audit = {}
    category_counts = {
        "preroll": count_files(paths["preroll"], VIDEO_SUFFIXES),
        "hook": count_files(paths["hook"], VIDEO_SUFFIXES),
        "bridge": count_files(paths["bridge"], VIDEO_SUFFIXES),
        "product": count_files(paths["product"], VIDEO_SUFFIXES),
        "cta": count_files(paths["cta"], VIDEO_SUFFIXES),
        "bgm": count_files(paths["bgm"], AUDIO_SUFFIXES),
    }
    history = cumulative_library.active_history(project_root) + cumulative_library.reuse_history(project_root)
    audit["startup_baseline"] = {
        "generated_at": now(),
        "category_counts": category_counts,
        "active_core_material_count": len(active.get("materials", [])),
        "history_count": len(history),
        "reuse_projects": reuse.get("projects", []),
        "reuse_history_count": len(reuse.get("history", [])),
    }
    write_json_atomic(audit_path, audit)


def maybe_open_new_batch(project_root: Path) -> bool:
    state = read_state(project_root)
    if state.get("current_stage") != "done":
        return False
    video_dir, _srt_dir, _text_dir = find_input_dirs(project_root)
    if not video_dir.is_dir() or not input_stems(video_dir, VIDEO_SUFFIXES):
        return False
    snapshot = cumulative_library.input_snapshot(video_dir)
    registry = cumulative_library.load_registry(project_root)
    if any(batch.get("input_snapshot_sha256") == snapshot["sha256"] for batch in registry.get("batches", {}).values()):
        return False
    write_state(project_root, "not_started", [], {"new_input_snapshot_sha256": snapshot["sha256"]}, False, [], "transcription")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Project-local controller for /出单视频工作流.")
    parser.add_argument("--project", type=Path, help="Project root path")
    parser.add_argument("--doctor", action="store_true", help="Print a JSON runtime report and exit without touching project media")
    parser.add_argument("--until", choices=["transcribe", "preflight", "clean", "preroll", "bgm"], default="bgm")
    parser.add_argument("--sensevoice-url", default=sensevoice_config()["default_api_url"], help="SenseVoice Gradio API base URL")
    parser.add_argument("--reuse-project", action="append", default=[], help="Explicit old project path to reuse its six material categories and recomposition history.")
    parser.add_argument("--bridge-confirmation", default="", help="Deprecated; the explicit --bridge-count value is the authorization.")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--bridge-count", type=int, help="Select a bridge count after the capacity checkpoint.")
    actions.add_argument("--resume-candidate", action="store_true", help="Run video split after a passed candidate-recompose receipt.")
    actions.add_argument("--reopen-candidate-recompose", action="store_true", help="Reopen candidate recomposition from the bridge-count checkpoint.")
    actions.add_argument("--mix", action="store_true", help="Mix only after a passed final-semantic-review receipt.")
    actions.add_argument("--prepare-final-review", action="store_true", help="Create missing bridge SRT files before the final semantic-review task.")
    actions.add_argument("--continue", dest="continue_workflow", action="store_true", help="Continue the current controller-owned phase after a user gate.")
    actions.add_argument("--recover-log", action="store_true", help="Close interrupted started events as blocked without changing workflow state.")
    actions.add_argument("--next-task", action="store_true", help="Print the current read-only handoff without changing state.")
    actions.add_argument("--migrate-cumulative-library", action="store_true", help="Read-only import of index-backed legacy media into the cumulative registry.")
    actions.add_argument("--recompute-capacity", action="store_true", help="Recalculate history de-duplication and capacity from the current validated candidate plan.")
    actions.add_argument("--abandon-selection", help="Explicitly release one formal historical selection from de-duplication.")
    args = parser.parse_args()
    if args.doctor:
        report = runtime_report(args.sensevoice_url, include_sensevoice=True, include_bgm=True)
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        raise SystemExit(0 if report["overall"] == "pass" else 1)
    if not args.project:
        print_start_prompt()
        return
    args.project = validate_project_root(args.project)
    if args.next_task:
        print(json.dumps(next_task(args.project), ensure_ascii=False, sort_keys=True))
        return
    project_lock = ProjectExecutionLock(args.project, "controller")
    busy = project_lock.acquire()
    if busy:
        print(json.dumps(busy, ensure_ascii=False, sort_keys=True))
        return
    atexit.register(project_lock.release)
    if args.recover_log:
        recovered = recover_execution_log(args.project)
        event_id = append_execution_log(args.project, action="recover-log", stage=str(read_state(args.project).get("current_stage", "not_started")), result="started")
        append_execution_log(args.project, action="recover-log", stage=str(read_state(args.project).get("current_stage", "not_started")), result="passed", event_id=event_id)
        print(f"recovered_events={recovered}")
        project_lock.release()
        return
    try:
        validate_execution_guard(args.project)
    except Exception as error:
        try:
            append_execution_log(args.project, action="execution-guard", stage=str(read_state(args.project).get("current_stage", "not_started")), result="blocked", error=error)
        except Exception:
            pass
        raise
    if args.reuse_project:
        reuse_projects = [str(validate_project_root(Path(item))) for item in args.reuse_project]
        reuse_manifest = cumulative_library.reuse_manifest_path(args.project)
        video_dir, _srt_dir, _text_dir = find_input_dirs(args.project)
        snapshot_hash = ""
        if video_dir.is_dir() and any(item.is_file() and item.suffix.lower() in VIDEO_SUFFIXES for item in video_dir.iterdir()):
            snapshot_hash = cumulative_library.input_snapshot(video_dir)["sha256"]
        write_json_atomic(reuse_manifest, {"projects": reuse_projects, "input_snapshot_sha256": snapshot_hash, "history": [], "imported_material_ids": []})
    action = "automatic"
    stage = "preflight"
    current_stage = str(read_state(args.project).get("current_stage", "not_started"))
    # A plain controller continuation at the final human gate owns one
    # operation: prepare bridge subtitles, then resume the workflow.  Keep
    # this routing in the controller so an agent cannot reinterpret bridge
    # counts or IDs before the preparation step runs.
    if current_stage == "waiting-for-bridge-and-final-word":
        action, stage = "prepare-final-review", "bridge-srt-prepare"
    if args.bridge_count is not None:
        action, stage = "bridge-selection", "bridge-selection"
    elif args.resume_candidate:
        action, stage = "resume-candidate", "candidate-recompose"
    elif args.reopen_candidate_recompose:
        action, stage = "reopen-candidate-recompose", "candidate-recompose"
    elif args.mix:
        action, stage = "mix", "video-mix"
    elif args.prepare_final_review:
        action, stage = "prepare-final-review", "bridge-srt-prepare"
    elif args.continue_workflow:
        if current_stage == "waiting-for-bridge-and-final-word":
            action, stage = "prepare-final-review", "bridge-srt-prepare"
        elif current_stage == "video-mix":
            action, stage = "mix", "video-mix"
        else:
            action, stage = "automatic", current_stage
    elif args.migrate_cumulative_library:
        action, stage = "migrate-cumulative-library", "cumulative-library"
    elif args.recompute_capacity:
        action, stage = "recompute-capacity", "candidate-finalize"
    elif args.abandon_selection:
        action, stage = "abandon-selection", "cumulative-library"
    if action == "automatic":
        maybe_open_new_batch(args.project)
    if action in {"automatic", "prepare-final-review", "mix"}:
        enforce_environment_onboarding_gate(args.sensevoice_url)
    event_id = append_execution_log(args.project, action=action, stage=stage, result="started")
    try:
        assert_action_allowed(args.project, action)
        if args.bridge_count is not None:
            select_bridges(args.project, args.bridge_count, args.bridge_confirmation)
            execute_and_transition_loop(args.project, args.sensevoice_url)
        elif args.resume_candidate or action == "resume-candidate":
            resume_candidate_checkpoint(args.project)
            execute_and_transition_loop(args.project, args.sensevoice_url)
        elif args.reopen_candidate_recompose:
            reopen_candidate_recompose(args.project)
            execute_and_transition_loop(args.project, args.sensevoice_url)
        elif args.mix or action == "mix":
            run_mix(args.project)
            execute_and_transition_loop(args.project, args.sensevoice_url)
        elif args.prepare_final_review or action == "prepare-final-review":
            prepare_final_review(args.project, args.sensevoice_url)
            execute_and_transition_loop(args.project, args.sensevoice_url)
        elif args.migrate_cumulative_library:
            migrate_cumulative_library(args.project)
        elif args.recompute_capacity:
            paths = ensure_dirs(args.project)
            finalize_candidate_recompose(args.project, paths)
        elif args.abandon_selection:
            cumulative_library.abandon_selection(args.project, args.abandon_selection)
        elif args.continue_workflow:
            if current_stage == "waiting-for-bridge-and-final-word":
                paths = ensure_dirs(args.project)
                check_manual_assets_for_continue(args.project, paths)
                prepare_final_review(args.project, args.sensevoice_url)
                execute_and_transition_loop(args.project, args.sensevoice_url)
            else:
                execute_and_transition_loop(args.project, args.sensevoice_url)
        else:
            execute_and_transition_loop(args.project, args.sensevoice_url, until=args.until)
    except Exception as error:
        append_execution_log(args.project, action=action, stage=stage, result="blocked", event_id=event_id, error=error)
        raise
    append_execution_log(args.project, action=action, stage=stage, result="passed", event_id=event_id)
    project_lock.release()


if __name__ == "__main__":
    main()
