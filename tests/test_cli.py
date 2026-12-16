import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "inspect_vfx.py"
PRESENT = "1" * 32
MISSING = "2" * 32


class InspectorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.assets = self.root / "Assets"
        self.assets.mkdir()
        self.put("t.png", "synthetic placeholder")
        self.put("t.png.meta", f"guid: {PRESENT}\n")

    def put(self, name, content):
        (self.assets / name).write_text(content, encoding="utf-8")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), str(self.root), *args],
                              capture_output=True, text=True, check=False)

    def asset(self, file_id, guid):
        self.put("a.vfx", f"%YAML 1.1\n  ref: {{fileID: {file_id}, guid: {guid}, type: 3}}\n")

    def test_resolve(self):
        self.asset(2800000, PRESENT)
        result = self.run_cli("--strict")
        self.assertEqual(result.returncode, 0)
        row, = json.loads(result.stdout)["references"]
        self.assertEqual((row["state"], row["file_id"], row["targets"]),
                         ("resolved", "2800000", ["Assets/t.png"]))

    def test_missing(self):
        self.asset(10, MISSING)
        result = self.run_cli("--strict")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["references"][0]["state"], "unresolved")
        self.assertEqual(self.run_cli().returncode, 0)

    def test_duplicate(self):
        self.put("u.png", "synthetic")
        self.put("u.png.meta", f"guid: {PRESENT}\n")
        self.asset(10, PRESENT)
        result = self.run_cli("--strict")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["references"][0]["state"], "ambiguous")

    def test_none(self):
        self.asset(0, "0" * 32)
        result = self.run_cli("--strict")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["references"][0]["state"], "none")

    def test_unreadable_format_warning(self):
        (self.assets / "binary.vfx").write_bytes(b"\0\0")
        result = self.run_cli("--strict")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(json.loads(result.stdout)["warnings"]), 1)

    def test_does_not_follow_link(self):
        target = self.root / "outside.vfx"
        target.write_text(f"%YAML 1.1\nref: {{fileID: 1, guid: {MISSING}}}")
        try:
            (self.assets / "link.vfx").symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assertEqual(json.loads(self.run_cli().stdout)["references"], [])

    def test_stable_and_read_only(self):
        self.asset(10, PRESENT)
        def snapshot():
            return {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        before = snapshot()
        self.assertEqual(self.run_cli().stdout, self.run_cli().stdout)
        self.assertEqual(before, snapshot())
