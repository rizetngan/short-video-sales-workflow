from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "build_final_manifest", ROOT / "skills" / "video-recombiner" / "scripts" / "build_final_manifest.py"
)
assert SPEC and SPEC.loader
manifest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(manifest)


class BridgeManifestReuseTests(unittest.TestCase):
    def test_bridge_library_preserves_generated_asset_class_from_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"
            bridge_dir.mkdir()
            (bridge_dir / "新增.mp4").write_bytes(b"video")
            (bridge_dir / "新增.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n新增桥接\n", encoding="utf-8"
            )
            report = root / "report.json"
            report.write_text(json.dumps({"files": [{
                "video": "新增.mp4", "srt": "新增.srt", "asset_class": "new_generated"
            }]}), encoding="utf-8")
            entries = manifest.bridge_library(bridge_dir, report)
            self.assertEqual(entries[0]["asset_class"], "new_generated")

    def test_same_subtitle_from_historical_and_new_assets_is_reusable(self):
        entries = [
            {"asset_base": "历史桥接", "video": "历史桥接.mp4", "text": "同一句桥接", "role": "bridge"},
            {"asset_base": "新增桥接", "video": "新增桥接.mp4", "text": "同一句桥接", "role": "bridge"},
        ]
        selected, mode, error = manifest.resolve_text("同一句桥接", entries, "bridge")
        self.assertEqual(error, "")
        self.assertEqual(mode, "exact-shared")
        self.assertEqual(selected["asset_base"], "历史桥接")


if __name__ == "__main__":
    unittest.main()
