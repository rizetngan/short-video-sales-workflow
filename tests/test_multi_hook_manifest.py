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


class MultiHookManifestTests(unittest.TestCase):
    def test_preserves_multiple_hooks_and_uses_first_hook_preroll_only_when_matched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"
            bridge_dir.mkdir()
            (bridge_dir / "桥接A.mp4").write_bytes(b"video")
            (bridge_dir / "桥接A.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n桥接A\n", encoding="utf-8"
            )
            preroll_dir = root / "前贴"
            preroll_dir.mkdir()
            (preroll_dir / "H1.mp4").write_bytes(b"video")
            material_index = {
                "materials": [
                    {"material_id": "K-1", "role": "hook", "text": "钩子一", "asset_base": "H1", "video": str(root / "hook1.mp4"), "srt": str(root / "hook1.srt"), "pre_roll_asset_base": "H1"},
                    {"material_id": "K-2", "role": "hook", "text": "钩子二", "asset_base": "H2", "video": str(root / "hook2.mp4"), "srt": str(root / "hook2.srt"), "pre_roll_asset_base": "H2"},
                    {"material_id": "K-3", "role": "hook", "text": "钩子三", "asset_base": "H3", "video": str(root / "hook3.mp4"), "srt": str(root / "hook3.srt"), "pre_roll_asset_base": "H3"},
                    {"material_id": "P-1", "role": "product", "text": "产品段", "asset_base": "P1", "video": str(root / "product.mp4"), "srt": str(root / "product.srt"), "pre_roll_asset_base": ""},
                    {"material_id": "CTA-1", "role": "cta", "text": "行动段", "asset_base": "C1", "video": str(root / "cta.mp4"), "srt": str(root / "cta.srt"), "pre_roll_asset_base": ""},
                ]
            }
            source_payload = [{
                "copy_id": "文案 1",
                "pre_roll_mode": "matched",
                "segments": [
                    {"role": "hook", "material_id": "K-1", "source_type": "source_exact", "text": "钩子一"},
                    {"role": "hook", "material_id": "K-2", "source_type": "source_exact", "text": "钩子二"},
                    {"role": "hook", "material_id": "K-3", "source_type": "source_exact", "text": "钩子三"},
                    {"role": "bridge", "bridge_id": "", "source_type": "ai_bridge", "text": "桥接A"},
                    {"role": "product", "material_id": "P-1", "source_type": "source_exact", "text": "产品段"},
                    {"role": "cta", "material_id": "CTA-1", "source_type": "source_exact", "text": "行动段"},
                ],
            }]
            word_copies = [{
                "copy_id": "文案 1",
                "segments": [
                    {"text": "钩子一", "is_blue": False},
                    {"text": "钩子二", "is_blue": False},
                    {"text": "钩子三", "is_blue": False},
                    {"text": "桥接A", "is_blue": True},
                    {"text": "产品段", "is_blue": False},
                    {"text": "行动段", "is_blue": False},
                ],
            }]
            bridge_report = root / "bridge_report.json"
            bridge_report.write_text(json.dumps({"files": [{"srt": "桥接A.srt", "bridge_id": "B1", "asset_class": "new_generated"}]}), encoding="utf-8")
            (root / "hook1.mp4").write_bytes(b"video")
            (root / "hook2.mp4").write_bytes(b"video")
            (root / "hook3.mp4").write_bytes(b"video")
            (root / "product.mp4").write_bytes(b"video")
            (root / "cta.mp4").write_bytes(b"video")
            (root / "hook1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n钩子一\n", encoding="utf-8")
            (root / "hook2.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n钩子二\n", encoding="utf-8")
            (root / "hook3.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n钩子三\n", encoding="utf-8")
            (root / "product.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n产品段\n", encoding="utf-8")
            (root / "cta.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n行动段\n", encoding="utf-8")

            built = manifest.build_manifest(word_copies, source_payload, material_index, bridge_dir, preroll_dir, bridge_report)

            self.assertEqual(built["errors"], [])
            copy = built["copies"][0]
            self.assertEqual([segment["role"] for segment in copy["segments"]], ["hook", "hook", "hook", "bridge", "product", "cta"])
            self.assertEqual(copy["pre_roll_mode"], "matched")
            self.assertTrue(copy["pre_roll_video"].endswith("H1.mp4"))
            hook_ids = [segment["material_id"] for segment in copy["segments"] if segment["role"] == "hook"]
            self.assertEqual(len(hook_ids), len(set(hook_ids)))

            none_payload = [dict(source_payload[0], pre_roll_mode="none")]
            none_built = manifest.build_manifest(word_copies, none_payload, material_index, bridge_dir, preroll_dir, bridge_report)
            self.assertEqual(none_built["errors"], [])
            self.assertEqual(none_built["copies"][0]["pre_roll_video"], "")

    def test_bridge_after_product_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bridge_dir = root / "桥接视频"
            bridge_dir.mkdir()
            (bridge_dir / "桥接A.mp4").write_bytes(b"video")
            (bridge_dir / "桥接A.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n桥接A\n", encoding="utf-8"
            )
            preroll_dir = root / "前贴"
            preroll_dir.mkdir()
            material_index = {
                "materials": [
                    {"material_id": "K-1", "role": "hook", "text": "钩子一", "asset_base": "H1", "video": str(root / "hook1.mp4"), "srt": str(root / "hook1.srt"), "pre_roll_asset_base": "H1"},
                    {"material_id": "P-1", "role": "product", "text": "产品段", "asset_base": "P1", "video": str(root / "product.mp4"), "srt": str(root / "product.srt"), "pre_roll_asset_base": ""},
                    {"material_id": "CTA-1", "role": "cta", "text": "行动段", "asset_base": "C1", "video": str(root / "cta.mp4"), "srt": str(root / "cta.srt"), "pre_roll_asset_base": ""},
                ]
            }
            source_payload = [{
                "copy_id": "文案 1",
                "segments": [
                    {"role": "hook", "material_id": "K-1", "source_type": "source_exact", "text": "钩子一"},
                    {"role": "product", "material_id": "P-1", "source_type": "source_exact", "text": "产品段"},
                    {"role": "bridge", "bridge_id": "", "source_type": "ai_bridge", "text": "桥接A"},
                    {"role": "cta", "material_id": "CTA-1", "source_type": "source_exact", "text": "行动段"},
                ],
            }]
            word_copies = [{
                "copy_id": "文案 1",
                "segments": [
                    {"text": "钩子一", "is_blue": False},
                    {"text": "产品段", "is_blue": False},
                    {"text": "桥接A", "is_blue": True},
                    {"text": "行动段", "is_blue": False},
                ],
            }]
            bridge_report = root / "bridge_report.json"
            bridge_report.write_text(json.dumps({"files": [{"srt": "桥接A.srt", "bridge_id": "B1", "asset_class": "new_generated"}]}), encoding="utf-8")
            (root / "hook1.mp4").write_bytes(b"video")
            (root / "hook1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n钩子一\n", encoding="utf-8")
            (root / "product.mp4").write_bytes(b"video")
            (root / "product.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n产品段\n", encoding="utf-8")
            (root / "cta.mp4").write_bytes(b"video")
            (root / "cta.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n行动段\n", encoding="utf-8")

            built = manifest.build_manifest(word_copies, source_payload, material_index, bridge_dir, preroll_dir, bridge_report)

            self.assertTrue(built["errors"])
            self.assertIn("invalid final role order", built["errors"][0])


if __name__ == "__main__":
    unittest.main()
