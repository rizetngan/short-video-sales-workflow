from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from docx import Document


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sync_bridge_text", ROOT / "scripts" / "sync_bridge_text.py")
assert SPEC and SPEC.loader
sync_bridge_text = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync_bridge_text)


class BridgeTextSyncTests(unittest.TestCase):
    def test_only_bridge_text_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_map = root / "来源映射.json"
            payload = [{
                "copy_id": "文案 01",
                "segments": [
                    {"role": "hook", "material_id": "K-1", "text": "原钩子"},
                    {"role": "bridge", "bridge_id": "B-1", "text": "旧桥接"},
                    {"role": "product", "material_id": "P-1", "text": "原卖点"},
                    {"role": "cta", "material_id": "CTA-1", "text": "原行动"},
                ],
            }]
            source_map.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            word = root / "重组文案成品.docx"
            document = Document()
            for text in ("文案 01", "原钩子", "新桥接", "原卖点", "原行动"):
                document.add_paragraph(text)
            document.save(word)

            report = sync_bridge_text.sync(word, source_map, root / "同步报告.json")
            updated = json.loads(source_map.read_text(encoding="utf-8"))
            segments = updated[0]["segments"]
            self.assertEqual(report["changed_bridges"], ["文案 01:2"])
            self.assertEqual(segments[0]["text"], "原钩子")
            self.assertEqual(segments[1]["text"], "新桥接")
            self.assertEqual(segments[2]["text"], "原卖点")
            self.assertEqual(segments[3]["text"], "原行动")
            self.assertEqual([item.get("material_id") for item in segments if item["role"] != "bridge"], ["K-1", "P-1", "CTA-1"])


if __name__ == "__main__":
    unittest.main()
