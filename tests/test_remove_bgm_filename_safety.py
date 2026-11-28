import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "remove_bgm.py"
SPEC = importlib.util.spec_from_file_location("remove_bgm", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class RemoveBgmFilenameSafetyTests(unittest.TestCase):
    def test_long_name_gets_deterministic_short_work_stem(self):
        with tempfile.TemporaryDirectory() as directory:
            work_dir = Path(directory) / "工作区" / ".cache" / "bgm-work"
            video = Path(directory) / ("非常长的素材名称_" + "x" * 220 + ".mp4")
            first = MODULE.choose_work_stem(video, work_dir, "model_bs_roformer_ep_317_sdr_12.9755.ckpt")
            second = MODULE.choose_work_stem(video, work_dir, "model_bs_roformer_ep_317_sdr_12.9755.ckpt")

        self.assertTrue(first[1])
        self.assertEqual(first, second)
        self.assertLessEqual(
            len(str(work_dir / first[0] / "stems" / f"{first[0]}_(Vocals)_model_bs_roformer_ep_317_sdr_12.wav")),
            MODULE.WINDOWS_SAFE_PATH_LIMIT,
        )

    def test_normal_name_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "普通素材.mp4"
            stem, shortened = MODULE.choose_work_stem(video, Path(directory) / "work", "model.ckpt")
        self.assertEqual(stem, "普通素材")
        self.assertFalse(shortened)


if __name__ == "__main__":
    unittest.main()
