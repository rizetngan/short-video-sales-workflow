"""Tests for complete transitive lock validation in environment probes."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_probe():
    spec = importlib.util.spec_from_file_location(
        "probe_python_environment_lock_test",
        ROOT / "scripts" / "probe_python_environment.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


probe = load_probe()
HASH_A = "0" * 64
HASH_B = "1" * 64


def hashed(requirement: str, digest: str = HASH_A) -> str:
    return f"{requirement} --hash=sha256:{digest}\n"


EXPECTED_HASHED_LOCKS = {
    "requirements-core.lock.txt": (25, "dabd5bac2d338f4b25180ae948580c89fb13ea012386febf1475d0689f87d836", 389, "fdf020d7c857b3427399399f12e0949617d13d4816001424af5338b98820162a"),
    "requirements-bgm-gpu.lock.txt": (59, "8b27fd9f9a77de1dd2141f4e0f294fc8d726d9f2b0fe65ab42ff3810f8c5f3de", 62, "5ae847332a33964509d4d8a89d716f86e7a2397a693abed960377c6b541276d3"),
    "requirements-bgm-cpu.lock.txt": (60, "9ecac6e30b9ade92b9b40810b01b42cc529b4a11fc7fe380e9ed72f03e5f6b15", 64, "b3d563e5b38dcb4e412903ba028d61388e4f7530e4675b13df45804adecf956b"),
    "requirements-sensevoice-gpu.lock.txt": (107, "6da4812fbcc2c07f6de393e7dfeb58cdbcacbb9ffa0686b0a0321d3d1aa6ee2d", 111, "af857f8b9d11adf98a34479a095bafd067df9e48afa51f2864df83debf437ff2"),
    "requirements-sensevoice-cpu.lock.txt": (107, "19f27cdb7978ee63e789d8b8c91edd11b916930340d5a3f0de4f08fbcce19bb9", 111, "0e0d446e8167a65a2bcfedc15f86466acb4d8ba11a4294ab59dd38e39ce43cbf"),
}
SOURCE_ONLY_SENSE_PINS = {
    "aliyun-python-sdk-core": "2.16.0",
    "antlr4-python3-runtime": "4.9.3",
    "crcmod": "1.7",
    "jieba": "0.42.1",
    "oss2": "2.19.1",
}


def loose_exact_pins(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s]+)", line.strip())
        if match:
            pins[probe.canonical_distribution_name(match.group(1))] = match.group(2)
    return pins


class EnvironmentLockProbeTests(unittest.TestCase):
    def test_matching_single_file_lock_supports_hash_continuation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock = root / "root.lock"
            lock.write_text(
                "Demo.Pkg==1.2.3 \\\n"
                f"  --hash=sha256:{HASH_A}\n"
                + hashed("compatible==7.0", HASH_B)
                + hashed("Transitive_Pkg==4.5.6"),
                encoding="utf-8",
            )
            installed = {
                "compatible": "7.0", "demo-pkg": "1.2.3", "transitive-pkg": "4.5.6"
            }
            with mock.patch.object(probe, "installed_distribution_versions", return_value=installed):
                detail, errors = probe.validate_lock(lock)

        self.assertEqual(errors, [])
        self.assertEqual(detail["required_count"], 3)
        self.assertEqual(detail["hashed_requirements"], 3)
        self.assertEqual(detail["hash_count"], 3)
        self.assertTrue(detail["all_requirements_hashed"])
        self.assertEqual(detail["mismatches"], [])
        self.assertEqual(len(detail["sha256"]), 64)
        self.assertEqual(detail["included_files"], [])

    def test_lock_embedded_indexes_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, option in enumerate((
                "--index-url https://pypi.org/simple",
                "--extra-index-url=https://download.pytorch.org/whl/cu124",
            )):
                with self.subTest(option=option):
                    lock = root / f"index-{index}.lock"
                    lock.write_text(option + "\n" + hashed("demo==1.0"), encoding="utf-8")
                    _detail, errors = probe.validate_lock(lock)
                    self.assertIn("forbidden lock index option", errors[0])

    def test_lock_includes_are_rejected_without_path_resolution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, include in enumerate((
                "-r child.lock",
                r"--requirement=C:\outside\child.lock",
            )):
                with self.subTest(include=include):
                    lock = root / f"include-{index}.lock"
                    lock.write_text(include + "\n" + hashed("demo==1.0"), encoding="utf-8")
                    _detail, errors = probe.validate_lock(lock)
                    self.assertIn("forbidden lock include", errors[0])

    def test_environment_marker_cannot_hide_non_exact_requirement(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "marker-bypass.lock"
            lock.write_text(
                "demo @ https://example.invalid/demo.whl ; "
                f"python_version >= '3.11.0' --hash=sha256:{HASH_A}\n",
                encoding="utf-8",
            )
            _detail, errors = probe.validate_lock(lock)

        self.assertIn("forbidden environment marker", errors[0])

    def test_transitive_version_drift_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "full.lock"
            lock.write_text(hashed("direct==1.0") + hashed("transitive==2.0"), encoding="utf-8")
            installed = {"direct": "1.0", "transitive": "2.1"}
            with mock.patch.object(probe, "installed_distribution_versions", return_value=installed):
                detail, errors = probe.validate_lock(lock)

        self.assertEqual(detail["required_count"], 2)
        self.assertEqual(detail["mismatches"][0]["name"], "transitive")
        self.assertEqual(detail["mismatches"][0]["reason"], "version_mismatch")
        self.assertTrue(errors)

    def test_unexpected_installed_distribution_fails_exact_environment_match(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "exact.lock"
            lock.write_text(hashed("direct==1.0"), encoding="utf-8")
            installed = {"direct": "1.0", "unlocked-extra": "9.9"}
            with mock.patch.object(probe, "installed_distribution_versions", return_value=installed):
                detail, errors = probe.validate_lock(lock)

        self.assertEqual(detail["mismatches"][0]["name"], "unlocked-extra")
        self.assertEqual(
            detail["mismatches"][0]["reason"],
            "unexpected_installed_distribution",
        )
        self.assertTrue(errors)

    def test_strict_probe_status_fails_on_lock_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "full.lock"
            lock.write_text(hashed("transitive==2.0"), encoding="utf-8")
            args = types.SimpleNamespace(
                spec=ROOT / "workflow_spec.json", lock=lock, kind="controller",
                read_only=False, mode="Any", app=None, allow_missing_model=False,
                load_model=False,
            )
            pip_result = types.SimpleNamespace(
                returncode=0, stdout="No broken requirements found.\n", stderr=""
            )
            controller = {"packages": {}, "imports": {}, "errors": []}
            with (
                mock.patch.object(probe, "installed_distribution_versions", return_value={"transitive": "2.1"}),
                mock.patch.object(probe, "python_311", return_value=True),
                mock.patch.object(probe, "distribution_version", return_value="26.1.2"),
                mock.patch.object(probe.subprocess, "run", return_value=pip_result),
                mock.patch.object(probe, "controller_probe", return_value=controller),
            ):
                result = probe.run(args)

        self.assertEqual(result["status"], "failed")
        self.assertIn("lock", result)
        self.assertNotIn("data", result)
        self.assertEqual(result["lock"]["required_count"], 1)
        self.assertEqual(result["lock"]["mismatches"][0]["name"], "transitive")

    def test_non_exact_effective_requirement_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "invalid.lock"
            lock.write_text(hashed("unsafe>=1.0"), encoding="utf-8")
            with mock.patch.object(probe, "installed_distribution_versions", return_value={}):
                detail, errors = probe.validate_lock(lock)

        self.assertEqual(detail["required_count"], 0)
        self.assertEqual(detail["mismatches"][0]["reason"], "invalid_lock")
        self.assertIn("not an exact name==version pin", detail["mismatches"][0]["detail"])
        self.assertTrue(errors)

    def test_public_pin_accepts_local_tag_but_local_pin_remains_exact(self):
        with tempfile.TemporaryDirectory() as directory:
            public_lock = Path(directory) / "public.lock"
            public_lock.write_text(hashed("torch==2.5.1"), encoding="utf-8")
            local_lock = Path(directory) / "local.lock"
            local_lock.write_text(hashed("torch==2.5.1+cu121"), encoding="utf-8")
            installed = {"torch": "2.5.1+cu124"}
            with mock.patch.object(probe, "installed_distribution_versions", return_value=installed):
                public_detail, public_errors = probe.validate_lock(public_lock)
                local_detail, local_errors = probe.validate_lock(local_lock)

        self.assertEqual(public_detail["mismatches"], [])
        self.assertEqual(public_errors, [])
        self.assertEqual(local_detail["mismatches"][0]["reason"], "version_mismatch")
        self.assertTrue(local_errors)

    def test_missing_or_malformed_hash_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = root / "missing.lock"
            missing.write_text("demo==1.0\n", encoding="utf-8")
            malformed = root / "malformed.lock"
            malformed.write_text("demo==1.0 --hash=sha256:abcd\n", encoding="utf-8")
            _missing_detail, missing_errors = probe.validate_lock(missing)
            _malformed_detail, malformed_errors = probe.validate_lock(malformed)

        self.assertIn("has no artifact sha256 hash", missing_errors[0])
        self.assertIn("non-canonical sha256 hash", malformed_errors[0])

    def test_duplicate_pin_is_rejected_even_when_version_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "duplicate.lock"
            lock.write_text(hashed("Demo_Pkg==1.0") + hashed("demo-pkg==1.0", HASH_B), encoding="utf-8")
            _detail, errors = probe.validate_lock(lock)

        self.assertIn("duplicate distribution pin for demo-pkg", errors[0])

    def test_installable_repository_locks_preserve_versions_add_pip_and_hash_every_pin(self):
        for filename, (expected_count, expected_digest, expected_hashes, expected_file_sha) in EXPECTED_HASHED_LOCKS.items():
            with self.subTest(filename=filename):
                requirements, files = probe.parse_lock_file(ROOT / filename)
                canonical = "\n".join(
                    f"{name}=={requirements[name]}" for name in sorted(requirements)
                ) + "\n"
                self.assertEqual(len(requirements), expected_count)
                self.assertEqual(requirements["pip"], "26.1.2")
                self.assertEqual(hashlib.sha256(canonical.encode()).hexdigest(), expected_digest)
                self.assertEqual(files[0]["required_count"], expected_count)
                self.assertEqual(files[0]["hashed_requirements"], expected_count)
                self.assertEqual(files[0]["hash_count"], expected_hashes)
                self.assertEqual(files[0]["sha256"], expected_file_sha)
                self.assertTrue(files[0]["all_requirements_hashed"])

    def test_sensevoice_locks_restore_version_baseline_with_verified_wheels(self):
        for filename in ("requirements-sensevoice-gpu.lock.txt", "requirements-sensevoice-cpu.lock.txt"):
            with self.subTest(filename=filename):
                expected_digest = EXPECTED_HASHED_LOCKS[filename][1]
                path = ROOT / filename
                requirements, _files = probe.parse_lock_file(path)
                canonical = "\n".join(
                    f"{name}=={requirements[name]}" for name in sorted(requirements)
                ) + "\n"
                detail, errors = probe.validate_lock(path, check_installed=False)
                self.assertEqual(hashlib.sha256(canonical.encode()).hexdigest(), expected_digest)
                self.assertEqual(
                    {name: requirements[name] for name in SOURCE_ONLY_SENSE_PINS},
                    SOURCE_ONLY_SENSE_PINS,
                )
                self.assertEqual(requirements["pip"], "26.1.2")
                self.assertEqual(detail["hashed_requirements"], len(requirements))
                self.assertTrue(detail["all_requirements_hashed"])
                self.assertEqual(errors, [])

    def test_lock_only_mode_passes_target_wheels_and_sensevoice_locks(self):
        common = {
            "spec": ROOT / "workflow_spec.json",
            "kind": "controller",
            "validate_lock_only": True,
        }
        passed = probe.run(types.SimpleNamespace(
            **common, lock=ROOT / "requirements-core.lock.txt"
        ))
        blocked = probe.run(types.SimpleNamespace(
            **common, lock=ROOT / "requirements-sensevoice-gpu.lock.txt"
        ))
        self.assertEqual(passed["status"], "passed")
        self.assertEqual(passed["data"]["lock"]["hashed_requirements"], 25)
        self.assertEqual(blocked["status"], "passed")
        self.assertEqual(blocked["data"]["lock"]["hashed_requirements"], 107)

    def test_bootstrap_enforces_target_wheels_prewrite_leases_and_hashed_pip(self):
        source = (ROOT / "scripts" / "bootstrap_env.ps1").read_text(encoding="utf-8-sig")
        self.assertEqual(source.count("'--require-hashes'"), 2)
        self.assertEqual(source.count("'--only-binary=:all:'"), 2)
        self.assertIn("'--index-url', 'https://pypi.org/simple'", source)
        self.assertIn("https://download.pytorch.org/whl/cu121", source)
        self.assertIn("https://download.pytorch.org/whl/cu124", source)
        self.assertIn("'--validate-lock-only'", source)
        self.assertIn("environment_lock_contract_invalid", source)
        self.assertIn("[IO.FileShare]::Read", source)
        lease_stage = source.index("$failureStage = 'lock_contract_lease'")
        validation_stage = source.index("$failureStage = 'lock_contract_validation'")
        deployment_lock_stage = source.index("$failureStage = 'deployment_lock'")
        self.assertLess(lease_stage, source.index("Enter-LockFileReadLease -Path"))
        self.assertLess(lease_stage, validation_stage)
        self.assertLess(validation_stage, deployment_lock_stage)
        self.assertLess(validation_stage, source.index("Enter-ExclusiveLock -Path"))
        self.assertLess(
            validation_stage,
            source.index("$failureStage = 'deployment_prewrite_plan'"),
        )
        self.assertLess(
            source.index("$failureStage = 'deployment_prewrite_plan'"),
            source.index("$failureStage = 'launcher_venv_smoke'"),
        )
        self.assertLess(source.rindex("finally {"), source.rindex("Exit-LockFileReadLeases"))
        self.assertIn("Remove-UnlockedSeedPackages", source)
        self.assertNotIn("requested_mode = $SenseVoiceMode", source)
        self.assertNotIn("actual_mode = $senseEnvironment.probe.actual_mode", source)
        self.assertNotIn("('pip=='", source)
        self.assertNotIn("spec.environment.pip_version", source)

    def test_sensevoice_wheelhouse_is_manifested_and_bootstrap_uses_it(self):
        wheelhouse = ROOT / "wheelhouse" / "sensevoice-cp311-win_amd64"
        manifest = json.loads((wheelhouse / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["artifacts"]), len(SOURCE_ONLY_SENSE_PINS))
        self.assertTrue(all((wheelhouse / item["wheel"]).is_file() for item in manifest["artifacts"]))
        source = (ROOT / "scripts" / "bootstrap_env.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("wheelhouse\\sensevoice-cp311-win_amd64", source)
        self.assertIn("'--find-links', $wheelhouse", source)
        self.assertIn("verify_sensevoice_wheelhouse.py", source)

    @unittest.skipUnless(os.name == "nt", "Windows FileShare semantics only")
    def test_windows_read_lease_denies_write_until_released(self):
        powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        self.assertIsNotNone(powershell)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "contract.lock"
            path.write_text(hashed("demo==1.0"), encoding="utf-8")
            environment = os.environ.copy()
            environment["LOCK_TEST_PATH"] = str(path)
            script = (
                "$lease=[IO.File]::Open($env:LOCK_TEST_PATH,"
                "[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read);"
                "$concurrentReadable=$false;"
                "try{$reader=[IO.File]::Open($env:LOCK_TEST_PATH,"
                "[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite);"
                "$reader.Dispose();$concurrentReadable=$true}catch{};"
                "$blocked=$false;"
                "try{$writer=[IO.File]::Open($env:LOCK_TEST_PATH,"
                "[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::None);"
                "$writer.Dispose()}catch{$blocked=$true};"
                "$deleteBlocked=$false;"
                "try{Remove-Item -LiteralPath $env:LOCK_TEST_PATH -Force -ErrorAction Stop}"
                "catch{$deleteBlocked=$true};"
                "$lease.Dispose();$releasedWritable=$false;"
                "try{$writer=[IO.File]::Open($env:LOCK_TEST_PATH,"
                "[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::None);"
                "$writer.Dispose();$releasedWritable=$true}catch{};"
                "[ordered]@{concurrent_readable=$concurrentReadable;blocked=$blocked;"
                "delete_blocked=$deleteBlocked;"
                "released_writable=$releasedWritable}|"
                "ConvertTo-Json -Compress"
            )
            completed = subprocess.run(
                [powershell, "-NoProfile", "-Command", script],
                text=True,
                capture_output=True,
                timeout=30,
                env=environment,
                check=False,
            )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout.strip())
        self.assertTrue(result["concurrent_readable"])
        self.assertTrue(result["blocked"])
        self.assertTrue(result["delete_blocked"])
        self.assertTrue(result["released_writable"])


if __name__ == "__main__":
    unittest.main()
