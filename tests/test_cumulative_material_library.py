from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


library = load_module("cumulative_material_library", ROOT / "scripts" / "cumulative_material_library.py")
capacity = load_module("cumulative_bridge_capacity", ROOT / "skills" / "copy-tag-recomposer" / "scripts" / "bridge_capacity.py")


class CumulativeMaterialLibraryTests(unittest.TestCase):
    def make_batch(self, root: Path) -> tuple[Path, dict]:
        materials = root / "素材"
        for folder in ("开头钩子", "产品信息", "下单引导", "桥接视频"):
            (materials / folder).mkdir(parents=True, exist_ok=True)
        entries = []
        for role, folder, text in (("hook", "开头钩子", "钩子"), ("product", "产品信息", "卖点"), ("cta", "下单引导", "行动")):
            video = materials / folder / f"原片_{role}.mp4"
            srt = materials / folder / f"原片_{role}.srt"
            txt = materials / folder / "文案001.txt"
            video.write_bytes((role + " video").encode())
            srt.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n", encoding="utf-8")
            txt.write_text(text, encoding="utf-8")
            entries.append({"role": role, "source_copy_id": "文案001", "video": str(video), "srt": str(srt), "asset_base": video.stem, "pre_roll_asset_base": ""})
        return materials, {"materials": entries}

    def test_deleted_mp4_leaves_auditable_but_inactive_material(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            materials, batch_index = self.make_batch(root)
            batch_id = library.begin_batch(root, {"sha256": "a" * 64, "videos": []})
            library.publish_batch_materials(root, batch_id, batch_index, materials, "single-product")
            active = library.active_index(root)
            self.assertEqual(len(active["materials"]), 3)
            Path(active["materials"][0]["video"]).unlink()
            active = library.active_index(root)
            self.assertEqual(len(active["materials"]), 2)
            registry = library.load_registry(root)
            self.assertEqual(len(registry["materials"]), 3)

    def test_history_blocks_core_overlap_at_sixty_percent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library.register_selection(root, [{"copy_id": "文案 01", "segments": [
                {"role": "hook", "material_id": "K-1"}, {"role": "product", "material_id": "P-1"}, {"role": "cta", "material_id": "CTA-1"},
            ]}], "SEL-1")
            plan = {"candidates": [{"candidate_id": "C-1", "status": "eligible", "segments": [
                {"role": "hook", "material_id": "K-1"}, {"role": "product", "material_id": "P-1"}, {"role": "cta", "material_id": "CTA-2"},
            ]}]}
            report = library.history_conflicts(root, plan)
            self.assertEqual(report["blocked"][0]["candidate_id"], "C-1")
            self.assertGreaterEqual(report["blocked"][0]["overlap"], 0.60)

    def test_capacity_excludes_historical_core_overlap_before_selection(self):
        candidate = {
            "candidate_id": "C-1", "status": "eligible",
            "semantic_check": {"kp_score": 4, "p_cta_score": 5},
            "segments": [
                {"role": "hook", "material_id": "K-1", "text": "钩子", "source_type": "source_exact"},
                {"role": "product", "material_id": "P-1", "text": "卖点", "source_type": "source_exact"},
                {"role": "cta", "material_id": "CTA-2", "text": "行动", "source_type": "source_exact"},
            ],
        }
        selected = capacity.select_candidates([candidate], set(), [{"history_id": "SEL-1", "core_material_ids": ["K-1", "P-1", "CTA-1"]}])
        self.assertEqual(selected, [])

    def test_complete_legacy_physical_assets_are_imported_idempotently(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            materials = root / "素材"
            for role, folder, text in (("hook", "开头钩子", "旧钩子"), ("product", "产品信息", "旧卖点"), ("cta", "下单引导", "旧行动")):
                target = materials / folder
                target.mkdir(parents=True, exist_ok=True)
                (target / f"旧素材_{role}.mp4").write_bytes((role + " legacy video").encode())
                (target / f"旧素材_{role}.srt").write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n", encoding="utf-8")
            first = library.reconcile_physical_materials(root)
            self.assertEqual(first["imported_count"], 3)
            self.assertEqual(len(library.active_index(root)["materials"]), 3)
            second = library.reconcile_physical_materials(root)
            self.assertEqual(second["imported_count"], 0)

    def test_missing_legacy_srt_is_reported_without_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "素材" / "开头钩子"
            target.mkdir(parents=True)
            (target / "不完整.mp4").write_bytes(b"video")
            report = library.reconcile_physical_materials(root)
            self.assertEqual(report["imported_count"], 0)
            self.assertEqual(report["issues"][0]["issue"], "missing_srt")

    def test_explicit_reuse_imports_six_asset_categories_and_history_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / "旧项目"
            current = root / "新项目"
            old_materials = old / "素材"
            entries = []
            for role, folder, text in (("hook", "开头钩子", "旧钩子"), ("product", "产品信息", "旧卖点"), ("cta", "下单引导", "旧行动")):
                target = old_materials / folder
                target.mkdir(parents=True, exist_ok=True)
                video = target / f"旧_{role}.mp4"
                srt = target / f"旧_{role}.srt"
                txt = target / f"旧_{role}.txt"
                video.write_bytes((role + " reuse video").encode())
                srt.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n", encoding="utf-8")
                txt.write_text(text, encoding="utf-8")
                entries.append({"role": role, "material_id": f"OLD-{role}", "video": str(video), "srt": str(srt), "text": text, "text_path": str(txt), "asset_base": video.stem, "pre_roll_asset_base": ""})
            (old_materials / "前贴").mkdir(parents=True, exist_ok=True)
            (old_materials / "桥接视频").mkdir(parents=True, exist_ok=True)
            (old_materials / "BGM").mkdir(parents=True, exist_ok=True)
            (old_materials / "前贴" / "old-preroll.mp4").write_bytes(b"preroll")
            (old_materials / "桥接视频" / "B-OLD.mp4").write_bytes(b"bridge")
            (old_materials / "桥接视频" / "B-OLD.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n过渡\n", encoding="utf-8")
            (old_materials / "BGM" / "old.mp3").write_bytes(b"bgm")
            (old / "工作区").mkdir(parents=True)
            (old / "工作区" / "素材索引.json").write_text(json.dumps({"materials": entries}, ensure_ascii=False), encoding="utf-8")
            (old / "工作区" / "重组文案来源映射.json").write_text(json.dumps([{"copy_id": "文案 01", "segments": [{"role": "hook", "material_id": "OLD-hook"}, {"role": "product", "material_id": "OLD-product"}, {"role": "cta", "material_id": "OLD-cta"}], "core_durations_ms": {"OLD-hook": 1000, "OLD-product": 1000, "OLD-cta": 1000}}], ensure_ascii=False), encoding="utf-8")
            manifest = library.reuse_manifest_path(current)
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps({"projects": [str(old)]}, ensure_ascii=False), encoding="utf-8")
            result = library.import_reuse_projects(current)
            self.assertEqual(len(result["history"]), 1)
            self.assertEqual(len(result["imported_material_ids"]), 3)
            self.assertTrue(list((current / "素材" / "桥接视频").glob("*.mp4")))
            self.assertTrue((current / "素材" / "前贴" / "复用_旧项目__old-preroll.mp4").is_file())
            self.assertTrue((current / "素材" / "BGM" / "复用_旧项目__old.mp3").is_file())
            self.assertEqual(len(library.active_index(current)["materials"]), 3)

    def test_explicit_reuse_rejects_partial_history_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / "旧项目"
            current = root / "新项目"
            old_materials = old / "素材"
            entries = []
            for role, folder, text in (("hook", "开头钩子", "旧钩子"), ("product", "产品信息", "旧卖点"), ("cta", "下单引导", "旧行动")):
                target = old_materials / folder
                target.mkdir(parents=True, exist_ok=True)
                video = target / f"旧_{role}.mp4"
                srt = target / f"旧_{role}.srt"
                video.write_bytes((role + " reuse video").encode())
                srt.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n", encoding="utf-8")
                entries.append({"role": role, "material_id": f"OLD-{role}", "video": str(video), "srt": str(srt), "text": text})
            (old / "工作区").mkdir(parents=True)
            (old / "工作区" / "素材索引.json").write_text(json.dumps({"materials": entries}, ensure_ascii=False), encoding="utf-8")
            (old / "工作区" / "重组文案来源映射.json").write_text(json.dumps([{
                "copy_id": "文案 01",
                "segments": [
                    {"role": "hook", "material_id": "OLD-hook"},
                    {"role": "product", "material_id": "OLD-missing"},
                    {"role": "cta", "material_id": "OLD-cta"},
                ],
            }], ensure_ascii=False), encoding="utf-8")
            manifest = library.reuse_manifest_path(current)
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps({"projects": [str(old)]}, ensure_ascii=False), encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "无法完整映射"):
                library.import_reuse_projects(current)
            saved = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(saved["history"], [])
            self.assertEqual(saved["unresolved_records"][0]["copy_id"], "文案 01")


if __name__ == "__main__":
    unittest.main()
