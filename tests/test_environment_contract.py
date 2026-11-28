"""Regression tests for the environment-onboarding contract."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api_probe = load_module("probe_sensevoice_api", ROOT / "scripts" / "probe_sensevoice_api.py")
report_writer = load_module("write_environment_report", ROOT / "scripts" / "write_environment_report.py")


def attempt_id(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()[:32]


def launcher_evidence(repo: Path) -> dict:
    executable = (repo / "fixture-tools" / "python.exe").resolve()
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.touch(exist_ok=True)
    return {
        "executable": str(executable), "base_executable": str(executable),
        "python_version": "3.11.9", "os": "Windows", "architecture": "X64",
        "stable_base": True,
    }


def emit_context(repo: Path, profile: str, sense_root: Path | None, url: str, mode: str, label: str) -> dict:
    return report_writer.emit_plan_context(
        repo, profile, sense_root, url, mode, attempt_id(label),
        launcher_probe=lambda _root: launcher_evidence(repo),
    )


def persist_report(report: dict, latest: Path, history: Path) -> dict:
    repo = Path(report["repo_root"])
    return report_writer.persist(
        report, latest, history, launcher_probe=lambda _root: launcher_evidence(repo)
    )


def lock_evidence(repo: Path, name: str) -> dict:
    path = (repo / name).resolve()
    return {
        "path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "required_count": 1, "hashed_requirements": 1, "hash_count": 1,
        "all_requirements_hashed": True, "mismatches": [], "included_files": [],
    }


def api_documents(*, mismatched: bool = False) -> tuple[dict, dict]:
    spec = json.loads((ROOT / "workflow_spec.json").read_text(encoding="utf-8-sig"))
    contract = spec["environment"]["sensevoice"]["api_contract"]
    names = list(contract["parameter_names"])
    if mismatched:
        names[-1] = "wrong_export_parameter"
    parameters = []
    for index, name in enumerate(names):
        parameter_type = {}
        if name == "language":
            parameter_type = {"type": "string", "enum": contract["language_choices"]}
        elif name == "export_formats":
            parameter_type = {"type": "array", "items": {"type": "string", "enum": contract["export_format_choices"]}}
        parameters.append({
            "parameter_name": name,
            "parameter_has_default": name != "files",
            "parameter_default": contract["parameter_defaults"].get(name),
            "component": contract["parameter_components"][index],
            "type": parameter_type,
        })
    endpoint = {
        "parameters": parameters,
        "returns": [
            {"component": component, "label": contract["return_labels"][index], "python_type": {"type": contract["return_python_types"][index]}}
            for index, component in enumerate(contract["return_components"])
        ],
        "api_visibility": contract["api_visibility"],
    }
    return (
        {"version": contract["gradio_version"], "api_prefix": "/gradio_api"},
        {"named_endpoints": {"/transcribe": endpoint}},
    )


class ApiServer:
    def __init__(self, mismatched: bool = False):
        config, info = api_documents(mismatched=mismatched)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                body = config if self.path == "/config" else info if self.path == "/gradio_api/info" else None
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                payload = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def make_report_repo(root: Path) -> tuple[Path, Path, Path, dict]:
    repo = root / "repo"
    identity = report_writer.current_host_identity()
    model_payload = b"fixture"
    model_sha256 = hashlib.sha256(model_payload).hexdigest()
    for relative in report_writer.PLAN_HASH_FILES:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"fixture:{relative}\n", encoding="utf-8")
    spec = {
        "workflow_version": "3.2.1",
        "schema_version": "1.2",
        "environment": {
            "pip_version": "26.1.2",
            "supported_architectures": [identity["architecture"]],
            "minimum_free_disk_gib": 5,
            "disk_requirements_gib": {
                "controller_create": 2, "sensevoice_create": 10,
                "sensevoice_model_cache": 5, "bgm_gpu_create": 10,
                "bgm_cpu_create": 8, "bgm_model_cache": 3,
            },
            "core_packages": {"python-docx": "1.2.0", "gradio_client": "2.5.0"},
            "sensevoice": {
                "packages": {"torch": "2.5.1", "torchaudio": "2.5.1"},
                "models": {},
                "exports": ["txt", "srt"],
                "api_name": "/transcribe",
                "api_contract": {
                    "gradio_version": "6.2.0", "parameter_names": ["files"],
                    "parameter_components": ["File"], "required_parameters": ["files"],
                    "parameter_defaults": {}, "language_choices": [], "export_format_choices": [],
                    "return_components": ["Textbox"], "return_labels": ["transcript"],
                    "return_python_types": ["str"], "api_visibility": "public",
                },
            },
            "bgm_gpu": {"audio-separator": "0.44.3", "onnxruntime-gpu": "1.27.0", "torch": "2.5.1+cu124"},
            "bgm_cpu": {"audio-separator": "0.44.3", "onnxruntime": "1.27.0", "torch": "2.13.0"},
            "bgm_model": "fixture.ckpt",
            "bgm_model_bytes": len(model_payload),
            "bgm_model_sha256": model_sha256,
            "ffmpeg_required_encoders": ["libx264", "aac"],
        },
    }
    (repo / "workflow_spec.json").write_text(json.dumps(spec), encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_fixture.py").write_text("# fixture\n", encoding="utf-8")
    wheelhouse = repo / "wheelhouse" / "sensevoice-cp311-win_amd64"
    wheelhouse.mkdir(parents=True)
    (wheelhouse / "fixture-1.0-py3-none-any.whl").write_bytes(b"fixture-wheel")
    (wheelhouse / "manifest.json").write_text("{}\n", encoding="utf-8")
    controller = repo / ".venv-controller" / "Scripts" / "python.exe"
    bgm = repo / ".venv-bgm" / "Scripts" / "python.exe"
    for python in (controller, bgm):
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_bytes(b"fixture")
    model_cache = repo / ".cache"
    model_cache.mkdir()
    (model_cache / spec["environment"]["bgm_model"]).write_bytes(model_payload)
    tools = repo / "fixture-tools"
    tools.mkdir()
    for executable in ("ffmpeg.exe", "ffprobe.exe"):
        (tools / executable).write_bytes(b"fixture")
    return repo, controller.resolve(), bgm.resolve(), spec


def valid_report(attempt_id: str, repo: Path, controller: Path, bgm: Path, spec: dict) -> dict:
    attempt_id = globals()["attempt_id"](attempt_id)
    api_contract = spec["environment"]["sensevoice"]["api_contract"]
    actual_contract = {
        "gradio_version": api_contract["gradio_version"], "api_name": spec["environment"]["sensevoice"]["api_name"],
        "parameter_names": api_contract["parameter_names"], "parameter_components": api_contract["parameter_components"],
        "required_parameters": api_contract["required_parameters"], "parameter_defaults": api_contract["parameter_defaults"],
        "language_choices": api_contract["language_choices"], "export_format_choices": api_contract["export_format_choices"],
        "required_exports_supported": spec["environment"]["sensevoice"]["exports"],
        "return_components": api_contract["return_components"], "return_labels": api_contract["return_labels"],
        "return_python_types": api_contract["return_python_types"], "api_visibility": api_contract["api_visibility"],
    }
    digest = hashlib.sha256(report_writer.canonical_bytes(actual_contract)).hexdigest()
    controller_probe = {
        "schema_version": "1.0", "status": "passed", "kind": "controller", "python_executable": str(controller),
        "python_version": "3.11.9", "pip_version": "26.1.2", "pip_check_exit_code": 0,
        "pip_check_output": "No broken requirements found.", "read_only": False,
        "packages": spec["environment"]["core_packages"],
        "lock": lock_evidence(repo, "requirements-core.lock.txt"),
        "imports": {"docx": "passed", "gradio_client": "passed"}, "errors": [],
    }
    bgm_probe = {
        "schema_version": "1.0", "status": "passed", "kind": "bgm-cpu", "python_executable": str(bgm),
        "python_version": "3.11.9", "pip_version": "26.1.2", "pip_check_exit_code": 0,
        "pip_check_output": "No broken requirements found.", "read_only": False,
        "packages": spec["environment"]["bgm_cpu"],
        "lock": lock_evidence(repo, "requirements-bgm-cpu.lock.txt"),
        "providers": ["CPUExecutionProvider"], "cuda_available": False, "torch_cuda": None,
        "model_cache": str(repo / ".cache"), "model_ready": True,
        "model_load_requested": True, "model_loaded": True,
        "model_bytes": spec["environment"]["bgm_model_bytes"],
        "model_sha256": spec["environment"]["bgm_model_sha256"],
        "expected_model_bytes": spec["environment"]["bgm_model_bytes"],
        "expected_model_sha256": spec["environment"]["bgm_model_sha256"], "deferred_checks": [], "errors": [],
    }
    host = {**report_writer.current_host_identity(), "powershell_version": "5.1"}
    host["fingerprint_sha256"] = report_writer.host_fingerprint(host)
    plan_hashes = report_writer.build_plan_hashes(repo)
    plan_context_sha256 = report_writer.emit_plan_context(
        repo, "remote", None, "https://asr.example.test", "not_applicable", attempt_id,
        launcher_probe=lambda _root: launcher_evidence(repo),
    )["plan_context_sha256"]
    checks = [
        {"name": "project_root", "status": "pass", "detail": str(repo)},
        {"name": "workflow_contract", "status": "pass", "detail": {"workflow_version": "3.2.1", "schema_version": "1.2", "workflow_spec_sha256": plan_hashes["workflow_spec.json"]}},
        {"name": "sensevoice_profile_mode", "status": "pass", "detail": {"profile": "remote", "mode": "Any", "rule": "local requires Gpu/Cpu; remote requires Any"}},
        {"name": "host_platform", "status": "pass", "detail": {"os": host["os"], "architecture": host["architecture"], "powershell_version": "5.1", "supported_architectures": spec["environment"]["supported_architectures"], "supported": True}},
        {"name": "disk_space", "status": "pass", "detail": {"drives": [{"drive": str(repo.anchor), "free_gib": 100, "required_gib": 5}]}},
        {"name": "controller_environment", "status": "pass", "detail": {"selected_python": str(controller), "probe": controller_probe, "rejected_candidates": [], "system_python_allowed": False}},
        {"name": "sensevoice_source", "status": "skip", "detail": "remote_profile"},
        {"name": "sensevoice_environment", "status": "skip", "detail": {"profile": "remote", "local_runtime_required": False}},
        {"name": "sensevoice_local_service_smoke", "status": "skip", "detail": "remote_profile"},
        {"name": "sensevoice_api_contract", "status": "pass", "detail": {"schema_version": "1.0", "status": "passed", "error_code": "", "api_url": "https://asr.example.test", "api_name": "/transcribe", "gradio_version": "6.2.0", "contract_sha256": digest, "expected_contract_sha256": digest, "parameter_count": 1, "return_count": 1, "required_exports": ["txt", "srt"], "mismatches": [], "actual_contract": actual_contract}},
        {"name": "gradio_client_handshake", "status": "pass", "detail": {"schema_version": "1.0", "status": "passed", "api_url": "https://asr.example.test", "api_name": "/transcribe", "parameter_count": 1, "return_count": 1}},
        {"name": "ffmpeg_encoders", "status": "pass", "detail": {"executable": str(repo / "fixture-tools" / "ffmpeg.exe"), "required": ["libx264", "aac"], "libx264": True, "aac": True}},
        {"name": "ffprobe", "status": "pass", "detail": str(repo / "fixture-tools" / "ffprobe.exe")},
        {"name": "project_root_write", "status": "pass", "detail": "write_delete_ok"},
        {"name": "sensevoice_root_write", "status": "skip", "detail": "remote_profile"},
        {"name": "bgm_gpu", "status": "skip", "detail": {"reason": "cpu_ready_gpu_optional", "rejected_candidates": []}},
        {"name": "bgm_cpu", "status": "pass", "detail": {"selected_python": str(bgm), "probe": bgm_probe, "rejected_candidates": []}},
        {"name": "bgm_ready", "status": "pass", "detail": {"gpu": False, "cpu": True, "requested_mode": "Cpu", "provisional": False, "selected_python": str(bgm), "model": spec["environment"]["bgm_model"]}},
    ]
    report = {
        "schema_version": "2.1",
        "attempt_id": attempt_id,
        "deployment_profile": "environment-onboarding",
        "status": "passed",
        "started_at_utc": "2026-07-14T00:00:00Z",
        "completed_at_utc": "2026-07-14T00:01:00Z",
        "repo_root": str(repo),
        "launcher": launcher_evidence(repo)["executable"],
        "workflow": {"version": "3.2.1", "spec_sha256": plan_hashes["workflow_spec.json"], "access_instruction_sha256": plan_hashes["项目接入指令.txt"]},
        "host": host,
        "sensevoice": {"profile": "remote", "root": None, "api_url": "https://asr.example.test", "requested_mode": "not_applicable", "local_runtime_ready": False, "local_runtime_mode": "not_applicable", "service_mode": "remote", "service_origin": "remote", "api_contract_sha256": digest, "process_id": None},
        "resources": {
            "disk_drives": [{
                "drive": str(Path(repo.anchor)), "free_before_gib": 100,
                "free_after_gib": 100, "required_gib": 5.0, "reserve_gib": 5.0,
                "requirement_keys": [],
                "purposes": ["bgm_cpu_environment", "bgm_model_cache", "controller_environment", "project_root"],
                "paths": sorted({str(repo.resolve()), str(controller.parent.parent), str(bgm.parent.parent), str((repo / ".cache").resolve())}, key=str.casefold),
                "status": "passed",
            }],
            "write_probe": {"repo_root": "passed", "sensevoice_root": "not_applicable"},
            "network_required": False, "network_result": "not_required",
            "network_evidence": [], "dependency_source": "reused_only",
            "gpu": {"required": False, "result": "not_required", "nvidia_smi": "not_required", "device": None, "driver_version": None},
        },
        "plan_hashes": plan_hashes,
        "plan_context_sha256": plan_context_sha256,
        "steps": [],
        "environments": {"controller": {"path": str(controller.parent.parent), "python": str(controller), "probe": controller_probe, "action": "reused_ready"}, "sensevoice": None, "bgm_gpu": None, "bgm_cpu": {"path": str(bgm.parent.parent), "python": str(bgm), "probe": bgm_probe, "action": "reused_ready"}, "selected_bgm": "cpu"},
        "operations": {"bootstrap": None, "sensevoice_start": None},
        "doctor": {"overall": "pass", "exit_code": 0, "result": {"schema_version": "2.0", "attempt_id": attempt_id, "timestamp_utc": "2026-07-14T00:00:30Z", "project_root": str(repo), "environment_root": str(repo), "workflow_version": "3.2.1", "workflow_spec_sha256": plan_hashes["workflow_spec.json"], "sensevoice_profile": "remote", "sensevoice_mode": "Any", "sensevoice_url": "https://asr.example.test", "modelscope_cache": None, "bgm_model_cache": str(repo / ".cache"), "acceptance_mode": "strict", "acceptance_eligible": True, "requirements": {"require_sensevoice": True, "require_bgm": True, "bgm_mode": "Cpu", "no_write_probe": False, "allow_system_python": False}, "overall": "pass", "selected": {"controller_python": str(controller), "sensevoice_python": None, "bgm_gpu_python": None, "bgm_cpu_python": str(bgm), "bgm_python": str(bgm), "api_contract_sha256": digest}, "checks": checks, "next_action": "none"}},
        "tests": {"passed": 1, "failed": 0, "skipped": 0, "exit_code": 0},
        "failure": None,
        "next_action": "none",
    }
    baseline = json.loads(json.dumps(report["doctor"]["result"]))
    baseline.update(
        acceptance_mode="read_only_baseline",
        acceptance_eligible=False,
        requirements={"require_sensevoice": True, "require_bgm": True, "bgm_mode": "Cpu", "no_write_probe": True, "allow_system_python": False},
        overall="warn",
        next_action="Run strict doctor after environment resolution.",
    )
    next(item for item in baseline["checks"] if item["name"] == "controller_environment")["status"] = "warn"
    report["steps"] = [
        {"name": "read_only_baseline", "status": "observed", "exit_code": 2, "result": baseline},
        *[{"name": name, "status": "passed", "exit_code": 0} for name in sorted(report_writer.REQUIRED_PASSED_STEPS - {"read_only_baseline"})],
    ]
    return report


class EnvironmentContractTests(unittest.TestCase):
    def test_real_contract_shape_is_locked_in_workflow_spec(self):
        spec = json.loads((ROOT / "workflow_spec.json").read_text(encoding="utf-8-sig"))
        contract = spec["environment"]["sensevoice"]["api_contract"]
        self.assertEqual(contract["parameter_names"], ["files", "language", "keep_tags", "enable_diarization", "include_speaker", "custom_dir", "export_formats"])
        self.assertEqual(len(contract["return_components"]), 7)
        self.assertIn("SRT 字幕内容", contract["return_labels"])
        self.assertEqual(spec["environment"]["controller_python"], ">=3.11,<3.12")

    def test_static_api_probe_passes_exact_contract_without_media(self):
        with ApiServer() as url:
            result = api_probe.probe(url, ROOT / "workflow_spec.json", timeout=2)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["contract_sha256"], result["expected_contract_sha256"])
        self.assertEqual(result["parameter_count"], 7)
        self.assertEqual(result["return_count"], 7)

    def test_static_api_probe_rejects_same_endpoint_with_wrong_shape(self):
        with ApiServer(mismatched=True) as url:
            result = api_probe.probe(url, ROOT / "workflow_spec.json", timeout=2)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_code"], "contract_mismatch")
        self.assertIn("parameter_names", result["mismatches"])

    def test_report_writer_appends_history_and_chains_latest_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo, controller, bgm, spec = make_report_repo(root)
            latest, history = root / "latest.json", root / "history.jsonl"
            with mock.patch.object(report_writer, "ROOT", repo):
                persist_report(valid_report("attempt-0001", repo, controller, bgm, spec), latest, history)
                first_file_hash = report_writer.sha256_file(latest)
                second = persist_report(valid_report("attempt-0002", repo, controller, bgm, spec), latest, history)
            lines = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([item["attempt_id"] for item in lines], [attempt_id("attempt-0001"), attempt_id("attempt-0002")])
            self.assertEqual(second["previous_report_sha256"], first_file_hash)
            self.assertEqual(second["previous_history_sha256"], first_file_hash)
            self.assertEqual(json.loads(latest.read_text(encoding="utf-8"))["attempt_id"], attempt_id("attempt-0002"))

    def test_report_writer_retry_repairs_latest_without_duplicate_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo, controller, bgm, spec = make_report_repo(root)
            latest, history = root / "latest.json", root / "history.jsonl"
            report = valid_report("attempt-idempotent", repo, controller, bgm, spec)
            with mock.patch.object(report_writer, "ROOT", repo):
                first = persist_report(report, latest, history)
                latest.unlink()
                repaired = persist_report(report, latest, history)
            self.assertEqual(repaired["report_sha256"], first["report_sha256"])
            self.assertEqual(len(history.read_text(encoding="utf-8").splitlines()), 1)
            self.assertEqual(json.loads(latest.read_text(encoding="utf-8"))["attempt_id"], attempt_id("attempt-idempotent"))

    def test_passed_report_cannot_hide_failed_doctor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo, controller, bgm, spec = make_report_repo(root)
            report = valid_report("attempt-invalid", repo, controller, bgm, spec)
            report["doctor"]["overall"] = "warn"
            with mock.patch.object(report_writer, "ROOT", repo):
                with self.assertRaisesRegex(ValueError, "strict doctor pass"):
                    report_writer.validate(report)

    def test_instruction_separates_onboarding_from_media_smoke(self):
        instruction = (ROOT / "项目接入指令.txt").read_text(encoding="utf-8-sig")
        self.assertIn("环境接入不读取或处理任何媒体文件", instruction)
        self.assertIn("setup_gpu.ps1", instruction)
        self.assertIn("doctor_gpu.ps1", instruction)
        self.assertIn("environment-gpu", instruction)
        self.assertNotIn("plan_context_sha256", instruction)

    @unittest.skipUnless(os.name == "nt", "PowerShell behavior is Windows-specific")
    def test_bootstrap_without_action_is_not_reported_as_passed(self):
        expected_attempt = "0123456789abcdef0123456789abcdef"
        result = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(ROOT / "scripts" / "bootstrap_env.ps1"),
                "-ProjectRoot", str(ROOT), "-EnvironmentRoot", str(ROOT),
                "-AttemptId", expected_attempt, "-BgmMode", "None",
            ],
            text=True,
            capture_output=True,
        )
        payload = json.loads([line for line in result.stdout.splitlines() if line.strip()][-1])
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload["status"], "no_changes")
        self.assertEqual(payload["attempt_id"], expected_attempt)

    @unittest.skipUnless(os.name == "nt", "PowerShell behavior is Windows-specific")
    def test_bootstrap_rejects_non_311_launcher_before_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "fake-python.cmd"
            fake.write_text('@echo {"version":"3.12.0","executable":"fake","valid":false}\n', encoding="utf-8")
            result = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "scripts" / "bootstrap_env.ps1"),
                    "-ProjectRoot", str(ROOT), "-EnvironmentRoot", str(ROOT),
                    "-PythonLauncher", str(fake), "-Controller",
                ],
                text=True,
                capture_output=True,
            )
        payload = json.loads([line for line in result.stdout.splitlines() if line.strip()][-1])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(payload["failure_stage"], "launcher_validation")
        self.assertEqual(payload["created_environment_paths"], [])

    @unittest.skipUnless(os.name == "nt", "PowerShell behavior is Windows-specific")
    def test_doctor_does_not_use_global_python_as_controller(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            for relative in (
                "workflow_spec.json", "scripts/probe_python_environment.py", "scripts/probe_sensevoice_api.py",
                "scripts/probe_gradio_client.py", "scripts/sensevoice_url.py",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / relative, target)
            result = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "scripts" / "doctor.ps1"),
                    "-ProjectRoot", str(root), "-EnvironmentRoot", str(root),
                    "-SenseVoiceProfile", "local", "-SenseVoiceMode", "Gpu", "-SenseVoiceRoot", str(root), "-NoWriteProbe",
                ],
                text=True,
                capture_output=True,
            )
        payload = json.loads([line for line in result.stdout.splitlines() if line.strip()][-1])
        controller = next(item for item in payload["checks"] if item["name"] == "controller_environment")
        self.assertEqual(controller["status"], "fail")
        self.assertIsNone(payload["selected"]["controller_python"])

    def test_automatic_until_checkpoints_are_resumable(self):
        workflow = load_module("run_workflow_environment_test", ROOT / "scripts" / "run_workflow.py")
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            video, srt, text = project / "输入" / "视频", project / "输入" / "srt", project / "输入" / "纯文本"
            for path in (video, srt, text):
                path.mkdir(parents=True, exist_ok=True)
            calls: list[str] = []

            def fake_transcription(root, _url):
                workflow.write_state(root, "transcription", ["transcription"])
                calls.append("transcription")

            def fake_preflight(_root):
                return paths, video, srt, text

            def fake_run(command, **_kwargs):
                command_text = " ".join(str(item) for item in command)
                if "clean_and_merge" in command_text:
                    calls.append("clean")
                elif "extract_pre_roll" in command_text:
                    calls.append("preroll")
                elif "remove_bgm" in command_text:
                    calls.append("bgm")

            with (
                mock.patch.object(workflow, "run_transcription", side_effect=fake_transcription),
                mock.patch.object(workflow, "preflight", side_effect=fake_preflight),
                mock.patch.object(workflow, "copy_texts"),
                mock.patch.object(workflow, "run", side_effect=fake_run),
                mock.patch.object(workflow, "check_runtime_environment"),
                mock.patch.object(workflow, "find_bgm_python", return_value=Path(sys.executable)),
            ):
                workflow.run_automatic(project, "clean", "http://127.0.0.1:7860")
                self.assertEqual(workflow.read_state(project)["current_stage"], "copy-cleaning")
                workflow.run_automatic(project, "preroll", "http://127.0.0.1:7860")
                self.assertEqual(workflow.read_state(project)["current_stage"], "preroll-extract")
                workflow.run_automatic(project, "bgm", "http://127.0.0.1:7860")
                self.assertEqual(workflow.read_state(project)["current_stage"], "copy-decompose")
            self.assertEqual(calls, ["transcription", "clean", "preroll", "bgm"])


if __name__ == "__main__":
    unittest.main()
