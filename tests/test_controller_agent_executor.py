"""Focused contract tests for controller-owned Codex CLI semantic workers."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_workflow():
    spec = importlib.util.spec_from_file_location("workflow_agent_executor_test", ROOT / "scripts" / "run_workflow.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


workflow = load_workflow()


class ControllerAgentExecutorTests(unittest.TestCase):
    def write_state(self, project: Path, stage: str) -> None:
        logs = project / "日志"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "workflow_state.json").write_text(json.dumps({"current_stage": stage, "completed_stages": []}), encoding="utf-8")

    def test_worker_uses_cli_but_controller_owns_receipt(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory)
            self.write_state(project, "copy-decompose")
            with mock.patch.object(workflow.shutil, "which", return_value="codex"), \
                 mock.patch.object(workflow, "run_agent_worker") as run_command, \
                 mock.patch.object(workflow, "validate_and_advance_agent_stage") as record:
                workflow.execute_agent_stage(project, "copy-decompose")
            command = run_command.call_args.args[0]
            self.assertEqual(command[:2], ["codex", "exec"])
            self.assertIn("--sandbox", command)
            self.assertIn("workspace-write", command)
            self.assertEqual(command[command.index("-C") + 1], str(project))
            self.assertIn("--output-last-message", command)
            record.assert_called_once_with(project, "copy-decompose")
            task_files = list((project / "日志" / "agent_tasks").glob("copy-decompose-*.json"))
            self.assertEqual(len(task_files), 1)
            task = json.loads(task_files[0].read_text(encoding="utf-8"))
            self.assertEqual(task["controller_receipt_owner"], "controller")

    def test_candidate_worker_declares_semantic_graph_and_not_controller_plan(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory)
            self.write_state(project, "candidate-recompose")
            with mock.patch.object(workflow.shutil, "which", return_value="codex"), \
                 mock.patch.object(workflow, "run_agent_worker") as run_command, \
                 mock.patch.object(workflow, "validate_and_advance_agent_stage"):
                workflow.execute_agent_stage(project, "candidate-recompose")
            task_files = list((project / "日志" / "agent_tasks").glob("candidate-recompose-*.json"))
            task = json.loads(task_files[0].read_text(encoding="utf-8"))
            self.assertIn("semantic_graph", task["outputs"])
            self.assertNotIn("candidate_plan", task["outputs"])
            self.assertEqual(run_command.call_args.args[0][:2], ["codex", "exec"])

    def test_worker_state_write_is_fail_closed(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory)
            self.write_state(project, "candidate-recompose")

            def illegal_worker(*_args, **_kwargs):
                self.write_state(project, "candidate-finalize")

            with mock.patch.object(workflow.shutil, "which", return_value="codex"), \
                 mock.patch.object(workflow, "run_agent_worker", side_effect=illegal_worker), \
                 mock.patch.object(workflow, "validate_and_advance_agent_stage") as record:
                with self.assertRaisesRegex(RuntimeError, "违规改变了工作流状态"):
                    workflow.execute_agent_stage(project, "candidate-recompose")
            record.assert_not_called()

    def test_watchdog_restarts_once_after_idle_and_then_passes(self):
        class FakeProcess:
            next_pid = 1000

            def __init__(self):
                self.pid = FakeProcess.next_pid
                FakeProcess.next_pid += 1
                self.returncode = 0
                self.poll_calls = 0
                self.idle = self.pid == 1000

            def poll(self):
                self.poll_calls += 1
                return None if self.idle and self.poll_calls == 1 else self.returncode

            def wait(self, timeout=None):
                return self.returncode

        processes = []

        def fake_popen(*_args, **_kwargs):
            process = FakeProcess()
            processes.append(process)
            return process

        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory)
            with mock.patch.object(workflow.subprocess, "Popen", side_effect=fake_popen), \
                 mock.patch.object(workflow.subprocess, "run"), \
                 mock.patch.object(workflow.time, "sleep", return_value=None):
                workflow.run_agent_worker(
                    ["codex", "exec"], project_root=project, stage="candidate-recompose",
                    progress_paths=[], task_id="watchdog-test", idle_timeout_seconds=0, max_restarts=2,
                )
            self.assertEqual(len(processes), 2)
            self.assertTrue((project / "日志" / "agent_tasks" / "watchdog-test.watchdog-1.json").exists())

    def test_watchdog_blocks_after_restart_limit(self):
        class FakeProcess:
            pid = 2000
            returncode = 0

            def poll(self):
                return None

            def wait(self, timeout=None):
                return self.returncode

        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory)
            with mock.patch.object(workflow.subprocess, "Popen", return_value=FakeProcess()), \
                 mock.patch.object(workflow.subprocess, "run"), \
                 mock.patch.object(workflow.time, "sleep", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "长时间无进展"):
                    workflow.run_agent_worker(
                        ["codex", "exec"], project_root=project, stage="candidate-recompose",
                        progress_paths=[], task_id="watchdog-limit", idle_timeout_seconds=0, max_restarts=2,
                    )
            records = [json.loads(line) for line in (project / "日志" / "workflow_execution.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([record["result"] for record in records], ["started", "blocked", "started", "blocked", "started", "blocked"])


if __name__ == "__main__":
    unittest.main()
