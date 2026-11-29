"""Offline release-updater contract tests (temporary Git repositories only)."""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("release_update",ROOT/"scripts/release_update.py")
updater=importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)

def git(root,*args):
    p=subprocess.run(["git","-C",str(root),*args],capture_output=True,text=True,check=True)
    return p.stdout.strip()

class ReleaseUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base=Path(self.tmp.name)
        self.upstream=base/"upstream"
        self.upstream.mkdir()
        git(self.upstream,"init","-q")
        git(self.upstream,"config","user.email","test@example.invalid")
        git(self.upstream,"config","user.name","Update Contract Test")
        (self.upstream/"README.md").write_text("old\n")
        (self.upstream/".gitignore").write_text("local.md\n")
        git(self.upstream,"add",".")
        git(self.upstream,"commit","-qm","initial")
        self.checkout=base/"checkout"
        subprocess.run(["git","clone","-q",str(self.upstream),str(self.checkout)],check=True)
        self.tag="v99.0.0"

    def publish(self,path):
        file=self.upstream/path
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text("new\n")
        git(self.upstream,"add","-f",path)
        git(self.upstream,"commit","-qm","release")
        git(self.upstream,"tag",self.tag)

    def update(self):
        with patch.object(updater,"ROOT",self.checkout),patch.object(updater,"REMOTE",str(self.upstream)),patch.object(updater,"release",return_value=self.tag):
            return updater.apply(self.tag)

    def test_fast_forward_preserves_local_data(self):
        self.publish("README.md")
        (self.checkout/"local.md").write_text("private")
        self.assertEqual(self.update()["status"],"updated")
        self.assertEqual((self.checkout/"local.md").read_text(),"private")
        self.assertEqual((self.checkout/"README.md").read_text(),"new\n")

    def test_dirty_tracked_file_blocks(self):
        self.publish("README.md")
        (self.checkout/"README.md").write_text("custom")
        with self.assertRaisesRegex(RuntimeError,"local modifications"):
            self.update()
        self.assertEqual((self.checkout/"README.md").read_text(),"custom")

    def test_protected_path_blocks(self):
        self.publish("projects/private.md")
        with self.assertRaisesRegex(RuntimeError,"protected"):
            self.update()
        self.assertFalse((self.checkout/"projects/private.md").exists())

    def test_version_order(self):
        self.assertGreater(updater.version("v10.0.0"),updater.version("9.10.0"))
        self.assertIsNone(updater.version("v1.2.3-preview"))

if __name__=="__main__":
    unittest.main()
