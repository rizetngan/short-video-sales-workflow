"""Regression tests for automated environment-onboarding plan packages."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

import environment_onboarding_plan as plan_module
import environment_onboarding_release as release
import environment_report_contract as contract
import validate_environment_plan_context as context_validator
from test_environment_contract import launcher_evidence, make_report_repo


ATTEMPT = "0123456789abcdef0123456789abcdef"


def baseline(attempt: str) -> dict:
    return {
        "exit_code": 1,
        "result": {
            "attempt_id": attempt, "acceptance_mode": "read_only_baseline", "acceptance_eligible": False,
            "requirements": {"bgm_mode": "Gpu"},
            "checks": [{"name": name, "status": "pass"} for name in contract.REQUIRED_DOCTOR_CHECKS],
        },
        "stderr": "",
    }


class EnvironmentOnboardingPlanTests(unittest.TestCase):
    def context(self, repo: Path) -> dict:
        return contract.emit_plan_context(
            repo, "remote", None, "https://asr.example.test", "not_applicable", ATTEMPT,
            launcher_probe=lambda _: launcher_evidence(repo),
        )

    def test_context_rejects_tampered_template_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            context = self.context(repo)
            context_validator.validate_context(context, repo, ATTEMPT)
            tampered = copy.deepcopy(context)
            tampered["staging_template"]["plan_context_sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "staging_template plan_context_sha256"):
                context_validator.validate_context(tampered, repo, ATTEMPT)

    def test_release_detects_project_hash_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            manifest = repo / "docs" / release.MANIFEST_NAME
            release._atomic_write(manifest, release.build_release(repo))
            self.assertEqual(release.verify_release(repo)["status"], "passed")
            (repo / "scripts" / "run_tests_json.py").write_text("drift\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "project_changed_requires_maintenance_review"):
                release.verify_release(repo)

    def test_plan_validates_without_fixed_test_count(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            manifest = repo / "docs" / release.MANIFEST_NAME
            release._atomic_write(manifest, release.build_release(repo))
            context = self.context(repo)
            release_data = release.verify_release(repo)
            wheel = {"status": "passed", "wheelhouse": str(repo / "wheelhouse" / "sensevoice-cp311-win_amd64")}
            with mock.patch.object(plan_module, "gpu_evidence", return_value={"status": "unavailable", "exit_code": None, "raw": "fixture"}):
                plan = plan_module.build_plan(repo, ATTEMPT, context, release_data, baseline(ATTEMPT), wheel, None, repo / ".cache" / "bgm", "user-approved", "local_replica")
            self.assertTrue(plan_module.validate_plan(plan, repo, ATTEMPT)["proceed_allowed"])
            drifted = copy.deepcopy(plan)
            drifted["acceptance"]["tests"]["ran"] = 1
            unsigned = dict(drifted)
            unsigned.pop("plan_sha256")
            drifted["plan_sha256"] = plan_module._sha(unsigned)
            with self.assertRaisesRegex(ValueError, "hardcode a test count"):
                plan_module.validate_plan(drifted, repo, ATTEMPT)

            controlled = plan_module.summary(plan, repo, ATTEMPT, repo / "plan.json")
            self.assertEqual(controlled["operator_mode"], "controlled_summary_only")
            self.assertEqual(controlled["operator_read_set"], list(plan_module.OPERATOR_READ_SET))
            self.assertEqual(
                controlled["operator_read_rule"],
                "do_not_open_or_paste_raw_plan_context_or_baseline_unless_validation_fails",
            )
            self.assertEqual(controlled["evidence"]["plan_sha256"], plan["plan_sha256"])
            self.assertEqual(
                controlled["evidence"]["plan_context_sha256"],
                context["plan_context_sha256"],
            )
            self.assertEqual(controlled["repository_topology"], "local_replica")
            self.assertEqual(controlled["requested_bgm_mode"], "Gpu")
            self.assertEqual(controlled["bgm_runtime_status"], "pending_strict_doctor")
            self.assertEqual(controlled["baseline_interpretation"], "provisional_non_acceptance_full_probe_decides")
            self.assertEqual(controlled["cache_candidates"], {"modelscope": None, "bgm": str(repo / ".cache" / "bgm")})
            self.assertEqual(len(controlled["target_disk_evidence"]), 1)
            target_disk = controlled["target_disk_evidence"][0]
            self.assertEqual(target_disk["drive"], repo.drive.upper())
            self.assertIsInstance(target_disk["free_gib"], float)
            self.assertEqual(target_disk["purposes"], ["bgm_model_cache", "repo_root"])
            self.assertEqual(controlled["cache_validation"], "pending_bootstrap_and_strict_doctor")
            self.assertEqual(controlled["cache_approval_scope"], "cache_paths_only_not_deployment_authorization")
            self.assertNotIn("ran", controlled)

    def test_pending_cache_approval_is_valid_but_cannot_proceed(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            release._atomic_write(repo / "docs" / release.MANIFEST_NAME, release.build_release(repo))
            context = self.context(repo)
            with mock.patch.object(plan_module, "gpu_evidence", return_value={"status": "unavailable", "exit_code": None, "raw": "fixture"}):
                plan = plan_module.build_plan(repo, ATTEMPT, context, release.verify_release(repo), baseline(ATTEMPT), {"status": "passed", "wheelhouse": str(repo)}, None, repo / ".cache" / "bgm", None, "shared_workspace")
            self.assertFalse(plan_module.validate_plan(plan, repo, ATTEMPT)["proceed_allowed"])

    def test_cache_approval_reuses_validated_plan_without_new_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            release._atomic_write(repo / "docs" / release.MANIFEST_NAME, release.build_release(repo))
            with mock.patch.object(plan_module, "gpu_evidence", return_value={"status": "unavailable", "exit_code": None, "raw": "fixture"}):
                plan = plan_module.build_plan(repo, ATTEMPT, self.context(repo), release.verify_release(repo), baseline(ATTEMPT), {"status": "passed", "wheelhouse": str(repo)}, None, repo / ".cache" / "bgm", None, "shared_workspace")
                path = repo / "plan.json"; plan_module._atomic_write(path, plan)
                result = plan_module.approve_cache(path, repo, ATTEMPT, "user-approved-cache")
            self.assertTrue(result["proceed_allowed"])
            approved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(approved["cache"]["approval_reference"], "user-approved-cache")
            self.assertTrue(plan_module.validate_plan(approved, repo, ATTEMPT)["proceed_allowed"])

    def test_plan_rejects_unknown_repository_topology(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            release._atomic_write(repo / "docs" / release.MANIFEST_NAME, release.build_release(repo))
            context = self.context(repo)
            with self.assertRaisesRegex(ValueError, "repository topology"):
                plan_module.build_plan(repo, ATTEMPT, context, release.verify_release(repo), baseline(ATTEMPT), {"status": "passed", "wheelhouse": str(repo)}, None, repo / ".cache" / "bgm", None, "unknown")

    def test_plan_rejects_bgm_mode_drift_from_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, _, _, _ = make_report_repo(Path(directory))
            release._atomic_write(repo / "docs" / release.MANIFEST_NAME, release.build_release(repo))
            context = self.context(repo)
            with mock.patch.object(plan_module, "gpu_evidence", return_value={"status": "unavailable", "exit_code": None, "raw": "fixture"}):
                plan = plan_module.build_plan(repo, ATTEMPT, context, release.verify_release(repo), baseline(ATTEMPT), {"status": "passed", "wheelhouse": str(repo)}, None, repo / ".cache" / "bgm", None, "shared_workspace", "Cpu")
            unsigned = dict(plan)
            unsigned.pop("plan_sha256")
            plan["plan_sha256"] = plan_module._sha(unsigned)
            with self.assertRaisesRegex(ValueError, "BGM mode"):
                plan_module.validate_plan(plan, repo, ATTEMPT)


if __name__ == "__main__":
    unittest.main()
