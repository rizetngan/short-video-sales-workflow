"""Contract tests for V2 candidate selection and exact final-manifest validation."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import docx
from docx.shared import RGBColor


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


capacity = load_module("bridge_capacity", ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "bridge_capacity.py")
manifest_builder = load_module("build_final_manifest", ROOT / "skills" / "video-recombiner" / "scripts" / "build_final_manifest.py")
workflow = load_module("run_workflow", ROOT / "scripts" / "run_workflow.py")
environment_gate = load_module("environment_onboarding_gate_test", ROOT / "scripts" / "environment_onboarding_gate.py")
transcriber = load_module("transcribe_sensevoice_api", ROOT / "scripts" / "transcribe_sensevoice_api.py")


def candidate(candidate_id: str, hook: str, product: str, cta: str, bridge_id: str = "") -> dict:
    segments = [
        {"role": "hook", "material_id": f"K-{hook}", "text": hook, "source_type": "source_exact"},
    ]
    if bridge_id:
        segments.append({"role": "bridge", "bridge_id": bridge_id, "text": f"{bridge_id}桥接", "source_type": "ai_bridge"})
    segments.extend([
        {"role": "product", "material_id": f"P-{product}", "text": product, "source_type": "source_exact"},
        {"role": "cta", "material_id": f"CTA-{cta}", "text": cta, "source_type": "source_exact"},
    ])
    return {"candidate_id": candidate_id, "status": "eligible", "semantic_check": {"kp_score": 3 if bridge_id else 4, "p_cta_score": 5}, "segments": segments}


def semantic_payload(source_texts: dict[str, dict[str, str]]) -> dict:
    dimensions = ("audience", "pain", "scene", "topic", "answer_type")
    taxonomy = {dimension: [{"id": f"{dimension}-shared", "label": dimension}] for dimension in dimensions}
    material_semantics = {}
    for materials in source_texts.values():
        for material_id, text in materials.items():
            material_semantics[material_id] = {
                dimension: [{"id": f"{dimension}-shared", "evidence": text}]
                for dimension in dimensions
            }
    return {"semantic_taxonomy": taxonomy, "material_semantics": material_semantics}


def disjoint_semantic_payload(source_texts: dict[str, dict[str, str]]) -> dict:
    dimensions = ("audience", "pain", "scene", "topic", "answer_type")
    taxonomy = {dimension: [] for dimension in dimensions}
    material_semantics = {}
    for materials in source_texts.values():
        for material_id, text in materials.items():
            material_semantics[material_id] = {}
            for dimension in dimensions:
                label_id = f"{dimension}-{material_id}"
                taxonomy[dimension].append({"id": label_id, "label": label_id})
                material_semantics[material_id][dimension] = [{"id": label_id, "evidence": text}]
    return {"semantic_taxonomy": taxonomy, "material_semantics": material_semantics}


def apply_semantic_contract(plan: dict, source_texts: dict[str, dict[str, str]]) -> dict:
    audit = plan["coverage_audit"]
    bridge_pairs = {
        (item["hook_id"], item["product_id"])
        for item in audit.get("bridge_reviews", [])
        if item.get("decision") == "bridge" or isinstance(item.get("bridge"), dict)
    }
    audit["bridge_reviews"] = [
        item for item in audit.get("bridge_reviews", [])
        if (item["hook_id"], item["product_id"]) in bridge_pairs
    ]
    for entry in audit["k_to_p"]:
        pair = (entry["hook_id"], entry["product_id"])
        relationship = str(entry.get("semantic_judgment", {}).get("relationship", ""))
        if relationship not in {"direct", "bridge", "unrelated"}:
            relationship = "bridge" if pair in bridge_pairs else ("direct" if entry.get("associated") else "unrelated")
        entry["hook_evidence"] = source_texts["hook"][entry["hook_id"]]
        entry["product_evidence"] = source_texts["product"][entry["product_id"]]
        entry["semantic_judgment"] = {
            "relationship": relationship,
            "hook_meaning": source_texts["hook"][entry["hook_id"]],
            "product_meaning": source_texts["product"][entry["product_id"]],
            "semantic_gap": "由逐对语义审查确认。",
            "verdict_reason": entry["reason"],
        }
    for candidate_item in plan.get("candidates", []):
        check = candidate_item.setdefault("semantic_check", {})
        segments = {segment["role"]: segment for segment in candidate_item["segments"]}
        kp = next(item for item in audit["k_to_p"] if item["hook_id"] == segments["hook"]["material_id"] and item["product_id"] == segments["product"]["material_id"])
        pc = next(item for item in audit["p_to_cta"] if item["product_id"] == segments["product"]["material_id"] and item["cta_id"] == segments["cta"]["material_id"])
        check.update({"kp_score": kp["score"], "p_cta_score": pc["score"], "continuity_review": "整条连读语义成立。"})
    return plan


def gate_fixture(root: Path) -> tuple[Path, dict, dict]:
    fingerprint = "a" * 64
    attempt_id = "b" * 32
    selected = {
        "controller_python": sys.executable,
        "sensevoice_python": None,
        "bgm_gpu_python": str(root / "bgm-gpu" / "python.exe"),
        "bgm_cpu_python": None,
        "bgm_python": str(root / "bgm-gpu" / "python.exe"),
        "api_contract_sha256": "c" * 64,
    }
    persisted = {
        "status": "passed",
        "attempt_id": attempt_id,
        "host": {"fingerprint_sha256": fingerprint},
        "sensevoice": {"profile": "remote", "root": None, "api_url": "https://example.invalid/asr"},
        "environments": {"controller": {"python": sys.executable}},
        "doctor": {"result": {
            "sensevoice_mode": "Any",
            "modelscope_cache": None,
            "bgm_model_cache": str(root / "bgm-cache"),
            "selected": selected,
        }},
    }
    base_hash = environment_gate.environment_reports.canonical_bytes(persisted)
    persisted["report_sha256"] = environment_gate.hashlib.sha256(base_hash).hexdigest()
    latest = root / "日志" / "environment-deployment" / f"{fingerprint}.json"
    latest.parent.mkdir(parents=True)
    latest.write_text(json.dumps(persisted, ensure_ascii=False), encoding="utf-8")
    history = root / "日志" / "environment_deployment.jsonl"
    history.write_text("{}\n", encoding="utf-8")
    current_doctor = {
        "attempt_id": attempt_id,
        "overall": "pass",
        "acceptance_eligible": True,
        "selected": dict(selected),
    }
    return latest, persisted, current_doctor


@contextmanager
def mocked_gate_dependencies(
    latest: Path,
    persisted: dict,
    current_doctor: dict,
    *,
    run_error: Exception | None = None,
):
    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(environment_gate.environment_reports, "current_host_identity", return_value={"computer_name": "HOST", "os": "Windows_NT", "architecture": "X64"}))
        stack.enter_context(mock.patch.object(environment_gate.environment_reports, "host_fingerprint", return_value=persisted["host"]["fingerprint_sha256"]))
        stack.enter_context(mock.patch.object(environment_gate.environment_reports, "per_host_latest_path", return_value=latest))
        validate_mock = stack.enter_context(mock.patch.object(environment_gate.environment_reports, "validate"))
        yield None, validate_mock


class V2ContractTests(unittest.TestCase):
    def test_environment_deployment_instruction_is_mandatory_and_complete(self):
        instruction_name = "项目接入指令.txt"
        for relative in ("AGENTS.md", "ONBOARDING.md", "README.md", "docs/ENVIRONMENT.md"):
            content = (ROOT / relative).read_text(encoding="utf-8-sig")
            self.assertIn(instruction_name, content, relative)
        instruction = (ROOT / instruction_name).read_text(encoding="utf-8-sig")
        for required in (
            "GPU 环境", "setup_gpu.ps1", "doctor_gpu.ps1", "environment-gpu", "controller_python",
            ".cache\\modelscope", ".cache\\audio-separator-models",
        ):
            self.assertIn(required, instruction)
        for obsolete in ("environment_onboarding_plan.py", "report_status=passed", "Cpu|Gpu|Both"):
            self.assertNotIn(obsolete, instruction)

    def test_project_skills_never_publish_a_bare_workflow_python_command(self):
        references = (
            "skills/video-recombiner/SKILL.md",
            "skills/outbound-video-workflow/SKILL.md",
            "skills/outbound-video-workflow/references/workflow-contract.md",
            "skills/outbound-video-workflow/references/stage-task-cards.md",
            "skills/copy-tag-recomposer/SKILL.md",
        )
        forbidden = "python scripts\\run_workflow.py"
        for relative in references:
            content = (ROOT / relative).read_text(encoding="utf-8-sig")
            self.assertNotIn(forbidden, content, relative)
            self.assertIn("$ControllerPython", content, relative)

    def test_versioned_bgm_environments_are_preferred(self):
        candidates = workflow.bgm_python_candidates(Path("X:/workflow"))
        self.assertEqual([label for _, label in candidates], ["gpu", "gpu"])
        self.assertIn(".venv-bgm-gpu-v3_2", str(candidates[0][0]))
        self.assertIn(".venv-bgm-gpu", str(candidates[1][0]))

    def test_transcription_reuses_complete_pair_without_api_client(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video_dir, srt_dir, text_dir = root / "视频", root / "srt", root / "纯文本"
            for path in (video_dir, srt_dir, text_dir):
                path.mkdir()
            (video_dir / "样片.mp4").write_bytes(b"video")
            (text_dir / "样片.txt").write_text("有效转写", encoding="utf-8")
            (srt_dir / "样片.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n有效转写\n", encoding="utf-8")
            args = type("Args", (), {"video_dir": video_dir, "srt_dir": srt_dir, "text_dir": text_dir, "report": root / "report.json", "staging_dir": root / "stage", "api_url": "http://127.0.0.1:7860", "language": "auto", "retries": 1})()
            report = transcriber.run(args)
            self.assertEqual(report["generated_count"], 0)
            self.assertEqual(report["reused_count"], 1)

    def test_transcription_rejects_partial_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video_dir, srt_dir, text_dir = root / "视频", root / "srt", root / "纯文本"
            for path in (video_dir, srt_dir, text_dir):
                path.mkdir()
            (video_dir / "样片.mp4").write_bytes(b"video")
            (text_dir / "样片.txt").write_text("残缺", encoding="utf-8")
            args = type("Args", (), {"video_dir": video_dir, "srt_dir": srt_dir, "text_dir": text_dir, "report": root / "report.json", "staging_dir": root / "stage", "api_url": "http://127.0.0.1:7860", "language": "auto", "retries": 1})()
            with self.assertRaisesRegex(ValueError, "Incomplete transcript pair"):
                transcriber.run(args)

    def test_root_videos_are_auto_archived_into_canonical_input_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "样片.mp4"
            source.write_bytes(b"video")
            video_dir, srt_dir, text_dir = workflow.prepare_input_dirs(root)
            self.assertEqual(video_dir, root / "输入" / "视频")
            self.assertFalse(source.exists())
            self.assertTrue((video_dir / "样片.mp4").is_file())
            self.assertTrue(srt_dir.is_dir())
            self.assertTrue(text_dir.is_dir())

    def test_bridge_count_does_not_require_fixed_confirmation_text(self):
        self.assertFalse(hasattr(workflow, "validate_bridge_confirmation"))

    def test_metadata_actions_do_not_require_runtime_gate(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory)
            argv = ["run_workflow.py", "--project", str(project), "--recover-log"]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(
                workflow, "enforce_environment_onboarding_gate"
            ) as gate_mock:
                workflow.main()
            gate_mock.assert_not_called()

    def test_environment_gate_probes_local_api_without_legacy_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = {"status": "passed", "contract": "ok"}
            with mock.patch.object(environment_gate, "_probe", return_value=probe) as probe_mock, mock.patch.object(
                environment_gate, "_start"
            ) as start_mock:
                result = environment_gate.enforce_environment_onboarding_gate(root, "http://127.0.0.1:7860", sys.executable)
            self.assertEqual(result["api_url"], "http://127.0.0.1:7860")
            self.assertEqual(result["probe"], probe)
            self.assertIsNone(result["service_start"])
            probe_mock.assert_called_once()
            start_mock.assert_not_called()

    def test_environment_gate_uses_repository_modelscope_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(environment_gate._modelscope_cache(root), root.resolve() / ".cache" / "modelscope")

    def test_gpu_onboarding_scripts_share_cache_and_receipt_contract(self):
        setup = (ROOT / "scripts" / "setup_gpu.ps1").read_text(encoding="utf-8-sig")
        doctor = (ROOT / "scripts" / "doctor_gpu.ps1").read_text(encoding="utf-8-sig")
        for content in (setup, doctor):
            self.assertIn(".cache\\modelscope", content)
            self.assertIn(".cache\\audio-separator-models", content)
            self.assertIn("SenseVoiceMode Gpu", content)
            self.assertIn("BgmMode Gpu", content)
        self.assertIn("-RequireSenseVoice", doctor)
        self.assertIn("-RequireBgm", doctor)
        self.assertIn("$report.selected", doctor)
        self.assertIn("日志\\environment-gpu", doctor)
        self.assertNotIn("else { 'python' }", setup)

    def test_state_machine_rejects_invalid_transition(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            workflow.write_state(project, "transcription", ["transcription"])
            workflow.write_state(project, "preflight", ["transcription", "preflight"])
            with self.assertRaisesRegex(RuntimeError, "非法状态转移"):
                workflow.write_state(project, "done", ["preflight", "video-mix"])

    def test_final_review_must_bind_to_current_word_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            word = root / "重组文案成品.docx"
            review = root / "终稿语义复核.md"
            word.write_bytes(b"first version")
            spec, _ = workflow.load_workflow_spec()
            review.write_text(
                f"工作流版本：{spec['workflow_version']}\n"
                f"终稿 SHA-256：{workflow.sha256_file(word)}\n"
                "文案001 K→P：通过；P→CTA：通过；结论：通过\n",
                encoding="utf-8",
            )
            workflow.validate_final_semantic_review(review, ["文案001"], word)
            word.write_bytes(b"changed after review")
            with self.assertRaisesRegex(RuntimeError, "哈希不一致"):
                workflow.validate_final_semantic_review(review, ["文案001"], word)

    def test_material_root_remains_at_project_root(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            self.assertEqual(paths["materials"], project / "素材")
            self.assertNotEqual(paths["materials"], project / "工作区" / "素材")

    def test_incomplete_log_is_recovered_by_execution_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            workflow.append_execution_log(project, action="test", stage="preflight", result="started", process_id=999999)
            workflow.validate_execution_guard(project)
            self.assertEqual(workflow.incomplete_execution_events(workflow.read_execution_log(project)), [])

    def test_active_log_cannot_be_recovered_or_restarted(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            workflow.append_execution_log(project, action="test", stage="preflight", result="started")
            with self.assertRaisesRegex(RuntimeError, "仍在运行"):
                workflow.recover_execution_log(project)
            with self.assertRaisesRegex(RuntimeError, "仍在运行"):
                workflow.validate_execution_guard(project)

    def test_artifact_changes_are_checked_by_the_owning_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            artifact_dir = project / "artifact"
            artifact_dir.mkdir()
            (artifact_dir / "one.txt").write_text("first", encoding="utf-8")
            workflow.write_state(project, "transcription", ["transcription"])
            workflow.write_state(project, "preflight", ["transcription", "preflight"], {"artifact_dir": str(artifact_dir)})
            (artifact_dir / "two.txt").write_text("changed", encoding="utf-8")
            workflow.validate_execution_guard(project)

    def test_same_version_state_is_not_blocked_by_historical_spec_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            workflow.write_state(project, "transcription", ["transcription"])
            workflow.write_state(project, "preflight", ["transcription", "preflight"])
            state_file = workflow.state_path(project)
            state = json.loads(state_file.read_text(encoding="utf-8"))
            state["workflow_spec_sha256"] = "outdated"
            state_file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            workflow.validate_state_compatibility(project)
            self.assertEqual(workflow.read_state(project)["current_stage"], "preflight")
            self.assertEqual(workflow.read_state(project)["workflow_version"], workflow.load_workflow_spec()[0]["workflow_version"])

    def test_legacy_state_is_migrated_once_with_audit_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            state_file = workflow.state_path(project)
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(json.dumps({"project_root": str(project), "current_stage": "waiting-for-bridge-count", "completed_stages": ["video-split"], "artifacts": {}}, ensure_ascii=False), encoding="utf-8")
            workflow.validate_execution_guard(project)
            state = workflow.read_state(project)
            spec, spec_hash = workflow.load_workflow_spec()
            self.assertEqual(state["workflow_version"], spec["workflow_version"])
            self.assertNotIn("workflow_spec_sha256", state)
            self.assertEqual(state["state_schema_version"], 2)
            records = workflow.read_execution_log(project)
            self.assertEqual(records[-1]["action"], "legacy-state-migration")

    def test_any_same_version_hash_is_migrated(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            workflow.write_state(project, "transcription", ["transcription"])
            state = workflow.read_state(project)
            state["workflow_version"] = "4.1.0"
            workflow.write_json_atomic(workflow.state_path(project), state)
            workflow.validate_state_compatibility(project)
            self.assertEqual(workflow.read_state(project)["workflow_version"], workflow.load_workflow_spec()[0]["workflow_version"])
            records = workflow.read_execution_log(project)
            self.assertEqual(records[-1]["action"], "workflow-state-migration")

    def test_controller_validates_agent_outputs_and_advances_one_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            workflow.write_state(project, "transcription", ["transcription"])
            workflow.write_state(project, "preflight", ["transcription", "preflight"])
            workflow.write_state(project, "copy-cleaning", ["transcription", "preflight", "copy-cleaning"])
            workflow.write_state(project, "preroll-extract", ["transcription", "preflight", "copy-cleaning", "preroll-extract"])
            workflow.write_state(project, "remove-bgm", ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm"])
            workflow.write_state(project, "copy-decompose", ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm"])
            paths["clean_docx"].write_bytes(b"docx")
            paths["decompose_report"].write_text("report\n- [x] 人工复核拆分边界", encoding="utf-8")
            for key in ("hook", "product", "cta"):
                (paths[key] / "文案001.txt").write_text(key, encoding="utf-8")
            workflow.write_json_atomic(paths["decompose_source_map"], {"schema_version": "1.0", "copies": [{"copy_id": "文案001", "source_id": "demo_001", "roles": ["hook", "product", "cta"], "missing_roles": []}]})
            workflow.validate_and_advance_agent_stage(project, "copy-decompose")
            state = workflow.read_state(project)
            self.assertEqual(state["current_stage"], "video-split")
            self.assertIn("copy-decompose", state["completed_stages"])

    def test_active_controller_lock_returns_in_progress_instead_of_blocking(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            lock = workflow.ProjectExecutionLock(project, "controller")
            paths["logs"].joinpath("workflow_controller.lock").write_text(
                json.dumps({"pid": 12345, "action": "controller"}), encoding="utf-8"
            )
            with mock.patch.object(workflow, "process_is_running", return_value=True):
                result = lock.acquire()
            self.assertEqual(result["status"], "in_progress")
            self.assertEqual(result["reason"], "controller_already_running")
            self.assertTrue(result["keep_turn_open"])
            self.assertTrue(result["terminal_condition"])
            self.assertFalse(lock._held)

    def test_stale_or_corrupt_lock_is_recoverable_when_no_worker_is_alive(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            lock_path = paths["logs"] / "workflow_controller.lock"
            lock_path.write_text("not-json", encoding="utf-8")
            with mock.patch.object(workflow, "process_is_running", return_value=False), \
                 mock.patch.object(workflow, "active_execution_event", return_value=None):
                result = workflow.ProjectExecutionLock(project, "controller").acquire()
            self.assertIsNone(result)
            self.assertTrue(lock_path.exists())

    def test_orphaned_media_worker_is_reported_as_in_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            (paths["logs"] / "workflow_controller.lock").write_text(json.dumps({"pid": 12345}), encoding="utf-8")
            child = {"process_id": 54321, "stage": "video-split"}
            with mock.patch.object(workflow, "process_is_running", return_value=False), \
                 mock.patch.object(workflow, "active_execution_event", return_value=child):
                result = workflow.ProjectExecutionLock(project, "controller").acquire()
            self.assertEqual(result["status"], "in_progress")
            self.assertEqual(result["owner"], "media-worker")
            self.assertEqual(result["pid"], 54321)

    def test_lock_is_preserved_when_worker_outlives_controller(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            lock = workflow.ProjectExecutionLock(project, "controller")
            self.assertIsNone(lock.acquire())
            with mock.patch.object(workflow, "active_execution_event", return_value={"process_id": 54321}):
                lock.release()
            self.assertTrue((paths["logs"] / "workflow_controller.lock").exists())

    def test_workflow_spec_contains_machine_readable_stage_contracts(self):
        spec, _ = workflow.load_workflow_spec()
        expected = {"transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose", "video-split", "candidate-recompose", "candidate-finalize", "bridge-selection", "final-semantic-review", "video-mix"}
        self.assertEqual(set(spec["stages"]), expected)
        for stage in spec["stages"].values():
            self.assertTrue(stage["inputs"])
            self.assertTrue(stage["outputs"])
            self.assertTrue(stage["validator"])
        self.assertNotIn("工作区/桥接容量表.md", spec["stages"]["candidate-recompose"]["outputs"])
        self.assertNotIn("工作区/桥接容量表.md", spec["stages"]["video-split"]["outputs"])
        self.assertIn("工作区/桥接容量表.md", spec["stages"]["candidate-finalize"]["outputs"])
        self.assertEqual(spec["actions"]["prepare-final-review"]["from_stages"], ["waiting-for-bridge-and-final-word"])
        self.assertEqual(spec["environment"]["bgm_model"], "model_bs_roformer_ep_317_sdr_12.9755.ckpt")

    def test_next_task_returns_single_read_only_handoff(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            workflow.write_state(project, "transcription", ["transcription"])
            workflow.write_state(project, "preflight", ["transcription", "preflight"])
            workflow.write_state(project, "copy-cleaning", ["transcription", "preflight", "copy-cleaning"])
            workflow.write_state(project, "preroll-extract", ["transcription", "preflight", "copy-cleaning", "preroll-extract"])
            workflow.write_state(project, "remove-bgm", ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm"])
            workflow.write_state(project, "copy-decompose", ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm"], waiting=False)
            handoff = workflow.next_task(project)
            self.assertEqual(handoff["next_action"], "/文案拆解")
            self.assertIn("copy-decompose", handoff["command"])

    def test_internal_agent_handoffs_are_marked_for_same_task_auto_continue(self):
        internal_stages = [
            "copy-decompose",
            "video-split",
            "candidate-recompose",
            "candidate-finalize",
            "final-semantic-review",
            "video-mix",
        ]
        paths_to_stage = {
            "copy-decompose": ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose"],
            "video-split": ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose", "video-split"],
            "candidate-recompose": ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose", "video-split", "candidate-recompose"],
            "candidate-finalize": ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose", "video-split", "candidate-recompose", "candidate-finalize"],
            "final-semantic-review": ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose", "video-split", "candidate-recompose", "candidate-finalize", "waiting-for-bridge-count", "waiting-for-bridge-and-final-word", "final-semantic-review"],
            "video-mix": ["transcription", "preflight", "copy-cleaning", "preroll-extract", "remove-bgm", "copy-decompose", "video-split", "candidate-recompose", "candidate-finalize", "waiting-for-bridge-count", "waiting-for-bridge-and-final-word", "final-semantic-review", "video-mix"],
        }
        for target in internal_stages:
            with tempfile.TemporaryDirectory() as directory:
                project = Path(directory)
                completed = []
                for stage in paths_to_stage[target]:
                    is_gate = stage in {"waiting-for-bridge-count", "waiting-for-bridge-and-final-word"}
                    workflow.write_state(project, stage, completed, waiting=is_gate, actions=["用户处理"] if is_gate else [])
                    if stage == target:
                        continue
                    completed.append(stage)
                handoff = workflow.next_task(project)
                self.assertTrue(handoff["auto_continue"])
                self.assertFalse(handoff["user_gate"])
                self.assertEqual(handoff["required_user_actions"], [])

        spec, _ = workflow.load_workflow_spec()
        self.assertEqual(
            spec["automatic_states"],
            [
                "copy-decompose",
                "video-split",
                "candidate-recompose",
                "candidate-finalize",
                "final-semantic-review",
                "video-mix",
            ],
        )

    def test_only_real_human_gates_keep_waiting_for_prefix(self):
        spec, _ = workflow.load_workflow_spec()
        waiting_stages = {stage for stage in spec["state_transitions"] if stage.startswith("waiting-for-")}
        self.assertEqual(waiting_stages, {"waiting-for-bridge-count", "waiting-for-bridge-and-final-word"})
        self.assertEqual(set(spec["user_gate_stages"]), waiting_stages)

    def test_legacy_internal_waiting_stage_migrates_to_active_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            spec, _ = workflow.load_workflow_spec()
            legacy = {
                "schema_version": "2.1",
                "workflow_version": "3.3.2",
                "workflow_spec_sha256": "legacy",
                "current_stage": "waiting-for-video-mix",
                "completed_stages": ["final-semantic-review"],
                "artifacts": {},
                "waiting_for_user": True,
                "required_user_actions": ["continue"],
                "next_stage": "waiting-for-video-mix",
            }
            workflow.write_json_atomic(workflow.state_path(project), legacy)
            workflow.validate_state_compatibility(project)
            state = workflow.read_state(project)
            self.assertEqual(state["current_stage"], "video-mix")
            self.assertFalse(state["waiting_for_user"])
            self.assertEqual(state["required_user_actions"], [])
            self.assertEqual(state["next_stage"], "video-mix")
            self.assertEqual(state["workflow_version"], spec["workflow_version"])

    def test_capacity_respects_bridge_count_and_overlap(self):
        plan = {"schema_version": "2.1", "product_id": "single-product", "candidates": [candidate("C-1", "钩子一", "卖点一", "引导一"), candidate("C-2", "钩子二", "卖点二", "引导二", "B-1"), candidate("C-3", "钩子三", "卖点三", "引导三", "B-2")]}
        valid = capacity.validate_plan(plan)
        rows = capacity.build_capacity_rows(valid)
        self.assertEqual(rows[0]["recipe_count"], 1)
        self.assertEqual(rows[-1]["bridge_count"], 2)
        selected_bridges, selected = capacity.choose_bridges(valid, 1)
        self.assertEqual(len(selected_bridges), 1)
        self.assertGreaterEqual(len(selected), 2)

    def test_capacity_report_distinguishes_direct_and_bridge_dependent_recipes(self):
        rows = [
            {"bridge_count": 0, "recipe_count": 3, "solver_status": "feasible", "selected_bridge_ids": []},
            {"bridge_count": 1, "recipe_count": 4, "solver_status": "feasible", "selected_bridge_ids": ["B-1"]},
        ]
        report = capacity.capacity_markdown(rows, history_count=12)
        self.assertIn("历史方案数：12", report)
        self.assertIn("现有素材", report)
        self.assertIn("完成 1 条", report)

    def test_legacy_source_map_remains_history_without_finished_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            segments = []
            for role, folder, text in (
                ("hook", "开头钩子", "旧钩子"),
                ("product", "产品信息", "旧卖点"),
                ("cta", "下单引导", "旧引导"),
            ):
                video = paths[{"hook": "hook", "product": "product", "cta": "cta"}[role]] / f"旧_{role}.mp4"
                srt = video.with_suffix(".srt")
                video.write_bytes(role.encode("utf-8"))
                srt.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n", encoding="utf-8")
                (video.parent / "文案001.txt").write_text(text, encoding="utf-8")
                material_id = workflow.cumulative_library._material_id(role, video, text)
                segments.append({"role": role, "material_id": material_id, "text": text})
            workflow.cumulative_library.reconcile_physical_materials(project)
            legacy_segments = [
                {**segment, "material_id": {"hook": "K-文案001", "product": "P-文案001", "cta": "CTA-文案001"}[segment["role"]]}
                for segment in segments
            ]
            workflow.write_json_atomic(paths["source_map"], [{
                "copy_id": "文案 01", "segments": legacy_segments,
                "core_durations_ms": {item["material_id"]: 1000 for item in legacy_segments},
            }])
            workflow.write_json_atomic(paths["final_manifest"], {"copies": [{"copy_id": "文案 01", "segments": legacy_segments}]})

            workflow.prepare_startup_baseline(project)

            self.assertEqual(len(workflow.cumulative_library.active_history(project)), 1)
            registry = workflow.cumulative_library.load_registry(project)
            self.assertEqual(len(registry["selections"]), 1)
            registered = next(iter(registry["selections"].values()))["copies"][0]
            self.assertEqual(set(registered["core_material_ids"]), {item["material_id"] for item in segments})
            audit = json.loads(workflow.cumulative_library.inventory_audit_path(project).read_text(encoding="utf-8"))
            self.assertEqual(audit["startup_baseline"]["history_count"], 1)

    def test_duration_overlap_ignores_bridge_and_uses_shorter_core_recipe(self):
        first = candidate("C-1", "钩子一", "卖点一", "引导一", "B-1")
        second = candidate("C-2", "钩子一", "卖点一", "引导二", "B-2")
        durations = {"K-钩子一": 1000, "P-卖点一": 1000, "CTA-引导一": 1000, "CTA-引导二": 1000}
        first_core = capacity.core_durations(first, durations)
        second_core = capacity.core_durations(second, durations)
        self.assertAlmostEqual(capacity.duration_overlap(first_core, second_core), 2 / 3)
        self.assertEqual(len(capacity.optimal_candidates([first, second], 2, [], durations)), 1)

    def test_capacity_avoids_greedy_candidate_order_trap(self):
        greedy_trap = candidate("A", "一", "一", "一")
        left = candidate("B", "一", "一", "二")
        right = candidate("C", "一", "二", "一")
        greedy_trap["semantic_check"] = {"kp_score": 5, "p_cta_score": 5}
        durations = {"K-一": 1000, "P-一": 1000, "CTA-一": 1000, "CTA-二": 1000, "P-二": 1000}
        selected = capacity.optimal_candidates([greedy_trap, left, right], 0, [], durations)
        self.assertEqual([item["candidate_id"] for item in selected], ["B", "C"])

    def test_capacity_rejects_different_bridge_ids_with_same_text(self):
        first = candidate("C-1", "钩子一", "卖点一", "引导一", "B-1")
        second = candidate("C-2", "钩子二", "卖点二", "引导二", "B-2")
        first["segments"][1]["text"] = "针对当前断点的桥接句"
        second["segments"][1]["text"] = "针对当前断点的桥接句。"
        plan = {"schema_version": "2.1", "product_id": "single-product", "candidates": [first, second]}
        with self.assertRaisesRegex(ValueError, "duplicate bridge text"):
            capacity.validate_plan(plan)

    def test_candidate_validation_uses_edge_binding_instead_of_global_text_uniqueness(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            paths = workflow.ensure_dirs(project)
            for stem, value in (("文案006", "六号"), ("文案007", "七号")):
                (paths["hook"] / f"{stem}.txt").write_text(f"钩子{value}", encoding="utf-8")
                (paths["product"] / f"{stem}.txt").write_text(f"产品{value}", encoding="utf-8")
                (paths["cta"] / f"{stem}.txt").write_text(f"行动{value}", encoding="utf-8")
            candidates = []
            for number, bridge_text in (("006", "桥接六"), ("007", "桥接七")):
                candidates.append({
                    "candidate_id": f"C-{number}", "status": "eligible",
                    "semantic_check": {
                        "hook_question": f"如何解决核心问题（文案{number}）？", "product_answer": "产品系统回答需求",
                        "reason": "钩子文案，产品对应回答", "hook_evidence": f"钩子{'六号' if number == '006' else '七号'}",
                        "product_evidence": f"产品{'六号' if number == '006' else '七号'}", "cta_evidence": f"行动{'六号' if number == '006' else '七号'}",
                        "bridge_gap": "缺少具体过渡", "bridge_target": "引向产品方法", "bridge_fit_reason": "承接问题并引出方法",
                        "boundary_complete": True, "fact_check": "passed", "continuity_review": "整条连读语义成立。", "kp_score": 1, "p_cta_score": 1,
                    },
                    "segments": [
                        {"role": "hook", "material_id": f"K-文案{number}", "text": f"钩子{'六号' if number == '006' else '七号'}"},
                        {"role": "bridge", "bridge_id": f"B-{number}", "text": bridge_text, "fact_ids": ["F-1"]},
                        {"role": "product", "material_id": f"P-文案{number}", "text": f"产品{'六号' if number == '006' else '七号'}"},
                        {"role": "cta", "material_id": f"CTA-文案{number}", "text": f"行动{'六号' if number == '006' else '七号'}"},
                    ],
                })
            audit = {
                "hook_material_ids": ["K-文案006", "K-文案007"],
                "product_material_ids": ["P-文案006", "P-文案007"],
                "cta_material_ids": ["CTA-文案006", "CTA-文案007"],
                "k_to_p": [
                    {"hook_id": hook, "product_id": product, "score": 1, "reason": "仅为模板化检查准备的非关联配对", "associated": False,
                     "semantic_judgment": {"relationship": "direct", "hook_meaning": "问题", "product_meaning": "回答", "verdict_reason": "非关联", "semantic_gap": "不成立"}}
                    for hook in ("K-文案006", "K-文案007")
                    for product in ("P-文案006", "P-文案007")
                ],
                "p_to_cta": [
                    {"product_id": product, "cta_id": cta, "score": 1, "reason": "仅为模板化检查准备的非合格配对"}
                    for product in ("P-文案006", "P-文案007")
                    for cta in ("CTA-文案006", "CTA-文案007")
                ],
                "bridge_reviews": [], "blocked_bridge_paths": [],
                "summary": {"k_to_p_pairs": 4, "p_to_cta_pairs": 4, "direct_paths": 0, "bridge_paths": 0, "blocked_bridge_paths": 0},
            }
            plan = {"schema_version": "2.1", "product_id": "product", "product_card": {"product_name": "产品", "target_audience": "受众", "source_facts": [{"fact_id": "F-1"}]}, "coverage_audit": audit, "candidates": candidates, "evaluation_summary": {"eligible_count": 2, "evaluated_paths": 2}}
            paths["candidate_plan"].write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            paths["recompose_md"].write_text("说明", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Bridge 存在性与 K→P"):
                workflow.validate_candidates(project, paths)

    def test_candidate_coverage_requires_every_qualified_bridge_path(self):
        source_texts = {
            "hook": {"K-文案001": "钩子"},
            "product": {"P-文案001": "卖点"},
            "cta": {"CTA-文案001": "引导"},
        }
        audit = {
            "hook_material_ids": ["K-文案001"], "product_material_ids": ["P-文案001"], "cta_material_ids": ["CTA-文案001"],
            "k_to_p": [{"hook_id": "K-文案001", "product_id": "P-文案001", "score": 3, "reason": "需要承接", "associated": True, "shared_dimensions": ["audience:audience-shared", "pain:pain-shared", "scene:scene-shared", "topic:topic-shared", "answer_type:answer_type-shared"]}],
            "p_to_cta": [{"product_id": "P-文案001", "cta_id": "CTA-文案001", "score": 4, "reason": "可自然引导"}],
            "bridge_reviews": [{
                "hook_id": "K-文案001", "product_id": "P-文案001", "decision": "bridge",
                "bridge": {"bridge_id": "B-001", "text": "承接句", "bridge_gap": "需要承接", "bridge_target": "引向卖点", "bridge_fit_reason": "补足语义跳跃", "fact_ids": ["F-1"], "unsupported_inferences": []},
            }],
            "blocked_bridge_paths": [],
            "summary": {"k_to_p_pairs": 1, "p_to_cta_pairs": 1, "direct_paths": 0, "bridge_paths": 1, "blocked_bridge_paths": 0},
        }
        plan = apply_semantic_contract({"product_card": {"source_facts": [{"fact_id": "F-1"}]}, "coverage_audit": audit, "candidates": [], **semantic_payload(source_texts)}, source_texts)
        with self.assertRaisesRegex(RuntimeError, "缺少桥接路径 1 条"):
            workflow.validate_candidate_coverage(plan, source_texts)
        plan["candidates"] = [{
            "candidate_id": "C-001", "status": "eligible",
            "segments": [
                {"role": "hook", "material_id": "K-文案001"},
                {"role": "bridge", "bridge_id": "B-001"},
                {"role": "product", "material_id": "P-文案001"},
                {"role": "cta", "material_id": "CTA-文案001"},
            ],
        }]
        workflow.validate_candidate_coverage(plan, source_texts)

    def test_candidate_coverage_uses_relationship_not_kp_score(self):
        source_texts = {
            "hook": {"K-文案001": "钩子"},
            "product": {"P-文案001": "卖点"},
            "cta": {"CTA-文案001": "引导"},
        }
        audit = {
            "hook_material_ids": ["K-文案001"], "product_material_ids": ["P-文案001"], "cta_material_ids": ["CTA-文案001"],
            "k_to_p": [{"hook_id": "K-文案001", "product_id": "P-文案001", "score": 1, "reason": "低分但审查仍需独立判断", "associated": True, "shared_dimensions": ["audience:audience-shared", "pain:pain-shared", "scene:scene-shared", "topic:topic-shared", "answer_type:answer_type-shared"]}],
            "p_to_cta": [{"product_id": "P-文案001", "cta_id": "CTA-文案001", "score": 4, "reason": "可引导"}],
            "bridge_reviews": [],
            "blocked_bridge_paths": [],
            "summary": {"k_to_p_pairs": 1, "p_to_cta_pairs": 1, "direct_paths": 1, "bridge_paths": 0, "blocked_bridge_paths": 0},
        }
        plan = apply_semantic_contract({"coverage_audit": audit, **semantic_payload(source_texts), "candidates": [{
            "candidate_id": "C-001", "status": "eligible", "segments": [
                {"role": "hook", "material_id": "K-文案001"},
                {"role": "product", "material_id": "P-文案001"},
                {"role": "cta", "material_id": "CTA-文案001"},
            ],
        }]}, source_texts)
        workflow.validate_candidate_coverage(plan, source_texts)

    def test_candidate_coverage_allows_semantically_unrelated_cross_source_pairs(self):
        source_texts = {
            "hook": {"K-文案001": "先解决表达卡顿", "K-文案002": "再解决做题速度"},
            "product": {"P-文案001": "提供表达练习方法", "P-文案002": "提供做题训练方法"},
            "cta": {"CTA-文案001": "现在领取表达资料", "CTA-文案002": "现在领取训练资料"},
        }
        k_to_p = []
        for hook_id, hook_text in source_texts["hook"].items():
            for product_id, product_text in source_texts["product"].items():
                k_to_p.append({
                    "hook_id": hook_id, "product_id": product_id, "score": 2,
                    "reason": "主题不共享，不能直接承接。", "associated": False,
                    "shared_dimensions": [], "hook_evidence": hook_text,
                    "product_evidence": product_text,
                    "non_association_reason": f"钩子围绕{hook_text}，产品只回答{product_text}，需求对象并非同一类。",
                })
        audit = {
            "hook_material_ids": list(source_texts["hook"]),
            "product_material_ids": list(source_texts["product"]),
            "cta_material_ids": list(source_texts["cta"]),
            "k_to_p": k_to_p,
            "p_to_cta": [
                {"product_id": product_id, "cta_id": cta_id, "score": 4, "reason": "行动引导与卖点连续。"}
                for product_id in source_texts["product"] for cta_id in source_texts["cta"]
            ],
            "bridge_reviews": [], "blocked_bridge_paths": [],
            "summary": {"k_to_p_pairs": 4, "p_to_cta_pairs": 4, "direct_paths": 0, "bridge_paths": 0, "blocked_bridge_paths": 0},
        }
        plan = apply_semantic_contract({"coverage_audit": audit, "candidates": [], **semantic_payload(source_texts)}, source_texts)
        for entry in plan["coverage_audit"]["k_to_p"]:
            entry["shared_dimensions"] = ["audience:audience-shared", "pain:pain-shared", "scene:scene-shared", "topic:topic-shared", "answer_type:answer_type-shared"]
        workflow.validate_candidate_coverage(plan, source_texts)

    def test_candidate_coverage_allows_repeated_truthful_non_association_reason(self):
        source_texts = {
            "hook": {"K-文案001": "表达卡顿", "K-文案002": "做题速度"},
            "product": {"P-文案001": "表达练习", "P-文案002": "做题训练"},
            "cta": {"CTA-文案001": "领取资料", "CTA-文案002": "领取训练"},
        }
        audit = {
            "hook_material_ids": list(source_texts["hook"]), "product_material_ids": list(source_texts["product"]), "cta_material_ids": list(source_texts["cta"]),
            "k_to_p": [
                {"hook_id": hook_id, "product_id": product_id, "score": 2, "reason": "不关联。", "associated": False, "shared_dimensions": [], "hook_evidence": hook_text, "product_evidence": product_text, "non_association_reason": "两段文案不属于相同主题。"}
                for hook_id, hook_text in source_texts["hook"].items() for product_id, product_text in source_texts["product"].items()
            ],
            "p_to_cta": [{"product_id": product_id, "cta_id": cta_id, "score": 4, "reason": "可引导。"} for product_id in source_texts["product"] for cta_id in source_texts["cta"]],
            "bridge_reviews": [], "blocked_bridge_paths": [],
            "summary": {"k_to_p_pairs": 4, "p_to_cta_pairs": 4, "direct_paths": 0, "bridge_paths": 0, "blocked_bridge_paths": 0},
        }
        plan = apply_semantic_contract({"coverage_audit": audit, "candidates": [], **disjoint_semantic_payload(source_texts)}, source_texts)
        workflow.validate_candidate_coverage(plan, source_texts)

    def test_final_manifest_requires_exact_unique_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge = root / "bridge"
            bridge.mkdir()
            (bridge / "B-1.mp4").touch()
            (bridge / "B-1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n桥接句\n", encoding="utf-8")
            material_index = {"materials": [
                {"material_id": "K-1", "role": "hook", "text": "钩子", "asset_base": "K-1", "video": "k.mp4", "srt": "k.srt", "pre_roll_asset_base": ""},
                {"material_id": "P-1", "role": "product", "text": "卖点", "asset_base": "P-1", "video": "p.mp4", "srt": "p.srt", "pre_roll_asset_base": ""},
                {"material_id": "CTA-1", "role": "cta", "text": "下单", "asset_base": "CTA-1", "video": "c.mp4", "srt": "c.srt", "pre_roll_asset_base": ""},
            ]}
            source_map = [{"copy_id": "文案 01", "segments": [
                {"role": "hook", "material_id": "K-1", "text": "钩子", "source_type": "source_exact"},
                {"role": "bridge", "bridge_id": "B-1", "text": "桥接句", "source_type": "ai_bridge"},
                {"role": "product", "material_id": "P-1", "text": "卖点", "source_type": "source_exact"},
                {"role": "cta", "material_id": "CTA-1", "text": "下单", "source_type": "source_exact"},
            ]}]
            word = root / "final.docx"
            document = docx.Document()
            document.add_paragraph("文案 01")
            document.add_paragraph("钩子")
            bridge_paragraph = document.add_paragraph()
            bridge_run = bridge_paragraph.add_run("桥接句")
            bridge_run.font.color.rgb = RGBColor(0x00, 0x70, 0xC0)
            document.add_paragraph("卖点")
            document.add_paragraph("下单")
            document.save(word)

            manifest = manifest_builder.build_manifest(manifest_builder.parse_word(word), source_map, material_index, bridge, root / "preroll")
            self.assertEqual(manifest["errors"], [])
            self.assertEqual([item["role"] for item in manifest["copies"][0]["segments"]], ["hook", "bridge", "product", "cta"])

            document.paragraphs[3].text = "不存在的卖点"
            document.save(word)
            invalid = manifest_builder.build_manifest(manifest_builder.parse_word(word), source_map, material_index, bridge, root / "preroll")
            self.assertTrue(invalid["errors"])

    def test_final_manifest_allows_one_unique_subtitle_typo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge = root / "bridge"
            bridge.mkdir()
            (bridge / "B-1.mp4").touch()
            (bridge / "B-1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n桥接句\n", encoding="utf-8")
            material_index = {"materials": [
                {"material_id": "K-1", "role": "hook", "text": "钩子", "asset_base": "K-1", "video": "k.mp4", "srt": "k.srt", "pre_roll_asset_base": ""},
                {"material_id": "P-1", "role": "product", "text": "卖点", "asset_base": "P-1", "video": "p.mp4", "srt": "p.srt", "pre_roll_asset_base": ""},
                {"material_id": "CTA-1", "role": "cta", "text": "下单", "asset_base": "CTA-1", "video": "c.mp4", "srt": "c.srt", "pre_roll_asset_base": ""},
            ]}
            source_map = [{"copy_id": "文案 01", "segments": [
                {"role": "hook", "material_id": "K-1", "text": "钩子", "source_type": "source_exact"},
                {"role": "bridge", "bridge_id": "B-1", "text": "桥接句子", "source_type": "ai_bridge"},
                {"role": "product", "material_id": "P-1", "text": "卖点", "source_type": "source_exact"},
                {"role": "cta", "material_id": "CTA-1", "text": "下单", "source_type": "source_exact"},
            ]}]
            word = root / "final.docx"
            document = docx.Document()
            document.add_paragraph("文案 01")
            document.add_paragraph("钩子")
            bridge_paragraph = document.add_paragraph()
            bridge_run = bridge_paragraph.add_run("桥接句子")
            bridge_run.font.color.rgb = RGBColor(0x00, 0x70, 0xC0)
            document.add_paragraph("卖点")
            document.add_paragraph("下单")
            document.save(word)

            manifest = manifest_builder.build_manifest(manifest_builder.parse_word(word), source_map, material_index, bridge, root / "preroll")
            self.assertEqual(manifest["errors"], [])
            self.assertTrue(manifest["copies"][0]["segments"][1]["match_mode"].startswith("fuzzy:"))

    def test_final_manifest_rejects_ambiguous_fuzzy_subtitle_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge = root / "bridge"
            bridge.mkdir()
            for name, text in (("B-1", "桥接句"), ("B-2", "桥接子")):
                (bridge / f"{name}.mp4").touch()
                (bridge / f"{name}.srt").write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n", encoding="utf-8")
            material_index = {"materials": [
                {"material_id": "K-1", "role": "hook", "text": "钩子", "asset_base": "K-1", "video": "k.mp4", "srt": "k.srt", "pre_roll_asset_base": ""},
                {"material_id": "P-1", "role": "product", "text": "卖点", "asset_base": "P-1", "video": "p.mp4", "srt": "p.srt", "pre_roll_asset_base": ""},
                {"material_id": "CTA-1", "role": "cta", "text": "下单", "asset_base": "CTA-1", "video": "c.mp4", "srt": "c.srt", "pre_roll_asset_base": ""},
            ]}
            source_map = [{"copy_id": "文案 01", "segments": [
                {"role": "hook", "material_id": "K-1", "text": "钩子", "source_type": "source_exact"},
                {"role": "bridge", "bridge_id": "B-1", "text": "桥接句子", "source_type": "ai_bridge"},
                {"role": "product", "material_id": "P-1", "text": "卖点", "source_type": "source_exact"},
                {"role": "cta", "material_id": "CTA-1", "text": "下单", "source_type": "source_exact"},
            ]}]
            word = root / "final.docx"
            document = docx.Document()
            document.add_paragraph("文案 01")
            document.add_paragraph("钩子")
            bridge_paragraph = document.add_paragraph()
            bridge_run = bridge_paragraph.add_run("桥接句子")
            bridge_run.font.color.rgb = RGBColor(0x00, 0x70, 0xC0)
            document.add_paragraph("卖点")
            document.add_paragraph("下单")
            document.save(word)

            manifest = manifest_builder.build_manifest(manifest_builder.parse_word(word), source_map, material_index, bridge, root / "preroll")
            self.assertTrue(manifest["errors"])
            self.assertIn("ambiguous fuzzy match", manifest["errors"][0])


if __name__ == "__main__":
    unittest.main()
