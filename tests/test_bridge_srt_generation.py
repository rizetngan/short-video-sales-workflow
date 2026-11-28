"""Tests for the bridge-video subtitle completion gate."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge_srts = load_module("ensure_bridge_srts", ROOT / "scripts" / "ensure_bridge_srts.py")


class BridgeSrtGenerationTests(unittest.TestCase):
    def write_source_map(self, root: Path, bridges: list[tuple[str, str]]) -> Path:
        source_map = root / "source-map.json"
        segments = [{"role": "bridge", "bridge_id": bridge_id, "text": text} for bridge_id, text in bridges]
        source_map.write_text(json.dumps([{"copy_id": "C-001", "segments": segments}], ensure_ascii=False), encoding="utf-8")
        return source_map

    def ensure(self, root: Path, bridge_dir: Path, source_map: Path, **kwargs):
        return bridge_srts.ensure(
            bridge_dir=bridge_dir, source_map=source_map, report=root / "report.json",
            staging_dir=root / "staging", cache_text_dir=root / "cache", api_url="http://127.0.0.1:7860",
            language="auto", retries=1, ffprobe="ffprobe", duration_reader=lambda _video, _ffprobe: 1500, **kwargs,
        )

    def test_generates_missing_srt_from_bridge_id(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"; bridge_dir.mkdir()
            (bridge_dir / "B-001.mp4").write_bytes(b"video")
            asr_text = root / "asr.txt"; asr_text.write_text("这是桥接文案", encoding="utf-8")
            asr_srt = root / "asr.srt"; asr_srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n这是桥接文案\n", encoding="utf-8")
            payload = self.ensure(
                root, bridge_dir, self.write_source_map(root, [("B-001", "这是桥接文案")]),
                asr_call=lambda *_args: (asr_text, asr_srt),
            )
            created = (bridge_dir / "B-001.srt").read_text(encoding="utf-8")
            self.assertIn("00:00:01,500", created)
            self.assertIn("这是桥接文案", created)
            self.assertEqual(payload["files"][0]["status"], "generated")

    def test_reuses_existing_valid_srt_without_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"; bridge_dir.mkdir()
            (bridge_dir / "B-001.mp4").write_bytes(b"video")
            srt = bridge_dir / "B-001.srt"
            original = "1\n00:00:00,000 --> 00:00:01,000\n人工修订字幕\n"
            srt.write_text(original, encoding="utf-8")
            payload = self.ensure(root, bridge_dir, self.write_source_map(root, [("B-001", "这是桥接文案")]))
            self.assertEqual(srt.read_text(encoding="utf-8"), original)
            self.assertEqual(payload["files"][0]["status"], "reused")
            self.assertEqual(payload["files"][0]["asset_class"], "historical_reuse")

    def test_mixes_historical_srt_reuse_with_new_asr_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"; bridge_dir.mkdir()
            (bridge_dir / "旧历史桥接.mp4").write_bytes(b"old-video")
            old_srt = bridge_dir / "旧历史桥接.srt"
            old_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n旧字幕\n", encoding="utf-8")
            (bridge_dir / "新增桥接.mp4").write_bytes(b"new-video")
            asr_text = root / "asr.txt"; asr_text.write_text("这是新增桥接文案", encoding="utf-8")
            asr_srt = root / "asr.srt"; asr_srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n这是新增桥接文案\n", encoding="utf-8")

            def asr_call(*_args):
                return asr_text, asr_srt

            payload = self.ensure(
                root, bridge_dir,
                self.write_source_map(root, [("B-NEW", "这是新增桥接文案")]),
                asr_call=asr_call,
            )
            records = {item["video"]: item for item in payload["files"]}
            self.assertEqual(records["旧历史桥接.mp4"]["asset_class"], "historical_reuse")
            self.assertEqual(records["新增桥接.mp4"]["asset_class"], "new_generated")
            self.assertEqual(old_srt.read_text(encoding="utf-8"), "1\n00:00:00,000 --> 00:00:01,000\n旧字幕\n")
            self.assertTrue((bridge_dir / "新增桥接.srt").exists())

    def test_unknown_filename_generates_without_bridge_id_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"; bridge_dir.mkdir()
            video = bridge_dir / "自制桥接.mp4"; video.write_bytes(b"video")
            asr_text = root / "asr.txt"; asr_text.write_text("这是桥接文案", encoding="utf-8")
            asr_srt = root / "asr.srt"; asr_srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n这是桥接文案\n", encoding="utf-8")
            def asr_call(*_args): return asr_text, asr_srt
            payload = self.ensure(root, bridge_dir, self.write_source_map(root, [("B-001", "这是桥接文案")]), asr_call=asr_call)
            self.assertIn("这是桥接文案", (bridge_dir / "自制桥接.srt").read_text(encoding="utf-8"))
            self.assertEqual(payload["files"][0]["status"], "generated")
            self.assertTrue((root / "cache" / "自制桥接.txt").exists())

    def test_duplicate_bridge_texts_do_not_block_new_srt_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"; bridge_dir.mkdir()
            (bridge_dir / "新增桥接.mp4").write_bytes(b"video")
            asr_text = root / "asr.txt"; asr_text.write_text("同一句桥接", encoding="utf-8")
            asr_srt = root / "asr.srt"; asr_srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n同一句桥接\n", encoding="utf-8")

            def asr_call(*_args): return asr_text, asr_srt

            payload = self.ensure(
                root, bridge_dir,
                self.write_source_map(root, [("B-001", "同一句桥接"), ("B-002", "同一句桥接")]),
                asr_call=asr_call,
            )
            self.assertEqual(payload["generated_count"], 1)
            self.assertEqual(payload["files"][0]["asset_class"], "new_generated")
            self.assertNotIn("bridge_id", payload["files"][0])
            self.assertTrue((bridge_dir / "新增桥接.srt").exists())

    def test_invalid_existing_srt_blocks_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"; bridge_dir.mkdir()
            (bridge_dir / "B-001.mp4").write_bytes(b"video")
            srt = bridge_dir / "B-001.srt"; srt.write_text("not an srt", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.ensure(root, bridge_dir, self.write_source_map(root, [("B-001", "这是桥接文案")]))
            self.assertEqual(srt.read_text(encoding="utf-8"), "not an srt")


if __name__ == "__main__":
    unittest.main()
