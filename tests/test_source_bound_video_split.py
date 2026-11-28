from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


decomposer = load_module(
    "source_bound_decomposer",
    ROOT / "skills" / "copy-tag-decomposer" / "scripts" / "write_decomposition.py",
)
splitter = load_module(
    "source_bound_splitter",
    ROOT / "skills" / "video-splitter" / "scripts" / "split_video.py",
)
index_builder = load_module(
    "partial_material_index",
    ROOT / "skills" / "video-recombiner" / "scripts" / "build_material_index.py",
)
workflow = load_module("source_bound_workflow", ROOT / "scripts" / "run_workflow.py")


def srt_text(lines: list[str]) -> str:
    rows = []
    for index, line in enumerate(lines, 1):
        rows.extend([
            str(index),
            f"00:00:0{index - 1},000 --> 00:00:0{index},000",
            line,
            "",
        ])
    return "\n".join(rows)


class SourceBoundVideoSplitTests(unittest.TestCase):
    def test_decomposition_omits_missing_role_and_writes_exact_source_map(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirs = {key: root / folder for key, folder in decomposer.CATEGORIES.items()}
            for path in dirs.values():
                path.mkdir(parents=True)
            stale = dirs["product_info"] / "文案001.txt"
            stale.write_text("旧占位", encoding="utf-8")
            report = root / "文案拆解报告.md"
            source_map = root / "文案拆解来源映射.json"

            decomposer.write_outputs(
                [{"copy_id": "文案001", "source_id": "原视频一", "hook": "真实钩子", "product_info": "", "cta": "真实引导", "notes": ""}],
                dirs,
                report,
                source_map,
            )

            self.assertFalse(stale.exists())
            payload = json.loads(source_map.read_text(encoding="utf-8"))
            self.assertEqual(payload["copies"][0]["source_id"], "原视频一")
            self.assertEqual(payload["copies"][0]["roles"], ["hook", "cta"])
            self.assertEqual(payload["copies"][0]["missing_roles"], ["product"])

    def test_controller_accepts_role_sets_declared_by_source_map(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirs = {key: root / folder for key, folder in decomposer.CATEGORIES.items()}
            report = root / "文案拆解报告.md"
            source_map = root / "文案拆解来源映射.json"
            decomposer.write_outputs(
                [
                    {"copy_id": "文案001", "source_id": "原视频一", "hook": "钩子一", "product_info": "", "cta": "引导一", "notes": ""},
                    {"copy_id": "文案002", "source_id": "原视频二", "hook": "钩子二", "product_info": "产品二", "cta": "引导二", "notes": ""},
                ],
                dirs,
                report,
                source_map,
            )
            workflow.validate_decompose({
                "hook": dirs["hook"],
                "product": dirs["product_info"],
                "cta": dirs["cta"],
                "decompose_report": report,
                "decompose_source_map": source_map,
            })

    def test_role_matching_combines_consecutive_blocks_and_preserves_order(self):
        blocks = [
            {"start": "00:00:00,000", "end": "00:00:01,000", "text": "开头问题"},
            {"start": "00:00:01,000", "end": "00:00:02,000", "text": "产品解决"},
            {"start": "00:00:02,000", "end": "00:00:03,000", "text": "具体方法"},
            {"start": "00:00:03,000", "end": "00:00:04,000", "text": "现在领取"},
        ]
        matches = splitter.resolve_role_windows(
            {"hook": "开头问题", "product": "产品解决具体方法", "cta": "现在领取"},
            blocks,
        )
        self.assertEqual((matches["product"]["start_idx"], matches["product"]["end_idx"]), (1, 3))
        self.assertEqual(matches["product"]["mode"], "exact")
        self.assertLessEqual(matches["hook"]["end_idx"], matches["product"]["start_idx"])
        self.assertLessEqual(matches["product"]["end_idx"], matches["cta"]["start_idx"])

    def test_unique_same_source_asr_typo_can_match_fuzzily(self):
        blocks = [{"start": "00:00:00,000", "end": "00:00:01,000", "text": "现在领区资料"}]
        match = splitter.resolve_text_window("现在领取资料", blocks, label="cta")
        self.assertEqual(match["mode"], "fuzzy")
        self.assertGreaterEqual(match["score"], splitter.fuzzy_threshold("现在领取资料"))

    def test_distant_near_tied_subtitle_candidates_block(self):
        blocks = [
            {"start": "00:00:00,000", "end": "00:00:01,000", "text": "重复钩子"},
            {"start": "00:00:01,000", "end": "00:00:02,000", "text": "中间内容"},
            {"start": "00:00:02,000", "end": "00:00:03,000", "text": "重复钩子"},
        ]
        with self.assertRaisesRegex(RuntimeError, "ambiguous subtitle evidence"):
            splitter.resolve_text_window("重复钩子", blocks, label="hook")

    def test_unmatched_text_blocks_instead_of_time_ratio_fallback(self):
        blocks = [{"start": "00:00:00,000", "end": "00:00:01,000", "text": "完全不同"}]
        with self.assertRaisesRegex(RuntimeError, "no high-confidence subtitle evidence"):
            splitter.resolve_text_window("目标文案", blocks, label="hook")

    def test_source_map_must_exactly_match_srt_basenames(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = {name: root / name for name in ("srt", "video", "hook", "product", "cta", "output")}
            for path in paths.values():
                path.mkdir()
            (paths["hook"] / "文案001.txt").write_text("钩子", encoding="utf-8")
            (paths["srt"] / "另一个来源.srt").write_text(srt_text(["钩子"]), encoding="utf-8")
            source_map = root / "source-map.json"
            source_map.write_text(json.dumps({"schema_version": "1.0", "copies": [{"copy_id": "文案001", "source_id": "指定来源", "roles": ["hook"]}]}, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(splitter.shutil, "which", return_value="ffmpeg"):
                with self.assertRaisesRegex(RuntimeError, "Source-map and SRT basenames do not match"):
                    splitter.process_splitting(*(str(paths[name]) for name in ("srt", "video", "hook", "product", "cta", "output")), str(source_map), True)

    def test_ffmpeg_failure_is_written_as_failed_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = {name: root / name for name in ("srt", "video", "hook", "product", "cta", "output")}
            for path in paths.values():
                path.mkdir()
            (paths["hook"] / "文案001.txt").write_text("钩子", encoding="utf-8")
            (paths["srt"] / "指定来源.srt").write_text(srt_text(["钩子"]), encoding="utf-8")
            (paths["video"] / "指定来源.mp4").write_bytes(b"video")
            source_map = root / "source-map.json"
            source_map.write_text(json.dumps({"schema_version": "1.0", "copies": [{"copy_id": "文案001", "source_id": "指定来源", "roles": ["hook"]}]}, ensure_ascii=False), encoding="utf-8")
            manifest = root / "manifest.json"
            with mock.patch.object(splitter.shutil, "which", return_value="ffmpeg"), mock.patch.object(splitter, "cut_video_segment", return_value=(False, "codec error")):
                with self.assertRaisesRegex(RuntimeError, "Video splitting blocked"):
                    splitter.process_splitting(*(str(paths[name]) for name in ("srt", "video", "hook", "product", "cta", "output")), str(source_map), True, str(manifest))
            records = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(records[0]["status"], "failed")
            self.assertIn("FFmpeg failed", records[0]["reason"])

    def test_material_index_accepts_only_roles_that_really_exist(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            material_root = root / "素材"
            hook_dir = material_root / "开头钩子"
            hook_dir.mkdir(parents=True)
            (hook_dir / "文案001.txt").write_text("真实钩子", encoding="utf-8")
            video = hook_dir / "clip.mp4"
            subtitle = hook_dir / "clip.srt"
            video.write_bytes(b"video")
            subtitle.write_text(srt_text(["真实钩子"]), encoding="utf-8")
            result = index_builder.build_index(
                [{"copy_id": "文案001", "status": "success", "assets": {"hook": {"asset_base": "clip", "video": str(video), "srt": str(subtitle)}}}],
                material_root,
                "product",
            )
            self.assertEqual(result["errors"], [])
            self.assertEqual([item["role"] for item in result["materials"]], ["hook"])

    def test_malformed_bridge_selection_json_is_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            final_word = root / "final.docx"
            final_word.write_bytes(b"word")
            bgm = root / "BGM"
            bgm.mkdir()
            (bgm / "music.mp3").write_bytes(b"audio")
            bridge = root / "bridge"
            bridge.mkdir()
            selection = root / "selection.json"
            selection.write_text("{not-json", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "桥接选择文件不是合法 JSON"):
                workflow.check_manual_assets_for_continue(root, {
                    "recompose_docx": final_word,
                    "bgm": bgm,
                    "bridge": bridge,
                    "bridge_selection": selection,
                })


if __name__ == "__main__":
    unittest.main()
