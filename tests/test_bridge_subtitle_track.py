from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "video-recombiner" / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "mix_from_manifest", ROOT / "skills" / "video-recombiner" / "scripts" / "mix_from_manifest.py"
)
assert SPEC and SPEC.loader
mix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mix)


class BridgeSubtitleTrackTests(unittest.TestCase):
    def test_only_new_bridge_srt_is_shifted_to_final_timeline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_srt = root / "old.srt"
            old_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n旧字幕\n", encoding="utf-8")
            new_srt = root / "new.srt"
            new_srt.write_text("1\n00:00:00,200 --> 00:00:01,000\n新增字幕\n", encoding="utf-8")
            copy = {
                "copy_id": "文案 1",
                "segments": [
                    {"role": "hook", "video": str(root / "hook.mp4"), "asset_class": "", "srt": ""},
                    {"role": "bridge", "video": str(root / "old.mp4"), "srt": str(old_srt), "asset_class": "historical_reuse"},
                    {"role": "bridge", "video": str(root / "new.mp4"), "srt": str(new_srt), "asset_class": "new_generated"},
                ],
            }
            durations = {"hook.mp4": 2.0, "old.mp4": 3.0, "new.mp4": 1.0}
            original = mix.get_video_duration
            mix.get_video_duration = lambda path: durations[Path(path).name]
            try:
                blocks = mix.new_bridge_subtitle_blocks(copy, 1.0)
            finally:
                mix.get_video_duration = original
            self.assertEqual(blocks, [{"start": "00:00:06,200", "end": "00:00:07,000", "text": "新增字幕"}])


if __name__ == "__main__":
    unittest.main()
