"""Small runtime gate for the trusted single-operator workflow.

The media controller needs one fact at execution time: the local GPU
SenseVoice API is usable. Environment installation is an explicit setup task;
runtime execution may start the already-installed service when it is down.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time
import uuid
from typing import Any

from sensevoice_url import normalize_url


def _last_json(stdout: str) -> dict[str, Any] | None:
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _probe(root: Path, api_url: str) -> dict[str, Any]:
    command = [
        sys.executable,
        "-B",
        str(root / "scripts" / "probe_sensevoice_api.py"),
        "--url",
        api_url,
        "--spec",
        str(root / "workflow_spec.json"),
    ]
    try:
        result = subprocess.run(command, cwd=root, text=True, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"status": "failed", "error": str(error)}
    payload = _last_json(result.stdout)
    if payload is None:
        return {"status": "failed", "error": result.stderr.strip() or "probe_returned_no_json"}
    if result.returncode != 0:
        payload["status"] = "failed"
    return payload


def _sensevoice_root(root: Path) -> Path:
    candidates = (
        root / "portable" / "source" / "SenseVoice",
        root.parent / "SenseVoice",
    )
    for candidate in candidates:
        if (candidate / "app.py").is_file():
            return candidate.resolve()
    raise RuntimeError("未找到本地 GPU SenseVoice 源码：portable/source/SenseVoice/app.py")


def _modelscope_cache(root: Path) -> Path:
    return (root / ".cache" / "modelscope").resolve()


def _start(root: Path, api_url: str) -> dict[str, Any]:
    start_script = root / "scripts" / "start_sensevoice.ps1"
    command = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(start_script),
        "-ProjectRoot",
        str(root),
        "-SenseVoiceRoot",
        str(_sensevoice_root(root)),
        "-SenseVoiceUrl",
        api_url,
        "-SenseVoiceMode",
        "Gpu",
        "-ModelScopeCache",
        str(_modelscope_cache(root)),
        "-AttemptId",
        uuid.uuid4().hex,
    ]
    try:
        result = subprocess.run(command, cwd=root, text=True, capture_output=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"SenseVoice 启动器执行失败：{error}") from error
    payload = _last_json(result.stdout)
    if result.returncode != 0 or not payload or payload.get("status") not in {"started", "already_running"}:
        detail = (payload or {}).get("error") or result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"SenseVoice GPU 服务启动失败：{detail}")
    return payload


def enforce_environment_onboarding_gate(
    repo_root: str | Path,
    api_url: str,
    current_python: str | Path,
) -> dict[str, Any]:
    """Probe local SenseVoice and self-start it when it is not reachable."""
    del current_python
    root = Path(repo_root).resolve(strict=True)
    expected_url = normalize_url(api_url)
    if not expected_url.startswith("http://127.0.0.1:"):
        raise RuntimeError("当前工作流只支持本机 GPU SenseVoice：必须使用 http://127.0.0.1:<port>。")

    probe = _probe(root, expected_url)
    started = None
    if probe.get("status") != "passed":
        started = _start(root, expected_url)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            probe = _probe(root, expected_url)
            if probe.get("status") == "passed":
                break
            time.sleep(2)
    if probe.get("status") != "passed":
        raise RuntimeError(f"SenseVoice GPU API contract 未通过：{probe.get('error') or probe}")
    return {"api_url": expected_url, "probe": probe, "service_start": started}
