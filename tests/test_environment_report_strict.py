"""Adversarial regression tests for strict environment report persistence."""

from __future__ import annotations

import copy
from contextlib import redirect_stdout
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_environment_contract import (
    attempt_id, emit_context, launcher_evidence, lock_evidence, make_report_repo,
    persist_report, report_writer, valid_report,
)


ROOT = Path(__file__).resolve().parents[1]


class StrictEnvironmentReportTests(unittest.TestCase):
    def fixture(self, directory: str, attempt: str = "strict-attempt-0001"):
        root = Path(directory)
        repo, controller, bgm, spec = make_report_repo(root)
        report = valid_report(attempt, repo, controller, bgm, spec)
        return root, repo, controller, bgm, spec, report

    def test_passed_report_requires_complete_current_plan_hash_whitelist(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            with mock.patch.object(report_writer, "ROOT", repo):
                report_writer.validate(report)
                missing = copy.deepcopy(report)
                missing["plan_hashes"].pop("scripts/run_workflow.py")
                with self.assertRaisesRegex(ValueError, "whitelist/drift mismatch"):
                    report_writer.validate(missing)
                drifted = copy.deepcopy(report)
                drifted["plan_hashes"]["workflow_spec.json"] = "f" * 64
                with self.assertRaisesRegex(ValueError, "whitelist/drift mismatch"):
                    report_writer.validate(drifted)

    def test_passed_report_rejects_cross_field_and_gate_forgery(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            cases = []
            doctor_url = copy.deepcopy(report)
            doctor_url["doctor"]["result"]["sensevoice_url"] = "https://other.example.test"
            cases.append((doctor_url, "conflicts with report"))
            stale_plan_context = copy.deepcopy(report)
            stale_plan_context["plan_context_sha256"] = "0" * 64
            cases.append((stale_plan_context, "approved plan context"))
            wrong_launcher = copy.deepcopy(report)
            wrong_launcher["launcher"] = str(repo / "other-python.exe")
            cases.append((wrong_launcher, "approved plan context"))
            no_tests = copy.deepcopy(report)
            no_tests["tests"]["passed"] = 0
            cases.append((no_tests, "successful tests"))
            strict_flag = copy.deepcopy(report)
            strict_flag["doctor"]["result"]["acceptance_eligible"] = False
            cases.append((strict_flag, "strict doctor pass"))
            baseline = copy.deepcopy(report)
            baseline["steps"][0].update(status="passed", exit_code=0)
            cases.append((baseline, "read_only_baseline"))
            unloaded_model = copy.deepcopy(report)
            unloaded_model["environments"]["bgm_cpu"]["probe"]["model_loaded"] = False
            next(item for item in unloaded_model["doctor"]["result"]["checks"] if item["name"] == "bgm_cpu")["detail"]["probe"]["model_loaded"] = False
            cases.append((unloaded_model, "content-verified and loaded"))
            bad_write = copy.deepcopy(report)
            bad_write["resources"]["write_probe"]["repo_root"] = "failed"
            cases.append((bad_write, "write probes"))
            duplicate_step = copy.deepcopy(report)
            duplicate_step["steps"].append(copy.deepcopy(duplicate_step["steps"][0]))
            cases.append((duplicate_step, "duplicate"))
            extra_step = copy.deepcopy(report)
            extra_step["steps"].append({"name": "untrusted_step", "status": "passed", "exit_code": 0})
            cases.append((extra_step, "step set is not exact"))
            missing_python = copy.deepcopy(report)
            missing = repo / ".venv-controller-missing" / "Scripts" / "python.exe"
            missing_python["environments"]["controller"]["python"] = str(missing)
            missing_python["environments"]["controller"]["probe"]["python_executable"] = str(missing)
            cases.append((missing_python, "existing absolute"))
            backup = repo / ".venv-controller.20260711.backup" / "Scripts" / "python.exe"
            backup.parent.mkdir(parents=True)
            backup.write_bytes(b"fixture")
            backup_python = copy.deepcopy(report)
            backup_python["environments"]["controller"]["path"] = str(backup.parent.parent)
            backup_python["environments"]["controller"]["python"] = str(backup)
            backup_python["environments"]["controller"]["probe"]["python_executable"] = str(backup)
            next(item for item in backup_python["doctor"]["result"]["checks"] if item["name"] == "controller_environment")["detail"].update(selected_python=str(backup), probe=backup_python["environments"]["controller"]["probe"])
            backup_python["doctor"]["result"]["selected"]["controller_python"] = str(backup)
            cases.append((backup_python, "allowed environment root"))
            hidden_skip = copy.deepcopy(report)
            next(item for item in hidden_skip["doctor"]["result"]["checks"] if item["name"] == "ffprobe")["status"] = "skip"
            cases.append((hidden_skip, "unexpected skips"))
            extra_doctor_check = copy.deepcopy(report)
            extra_doctor_check["doctor"]["result"]["checks"].append({"name": "untrusted_check", "status": "pass", "detail": "forged"})
            cases.append((extra_doctor_check, "doctor check set is not exact"))
            extra_baseline_check = copy.deepcopy(report)
            extra_baseline_check["steps"][0]["result"]["checks"].append({"name": "untrusted_check", "status": "pass", "detail": "forged"})
            cases.append((extra_baseline_check, "doctor check set is not exact"))
            baseline_host = copy.deepcopy(report)
            next(item for item in baseline_host["steps"][0]["result"]["checks"] if item["name"] == "host_platform")["detail"]["architecture"] = "Arm64"
            cases.append((baseline_host, "host/disk/profile/contract"))
            reversed_doctor_order = copy.deepcopy(report)
            reversed_doctor_order["steps"][0]["result"]["timestamp_utc"] = "2026-07-14T00:00:50Z"
            cases.append((reversed_doctor_order, "bound to this attempt"))
            broken_pip = copy.deepcopy(report)
            broken_pip["environments"]["controller"]["probe"]["pip_check_exit_code"] = 1
            next(item for item in broken_pip["doctor"]["result"]["checks"] if item["name"] == "controller_environment")["detail"]["probe"]["pip_check_exit_code"] = 1
            cases.append((broken_pip, "probe identity/runtime"))
            missing_model = copy.deepcopy(report)
            missing_model["environments"]["bgm_cpu"]["probe"]["model_cache"] = str(repo / "missing-model-cache")
            next(item for item in missing_model["doctor"]["result"]["checks"] if item["name"] == "bgm_cpu")["detail"]["probe"]["model_cache"] = str(repo / "missing-model-cache")
            cases.append((missing_model, "content-verified and loaded"))
            forged_api = copy.deepcopy(report)
            api_detail = next(item for item in forged_api["doctor"]["result"]["checks"] if item["name"] == "sensevoice_api_contract")["detail"]
            api_detail["actual_contract"]["parameter_names"] = ["wrong"]
            cases.append((forged_api, "API contract evidence"))
            with mock.patch.object(report_writer, "ROOT", repo):
                for candidate, message in cases:
                    with self.subTest(message=message):
                        with self.assertRaisesRegex(ValueError, message):
                            report_writer.validate(candidate)

    def test_unknown_root_nested_and_chain_fields_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            cases = []
            root_unknown = copy.deepcopy(report)
            root_unknown["token"] = "must-not-be-stored"
            cases.append((root_unknown, "report staging input contains unknown keys"))
            nested_unknown = copy.deepcopy(report)
            nested_unknown["resources"]["gpu"]["secret"] = "must-not-be-stored"
            cases.append((nested_unknown, "resources.gpu contains unknown keys"))
            probe_unknown = copy.deepcopy(report)
            probe_unknown["environments"]["controller"]["probe"]["api_token"] = "must-not-be-stored"
            cases.append((probe_unknown, "probe contains unknown keys"))
            chain_injected = copy.deepcopy(report)
            chain_injected["previous_report_sha256"] = "a" * 64
            cases.append((chain_injected, "report staging input contains unknown keys"))
            with mock.patch.object(report_writer, "ROOT", repo):
                for candidate, message in cases:
                    with self.subTest(message=message):
                        with self.assertRaisesRegex(ValueError, message):
                            report_writer.validate(candidate)

    def test_emit_plan_context_is_the_single_hash_and_path_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo, _, _, _ = make_report_repo(root)
            context = emit_context(repo, "remote", None, "https://asr.example.test", "not_applicable", "context-attempt")
            self.assertEqual(context["context_status"], "generated")
            self.assertNotIn("status", context)
            self.assertEqual(context["python_launcher"], launcher_evidence(repo)["executable"])
            self.assertEqual(context["attempt_id"], attempt_id("context-attempt"))
            self.assertEqual(context["staging_template"]["attempt_id"], context["attempt_id"])
            self.assertEqual(context["staging_template"]["launcher"], context["python_launcher"])
            self.assertEqual((context["sensevoice_url"], context["sensevoice_mode"]), ("https://asr.example.test", "not_applicable"))
            self.assertEqual(context["staging_template"]["sensevoice"]["api_url"], "https://asr.example.test")
            self.assertEqual(context["plan_hashes"], report_writer.build_plan_hashes(repo))
            self.assertEqual(context["per_host_latest"], str(report_writer.per_host_latest_path(repo.resolve(), context["host_fingerprint_sha256"])))
            self.assertEqual(context["history"], str(repo.resolve() / "日志" / "environment_deployment.jsonl"))
            self.assertEqual(set(context["required_step_names"]), report_writer.REQUIRED_PASSED_STEPS)
            copy_without_hash = dict(context)
            stored = copy_without_hash.pop("plan_context_sha256")
            copy_without_hash["staging_template"] = dict(copy_without_hash["staging_template"])
            self.assertEqual(copy_without_hash["staging_template"].pop("plan_context_sha256"), stored)
            self.assertEqual(stored, report_writer.hashlib.sha256(report_writer.canonical_bytes(copy_without_hash)).hexdigest())

    def test_schema_v21_accepts_fixture_and_rejects_unknown_nested_field(self):
        import jsonschema

        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            schema = json.loads((ROOT / "docs" / "environment-deployment.schema.json").read_text(encoding="utf-8-sig"))
            jsonschema.Draft202012Validator.check_schema(schema)
            jsonschema.Draft202012Validator(schema).validate(report)
            report["resources"]["disk_drives"][0]["untrusted"] = True
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.Draft202012Validator(schema).validate(report)

    def test_attempt_id_is_bound_to_context_doctors_and_operations(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            changed = copy.deepcopy(report)
            changed["attempt_id"] = attempt_id("different-attempt")
            changed["doctor"]["result"]["attempt_id"] = changed["attempt_id"]
            changed["steps"][0]["result"]["attempt_id"] = changed["attempt_id"]
            with mock.patch.object(report_writer, "ROOT", repo), self.assertRaisesRegex(ValueError, "approved plan context"):
                report_writer.validate(changed)
            operation = copy.deepcopy(report)
            operation["operations"]["bootstrap"] = {
                "attempt_id": attempt_id("wrong-operation"), "exit_code": 0,
                "status": "passed",
                "result": {"attempt_id": attempt_id("wrong-operation"), "status": "passed"},
            }
            with mock.patch.object(report_writer, "ROOT", repo), self.assertRaisesRegex(ValueError, "AttemptId"):
                report_writer.validate(operation)
            doctor = copy.deepcopy(report)
            doctor["doctor"]["result"]["attempt_id"] = attempt_id("wrong-doctor")
            with mock.patch.object(report_writer, "ROOT", repo), self.assertRaisesRegex(ValueError, "AttemptId"):
                report_writer.validate(doctor)

    def test_created_environment_requires_bootstrap_and_matching_disk_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            report["environments"]["controller"]["action"] = "create"
            disk = report["resources"]["disk_drives"][0]
            disk["requirement_keys"] = ["controller_create"]
            disk["required_gib"] = 7.0
            report["resources"]["dependency_source"] = "offline_cache"
            with mock.patch.object(report_writer, "ROOT", repo), self.assertRaisesRegex(ValueError, "bootstrap is required"):
                report_writer.validate(report)
            result = {
                "schema_version": "2.0", "status": "passed", "project_root": str(repo),
                "environment_root": str(repo), "workflow_version": report["workflow"]["version"],
                "attempt_id": report["attempt_id"],
                "launcher": {"executable": report["launcher"], "base_executable": report["launcher"], "version": "3.11.9", "stable_base": True, "venv_smoke": "passed"},
                "gpu_driver": None,
                "requests": {"controller": True, "sensevoice": False, "sensevoice_profile": "remote", "sensevoice_url": report["sensevoice"]["api_url"], "modelscope_cache": None, "bgm_model_cache": None, "sensevoice_mode": "Any", "warm_sensevoice_model": False, "bgm_mode": "None", "warm_model": False},
                "sensevoice_root": None, "modelscope_cache": None, "bgm_model_cache": None,
                "environments": {"controller": report["environments"]["controller"]},
                "preserved_stale_environments": [], "created_environment_paths": [report["environments"]["controller"]["path"]],
                "disk_checks": [{"purpose": "aggregate_prewrite", "purposes": ["launcher_venv_smoke", "controller_create", "post_install_reserve"], "drive": disk["drive"], "required_gib": 8.0, "free_gib": 100, "status": "passed"}],
                "api_contract_ready": True, "api_probe": {}, "next_step": "Run strict doctor.",
            }
            report["operations"]["bootstrap"] = {"attempt_id": report["attempt_id"], "exit_code": 0, "status": "passed", "result": result}
            with mock.patch.object(report_writer, "ROOT", repo):
                report_writer.validate(report)
                missing_request = copy.deepcopy(report)
                missing_request["operations"]["bootstrap"]["result"]["requests"].pop("controller")
                with self.assertRaisesRegex(ValueError, "missing fields"):
                    report_writer.validate(missing_request)
                missing_environment = copy.deepcopy(report)
                missing_environment["operations"]["bootstrap"]["result"]["environments"] = {}
                with self.assertRaisesRegex(ValueError, "missing fields"):
                    report_writer.validate(missing_environment)
                wrong_created = copy.deepcopy(report)
                wrong_created["operations"]["bootstrap"]["result"]["created_environment_paths"] = []
                with self.assertRaisesRegex(ValueError, "created paths"):
                    report_writer.validate(wrong_created)
            disk["free_after_gib"] = 4.9
            with mock.patch.object(report_writer, "ROOT", repo), self.assertRaisesRegex(ValueError, "disk evidence/budget mismatch"):
                report_writer.validate(report)

    def test_multidrive_resource_budget_and_live_reserve_are_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, repo, _, _, spec, report = self.fixture(directory)
            drive_a = report_writer.contract._canonical_drive(repo)
            drive_b = report_writer.contract._canonical_drive("D:\\cache")
            expected = {
                drive_a: {"paths": {str(repo.resolve())}, "purposes": {"project_root"}, "requirements": {"controller_create"}},
                drive_b: {"paths": {str(Path("D:\\cache").resolve())}, "purposes": {"bgm_model_cache"}, "requirements": {"bgm_model_cache"}},
            }
            report["resources"]["disk_drives"] = [
                {"drive": drive_a, "free_before_gib": 20, "free_after_gib": 6, "required_gib": 7, "reserve_gib": 5,
                 "requirement_keys": ["controller_create"], "purposes": ["project_root"], "paths": [str(repo.resolve())], "status": "passed"},
                {"drive": drive_b, "free_before_gib": 20, "free_after_gib": 6, "required_gib": 8, "reserve_gib": 5,
                 "requirement_keys": ["bgm_model_cache"], "purposes": ["bgm_model_cache"], "paths": [str(Path("D:\\cache").resolve())], "status": "passed"},
            ]
            report["resources"]["dependency_source"] = "offline_cache"
            with mock.patch.object(report_writer.contract, "_resource_expectations", return_value=expected):
                records = report_writer.contract.validate_passed_resources(report, spec, {"selected_bgm": "cpu"})
            self.assertEqual(set(records), {drive_a, drive_b})
            doctor_disk = {
                "drives": [
                    {"drive": drive_a, "free_gib": 6, "required_gib": 5},
                    {"drive": drive_b, "free_gib": 6, "required_gib": 5},
                ]
            }
            report_writer.contract.validate_doctor_disk_evidence(
                doctor_disk, records, "free_after_gib", 5,
            )
            with self.assertRaisesRegex(ValueError, "drive set"):
                report_writer.contract.validate_doctor_disk_evidence(
                    {"drives": doctor_disk["drives"][:1]}, records, "free_after_gib", 5,
                )
            report["resources"]["disk_drives"][1]["free_after_gib"] = 4
            with mock.patch.object(report_writer.contract, "_resource_expectations", return_value=expected), self.assertRaisesRegex(ValueError, "drive"):
                report_writer.contract.validate_passed_resources(report, spec, {"selected_bgm": "cpu"})
            report["resources"]["disk_drives"][1]["free_after_gib"] = 6
            usage = type("Usage", (), {"free": 4 * (1024 ** 3)})()
            with mock.patch.object(report_writer.contract.shutil, "disk_usage", return_value=usage), self.assertRaisesRegex(ValueError, "below reserve"):
                report_writer.contract.verify_current_disk_reserves(report)

    def test_plan_manifest_is_dynamic_and_includes_contract_and_gate_modules(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            hashes = report_writer.build_plan_hashes(repo)
            self.assertIn("scripts/environment_report_contract.py", hashes)
            self.assertIn("scripts/environment_operation_contract.py", hashes)
            self.assertIn("scripts/environment_onboarding_gate.py", hashes)
            self.assertIn(report_writer.contract.WHEELHOUSE_MANIFEST_KEY, hashes)
            self.assertEqual(
                set(hashes),
                set(report_writer.PLAN_HASH_FILES) | {
                    report_writer.TESTS_MANIFEST_KEY,
                    report_writer.contract.WHEELHOUSE_MANIFEST_KEY,
                },
            )

    @unittest.skipUnless(os.name == "nt", "launcher CLI contract is Windows-only")
    def test_hermes_cli_is_not_rejected_by_path_name_alone(self):
        self.skipTest("real Hermes installation shape is not a portable capability fixture")
        hermes = Path.home() / "AppData" / "Local" / "hermes" / "hermes-agent" / "venv" / "Scripts" / "python.exe"
        if not hermes.is_file():
            self.skipTest("Hermes agent Python is not installed")
        completed = subprocess.run([
            str(hermes), "-B", str(ROOT / "scripts" / "write_environment_report.py"),
            "--emit-plan-context", "--attempt-id", "0123456789abcdef0123456789abcdef",
            "--sensevoice-profile", "remote", "--sensevoice-url", "https://asr.example.test",
            "--sensevoice-mode", "not_applicable",
        ], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
        result = json.loads(completed.stdout.splitlines()[-1])
        self.assertNotEqual(result.get("error_code"), "invalid_launcher")

    @unittest.skipUnless(os.name == "nt", "launcher path contract is Windows-only")
    def test_agent_family_launcher_paths_are_accepted_when_base_shaped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for marker in (".codex", "antigravity", "agents", "hermes-agent"):
                executable = root / marker / "runtime" / "python.exe"
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_bytes(b"fixture")
                with (
                    self.subTest(marker=marker),
                    mock.patch.object(report_writer.contract.sys, "executable", str(executable)),
                    mock.patch.object(report_writer.contract.sys, "_base_executable", str(executable)),
                    mock.patch.object(report_writer.contract.sys, "prefix", str(executable.parent)),
                    mock.patch.object(report_writer.contract.sys, "base_prefix", str(executable.parent)),
                ):
                    self.assertTrue(report_writer.contract.validate_launcher(root)["stable_base"])

    @unittest.skipUnless(os.name == "nt", "stable launcher CLI contract is Windows-only")
    def test_stable_base_cli_emits_remote_and_local_contexts(self):
        base = Path(getattr(sys, "_base_executable", "") or sys.executable)
        sense_root = ROOT.parent / "SenseVoice"
        if not base.is_file() or not (sense_root / "app.py").is_file():
            self.skipTest("stable base Python or local SenseVoice source is unavailable")
        probe = subprocess.run(
            [str(base), "-c", "import json,sys;print(json.dumps([sys.version_info[:2],sys.prefix,sys.base_prefix]))"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
        )
        if probe.returncode != 0:
            self.skipTest("base executable cannot start")
        version, prefix, base_prefix = json.loads(probe.stdout.splitlines()[-1])
        if version != [3, 11] or os.path.normcase(prefix) != os.path.normcase(base_prefix):
            self.skipTest("_base_executable is not a stable Python 3.11 base")
        cases = [
            ("remote", "https://asr.example.test", "not_applicable", None),
            ("local", "http://127.0.0.1:7860", "Cpu", sense_root),
        ]
        for profile, url, mode, local_root in cases:
            command = [
                str(base), "-B", str(ROOT / "scripts" / "write_environment_report.py"),
                "--emit-plan-context", "--attempt-id", "0123456789abcdef0123456789abcdef",
                "--sensevoice-profile", profile, "--sensevoice-url", url, "--sensevoice-mode", mode,
            ]
            if local_root is not None:
                command.extend(["--sensevoice-root", str(local_root)])
            completed = subprocess.run(
                command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=120, check=False,
            )
            result = json.loads(completed.stdout.splitlines()[-1])
            with self.subTest(profile=profile):
                self.assertEqual(completed.returncode, 0, result)
                self.assertEqual(result["context_status"], "generated")
                self.assertEqual(result["attempt_id"], "0123456789abcdef0123456789abcdef")
                self.assertEqual(result["sensevoice_profile"], profile)

    @unittest.skipUnless(os.name == "nt", "real doctor contract regression is Windows-only")
    def test_real_read_only_doctor_json_matches_writer_contract(self):
        model_cache = Path.home() / ".cache" / "modelscope"
        bgm_cache = ROOT / ".cache" / "audio-separator-models"
        command = [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "scripts" / "doctor.ps1"),
            "-ProjectRoot", str(ROOT), "-EnvironmentRoot", str(ROOT),
            "-RequireSenseVoice", "-RequireBgm", "-NoWriteProbe",
            "-AttemptId", "0123456789abcdef0123456789abcdef",
            "-SenseVoiceProfile", "local", "-SenseVoiceMode", "Gpu",
            "-SenseVoiceRoot", str(ROOT / "portable" / "source" / "SenseVoice"), "-ModelScopeCache", str(model_cache),
            "-BgmModelCache", str(bgm_cache),
            "-SenseVoiceUrl", "http://127.0.0.1:7860",
        ]
        completed = subprocess.run(
            command, cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300, check=False,
        )
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertTrue(lines, completed.stderr)
        result = json.loads(lines[-1])
        self.assertIn(completed.returncode, {1, 2}, result)
        self.assertIn("acceptance_mode", result, result)
        self.assertEqual(result["attempt_id"], "0123456789abcdef0123456789abcdef")
        report_writer.validate_doctor_shape(result, "real read-only doctor")
        checks = {item["name"]: item for item in result["checks"]}
        self.assertEqual(set(checks), report_writer.REQUIRED_DOCTOR_CHECKS)
        spec = json.loads((ROOT / "workflow_spec.json").read_text(encoding="utf-8-sig"))
        report_writer.validate_doctor_detail_keys(
            checks, spec,
            {"profile": "local", "api_url": "http://127.0.0.1:7860"},
            strict=False,
        )
        expected_drives = {
            report_writer.contract._canonical_drive(ROOT),
            report_writer.contract._canonical_drive(model_cache),
            report_writer.contract._canonical_drive(bgm_cache),
        }
        actual_drives = {
            report_writer.contract._canonical_drive(item["drive"])
            for item in checks["disk_space"]["detail"]["drives"]
        }
        self.assertEqual(actual_drives, expected_drives)

    def test_remote_profile_condition_is_not_optional(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            report["sensevoice"]["local_runtime_ready"] = True
            with mock.patch.object(report_writer, "ROOT", repo):
                with self.assertRaisesRegex(ValueError, "remote profile fields"):
                    report_writer.validate(report)

    def test_sensevoice_url_must_be_canonical_and_credential_free(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            for value in ("HTTPS://ASR.EXAMPLE.TEST/", "https://user:secret@asr.example.test", "https://asr.example.test?token=secret"):
                candidate = copy.deepcopy(report)
                candidate["sensevoice"]["api_url"] = value
                with self.subTest(value=value), mock.patch.object(report_writer, "ROOT", repo):
                    with self.assertRaisesRegex(ValueError, "api_url|credential-like"):
                        report_writer.validate(candidate)

    def test_start_script_success_shapes_use_one_process_id_field(self):
        source = (ROOT / "scripts" / "start_sensevoice.ps1").read_text(
            encoding="utf-8-sig"
        )
        self.assertIn("process_id = if ($listener)", source)
        self.assertIn("process_id = $startedProcess.Id", source)
        self.assertEqual(source.count("started_process_id"), 1)

    def test_failed_read_only_baseline_can_lead_to_passed_final_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            _, repo, _, _, _, report = self.fixture(directory)
            baseline = next(step for step in report["steps"] if step["name"] == "read_only_baseline")
            baseline["exit_code"] = 1
            baseline["result"]["overall"] = "fail"
            baseline["result"]["next_action"] = "Resolve check: controller_environment"
            controller = next(item for item in baseline["result"]["checks"] if item["name"] == "controller_environment")
            controller["status"] = "fail"
            with mock.patch.object(report_writer, "ROOT", repo):
                report_writer.validate(report)

    def test_local_cpu_profile_requires_matching_runtime_probe_and_doctor(self):
        with tempfile.TemporaryDirectory() as directory:
            root, repo, _, _, spec, report = self.fixture(directory)
            sense_root = root / "SenseVoice"
            sense_root.mkdir()
            (sense_root / "app.py").write_text("# SenseVoice fixture\n", encoding="utf-8")
            sense_python = sense_root / ".venv-sensevoice" / "Scripts" / "python.exe"
            sense_python.parent.mkdir(parents=True)
            sense_python.write_bytes(b"fixture")
            sense_python = sense_python.resolve()
            sense_probe = {
                "schema_version": "1.0", "status": "passed", "kind": "sensevoice", "python_executable": str(sense_python),
                "python_version": "3.11.9", "pip_version": "26.1.2", "pip_check_exit_code": 0,
                "pip_check_output": "No broken requirements found.", "read_only": False,
                "packages": spec["environment"]["sensevoice"]["packages"],
                "lock": lock_evidence(repo, "requirements-sensevoice-cpu.lock.txt"),
                "missing_modules": [], "imports": {name: "passed" for name in ("funasr", "gradio", "gradio_client", "librosa", "modelscope", "sentencepiece", "soundfile", "torchaudio")},
                "requested_mode": "Cpu", "actual_mode": "cpu", "cuda_available": False,
                "torch_cuda": None, "deferred_checks": [], "app_path": str(sense_root / "app.py"),
                "model_ready": True, "models": {}, "errors": [],
            }
            report["sensevoice"].update(
                profile="local", root=str(sense_root.resolve()), api_url="http://127.0.0.1:7860",
                requested_mode="Cpu", local_runtime_ready=True, local_runtime_mode="cpu",
                service_mode="unknown", service_origin="preexisting", process_id=456,
            )
            report["resources"]["write_probe"]["sensevoice_root"] = "passed"
            model_cache = (sense_root / ".cache" / "modelscope").resolve()
            disk = report["resources"]["disk_drives"][0]
            disk["paths"] = sorted(set(disk["paths"]) | {str(sense_root.resolve()), str(sense_python.parent.parent), str(model_cache)}, key=str.casefold)
            disk["purposes"] = sorted(set(disk["purposes"]) | {"sensevoice_root", "sensevoice_environment", "modelscope_cache"}, key=str.casefold)
            report["plan_hashes"] = report_writer.build_plan_hashes(repo, sense_root)
            report["plan_context_sha256"] = report_writer.emit_plan_context(
                repo, "local", sense_root, "http://127.0.0.1:7860", "Cpu", report["attempt_id"],
                launcher_probe=lambda _root: launcher_evidence(repo),
            )["plan_context_sha256"]
            report["workflow"]["spec_sha256"] = report["plan_hashes"]["workflow_spec.json"]
            report["workflow"]["access_instruction_sha256"] = report["plan_hashes"]["项目接入指令.txt"]
            report["environments"]["sensevoice"] = {"path": str(sense_python.parent.parent), "python": str(sense_python), "probe": sense_probe, "action": "reused_ready"}
            doctor = report["doctor"]["result"]
            doctor.update(sensevoice_profile="local", sensevoice_mode="Cpu", sensevoice_url="http://127.0.0.1:7860", modelscope_cache=str(model_cache))
            report["operations"]["sensevoice_start"] = {
                "attempt_id": report["attempt_id"], "exit_code": 0, "status": "already_running",
                "result": {
                    "schema_version": "2.0", "attempt_id": report["attempt_id"],
                    "status": "already_running", "service_origin": "preexisting",
                    "api_url": "http://127.0.0.1:7860",
                    "api_contract_sha256": report["sensevoice"]["api_contract_sha256"],
                    "requested_mode": "Cpu", "actual_mode": "unknown", "service_mode": "unknown",
                    "modelscope_cache": str(model_cache),
                    "listener": {"process_id": 456, "process_name": "python", "executable": str(sense_python)},
                    "process_id": 456, "next_step": "Run strict doctor.",
                },
            }
            baseline_result = next(step for step in report["steps"] if step["name"] == "read_only_baseline")["result"]
            baseline_result.update(sensevoice_profile="local", sensevoice_mode="Cpu", sensevoice_url="http://127.0.0.1:7860", modelscope_cache=doctor["modelscope_cache"], bgm_model_cache=doctor["bgm_model_cache"])
            next(item for item in baseline_result["checks"] if item["name"] == "sensevoice_profile_mode")["detail"].update(profile="local", mode="Cpu")
            doctor["selected"]["sensevoice_python"] = str(sense_python)
            for check in doctor["checks"]:
                if check["name"] == "sensevoice_source":
                    check.update(status="pass", detail=str(sense_root / "app.py"))
                elif check["name"] == "sensevoice_environment":
                    check.update(status="pass", detail={"selected_python": str(sense_python), "probe": sense_probe})
                elif check["name"] == "sensevoice_local_service_smoke":
                    check.update(status="pass", detail={"process_id": 123, "port": 17860, "api_contract_sha256": report["sensevoice"]["api_contract_sha256"], "preload_model": True, "stopped_by_doctor": True})
                elif check["name"] == "sensevoice_root_write":
                    check.update(status="pass", detail="write_delete_ok")
                elif check["name"] == "sensevoice_profile_mode":
                    check["detail"] = {"profile": "local", "mode": "Cpu"}
                elif check["name"] == "sensevoice_api_contract":
                    check["detail"]["api_url"] = "http://127.0.0.1:7860"
                elif check["name"] == "gradio_client_handshake":
                    check["detail"]["api_url"] = "http://127.0.0.1:7860"
            with mock.patch.object(report_writer, "ROOT", repo):
                report_writer.validate(report)
                created = copy.deepcopy(report)
                created["environments"]["sensevoice"]["action"] = "create"
                created_disk = created["resources"]["disk_drives"][0]
                created_disk["requirement_keys"] = ["sensevoice_create", "sensevoice_model_cache"]
                created_disk["required_gib"] = (
                    created_disk["reserve_gib"]
                    + spec["environment"]["disk_requirements_gib"]["sensevoice_create"]
                    + spec["environment"]["disk_requirements_gib"]["sensevoice_model_cache"]
                )
                created["resources"]["dependency_source"] = "offline_cache"
                bootstrap_result = {
                    "schema_version": "2.0", "status": "passed",
                    "project_root": str(repo), "environment_root": str(repo),
                    "workflow_version": created["workflow"]["version"],
                    "attempt_id": created["attempt_id"],
                    "launcher": {
                        "executable": created["launcher"], "base_executable": created["launcher"],
                        "version": "3.11.9", "stable_base": True, "venv_smoke": "passed",
                    },
                    "gpu_driver": None,
                    "requests": {
                        "controller": False, "sensevoice": True,
                        "sensevoice_profile": "local", "sensevoice_url": "http://127.0.0.1:7860",
                        "modelscope_cache": str(model_cache), "bgm_model_cache": None,
                        "sensevoice_mode": "Cpu", "warm_sensevoice_model": True,
                        "bgm_mode": "None", "warm_model": False,
                    },
                    "sensevoice_root": str(sense_root.resolve()),
                    "modelscope_cache": str(model_cache), "bgm_model_cache": None,
                    "environments": {"sensevoice": created["environments"]["sensevoice"]},
                    "preserved_stale_environments": [],
                    "created_environment_paths": [created["environments"]["sensevoice"]["path"]],
                    "disk_checks": [{
                        "purpose": "aggregate_prewrite",
                        "purposes": ["launcher_venv_smoke", "sensevoice_create", "sensevoice_model_cache", "post_install_reserve"],
                        "drive": created_disk["drive"], "required_gib": created_disk["required_gib"] + 1,
                        "free_gib": created_disk["free_before_gib"], "status": "passed",
                    }],
                    "api_contract_ready": True, "api_probe": {},
                    "next_step": "Run strict doctor.",
                }
                created["operations"]["bootstrap"] = {
                    "attempt_id": created["attempt_id"], "exit_code": 0,
                    "status": "passed", "result": bootstrap_result,
                }
                report_writer.validate(created)

                started = copy.deepcopy(report)
                started["sensevoice"].update(
                    service_origin="started_by_attempt", service_mode="cpu", process_id=789,
                )
                started["operations"]["sensevoice_start"] = {
                    "attempt_id": started["attempt_id"], "exit_code": 0, "status": "started",
                    "result": {
                        "schema_version": "2.0", "attempt_id": started["attempt_id"],
                        "status": "started", "service_origin": "started_by_attempt",
                        "api_url": "http://127.0.0.1:7860",
                        "api_contract_sha256": started["sensevoice"]["api_contract_sha256"],
                        "requested_mode": "Cpu", "actual_mode": "cpu",
                        "local_runtime_mode": "cpu", "service_mode": "cpu",
                        "python": str(sense_python), "modelscope_cache": str(model_cache),
                        "process_id": 789,
                        "listener": {"process_id": 789, "process_name": "python", "executable": str(sense_python)},
                        "config": str(repo / "日志" / "service.json"),
                        "stdout_log": str(repo / "日志" / "service.stdout.log"),
                        "stderr_log": str(repo / "日志" / "service.stderr.log"),
                        "next_step": "Run strict doctor.",
                    },
                }
                report_writer.validate(started)
                report["environments"]["sensevoice"]["probe"]["actual_mode"] = "gpu"
                with self.assertRaisesRegex(ValueError, "mode/modules/models"):
                    report_writer.validate(report)

    def test_failed_report_remains_persistable_without_passed_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root, repo, _, _, _, report = self.fixture(directory)
            report.update(
                status="failed",
                plan_hashes={},
                steps=[{"name": "launcher_validation", "status": "failed", "exit_code": 1}],
                environments={},
                doctor={"overall": "not_run", "exit_code": None, "result": None},
                tests={"passed": 0, "failed": 0, "skipped": 0, "exit_code": None},
                failure={"stage": "launcher_validation", "error_code": "python_missing", "summary": "Python 3.11 unavailable"},
                next_action="Install one executable Python 3.11 launcher.",
            )
            latest, history = root / "latest.json", root / "history.jsonl"
            with mock.patch.object(report_writer, "ROOT", repo):
                leaked = copy.deepcopy(report)
                leaked["failure"]["summary"] = "api_key=must-not-be-persisted"
                with self.assertRaisesRegex(ValueError, "credential-like secret"):
                    report_writer.validate(leaked)
                persisted = persist_report(report, latest, history)
            self.assertEqual(persisted["status"], "failed")
            self.assertEqual(len(history.read_text(encoding="utf-8").splitlines()), 1)

    def test_failed_report_preserves_failed_operation_and_disk_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root, repo, _, _, _, report = self.fixture(directory)
            report.update(
                status="failed", plan_hashes={},
                steps=[{"name": "environment_resolution", "status": "failed", "exit_code": 1}],
                environments={}, doctor={"overall": "not_run", "exit_code": None, "result": None},
                tests={"passed": 0, "failed": 0, "skipped": 0, "exit_code": None},
                failure={"stage": "environment_resolution", "error_code": "insufficient_disk", "summary": "D: below reserve"},
                next_action="Free disk on D: and retry this AttemptId with a new attempt.",
            )
            disk = report["resources"]["disk_drives"][0]
            disk.update(free_before_gib=2, free_after_gib=2, required_gib=7, status="failed")
            report["operations"]["bootstrap"] = {
                "attempt_id": report["attempt_id"], "exit_code": 1, "status": "failed",
                "result": {"attempt_id": report["attempt_id"], "status": "failed", "error_code": "environment_deployment_failed"},
            }
            with mock.patch.object(report_writer, "ROOT", repo):
                report_writer.validate(report)
                persisted = persist_report(report, root / "latest.json", root / "history.jsonl")
            self.assertEqual(persisted["operations"]["bootstrap"]["status"], "failed")
            self.assertEqual(persisted["resources"]["disk_drives"][0]["status"], "failed")

    def test_persistence_rejects_a_report_claiming_another_host(self):
        with tempfile.TemporaryDirectory() as directory:
            root, repo, _, _, _, report = self.fixture(directory)
            report["host"]["computer_name"] += "-copied"
            report["host"]["fingerprint_sha256"] = report_writer.host_fingerprint(report["host"])
            with mock.patch.object(report_writer, "ROOT", repo):
                with self.assertRaisesRegex(ValueError, "does not match the machine"):
                    persist_report(report, root / "latest.json", root / "history.jsonl")

    def test_cli_separates_write_success_from_persisted_report_status(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fingerprint = "a" * 64
            staging = root / "staging.json"
            staging.write_text(json.dumps({"host": {"fingerprint_sha256": fingerprint}}), encoding="utf-8")
            persisted = {"status": "failed", "attempt_id": attempt_id("failed-attempt-0001"), "report_sha256": "b" * 64}
            stdout = io.StringIO()
            with (
                mock.patch.object(report_writer, "ROOT", root),
                mock.patch.object(report_writer, "validate_launcher", return_value=launcher_evidence(root)),
                mock.patch.object(report_writer, "persist", return_value=persisted),
                mock.patch("sys.argv", ["write_environment_report.py", "--input", str(staging)]),
                redirect_stdout(stdout),
                self.assertRaises(SystemExit) as stopped,
            ):
                report_writer.main()
            result = json.loads(stdout.getvalue())
            self.assertEqual(stopped.exception.code, 0)
            self.assertEqual(result["write_status"], "passed")
            self.assertEqual(result["report_status"], "failed")
            self.assertNotIn("status", result)

    def test_replaying_non_tail_attempt_is_rejected_without_latest_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            root, repo, controller, bgm, spec, first_report = self.fixture(directory, "attempt-replay-0001")
            latest, history = root / "latest.json", root / "history.jsonl"
            with mock.patch.object(report_writer, "ROOT", repo):
                persist_report(first_report, latest, history)
                persist_report(valid_report("attempt-replay-0002", repo, controller, bgm, spec), latest, history)
                persist_report(valid_report("attempt-replay-0003", repo, controller, bgm, spec), latest, history)
                latest_before = latest.read_bytes()
                history_before = history.read_bytes()
                with self.assertRaisesRegex(ValueError, "not the history tail"):
                    persist_report(first_report, latest, history)
            self.assertEqual(latest.read_bytes(), latest_before)
            self.assertEqual(history.read_bytes(), history_before)
            self.assertEqual(json.loads(latest_before)["attempt_id"], attempt_id("attempt-replay-0003"))

    def test_global_history_and_per_host_latest_have_independent_chains(self):
        with tempfile.TemporaryDirectory() as directory:
            root, repo, controller, bgm, spec, host_a1 = self.fixture(directory, "host-a-attempt-0001")
            host_b1 = valid_report("host-b-attempt-0001", repo, controller, bgm, spec)
            host_b1["host"]["computer_name"] = "test-b"
            host_b1["host"]["fingerprint_sha256"] = report_writer.host_fingerprint(host_b1["host"])
            host_a2 = valid_report("host-a-attempt-0002", repo, controller, bgm, spec)
            latest_a = root / "a.json"
            latest_b = root / "b.json"
            history = root / "history.jsonl"
            with mock.patch.object(report_writer, "ROOT", repo):
                a1 = persist_report(host_a1, latest_a, history)
                host_b_identity = {key: host_b1["host"][key] for key in ("computer_name", "os", "architecture")}
                with (
                    mock.patch.object(report_writer, "current_host_identity", return_value=host_b_identity),
                    mock.patch.object(report_writer.contract, "current_host_identity", return_value=host_b_identity),
                ):
                    host_b1["plan_context_sha256"] = report_writer.emit_plan_context(
                        repo, "remote", None, "https://asr.example.test", "not_applicable", host_b1["attempt_id"],
                        launcher_probe=lambda _root: launcher_evidence(repo),
                    )["plan_context_sha256"]
                    b1 = persist_report(host_b1, latest_b, history)
                latest_a.unlink()
                a2 = persist_report(host_a2, latest_a, history)
                records = report_writer.load_history(history)
            self.assertEqual(a2["previous_report_sha256"], report_writer.sha256_file_from_record(a1))
            self.assertEqual(a2["previous_history_sha256"], report_writer.sha256_file_from_record(b1))
            self.assertEqual([item["attempt_id"] for item in records], [attempt_id("host-a-attempt-0001"), attempt_id("host-b-attempt-0001"), attempt_id("host-a-attempt-0002")])
            expected = report_writer.per_host_latest_path(repo, host_a1["host"]["fingerprint_sha256"])
            self.assertEqual(expected.name, f"{host_a1['host']['fingerprint_sha256']}.json")

    def test_history_loader_rejects_rehashed_but_broken_per_host_chain(self):
        with tempfile.TemporaryDirectory() as directory:
            root, repo, controller, bgm, spec, first = self.fixture(directory, "host-chain-0001")
            latest, history = root / "latest.json", root / "history.jsonl"
            with mock.patch.object(report_writer, "ROOT", repo):
                persist_report(first, latest, history)
                persist_report(valid_report("host-chain-0002", repo, controller, bgm, spec), latest, history)
            records = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()]
            records[1]["previous_report_sha256"] = "0" * 64
            base = {key: value for key, value in records[1].items() if key != "report_sha256"}
            records[1]["report_sha256"] = report_writer.hashlib.sha256(report_writer.canonical_bytes(base)).hexdigest()
            history.write_text("\n".join(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for item in records) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "previous_report_sha256 mismatch"):
                report_writer.load_history(history)


if __name__ == "__main__":
    unittest.main()
