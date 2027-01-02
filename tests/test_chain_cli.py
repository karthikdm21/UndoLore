from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory

from undobench.core import Store


ROOT = Path(__file__).resolve().parents[1]


class ChainCliTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite3"
        with Store(self.path) as store:
            self.session = store.create_session()
            self.other = store.create_session()

            def add(sid, revision, cell, target=None):
                args = dict(part_id="P01", tray_cell=cell, actor="fixture",
                            request_id=f"r{revision}", expected_revision=revision, confirmed=True)
                if target is None:
                    store.confirm(sid, **args)
                else:
                    store.correct(sid, target=f"{sid}/{target}", reason=f"Fix {revision}", **args)

            add(self.session, 0, "A1")
            add(self.session, 1, "D1")
            add(self.session, 2, "A2", 1)
            add(self.session, 3, "D2", 2)
            add(self.session, 4, "A3", 3)
            add(self.session, 5, "C3")
            add(self.other, 0, "B1")

    def chain(self, ref):
        return subprocess.run(
            [sys.executable, "-m", "undobench", "--db", str(self.path), "chain", ref],
            cwd=ROOT, capture_output=True, text=True, timeout=15)

    def test_any_member_shows_only_its_chain_in_order(self):
        before = self.path.read_bytes()
        for number in (1, 3, 5):
            with self.subTest(number=number):
                result = self.chain(f"{self.session}/{number}")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"Original: {self.session}/1", result.stdout)
                self.assertIn(f"Latest: {self.session}/5", result.stdout)
                lines = [line.split(". ", 1)[0] for line in result.stdout.splitlines()
                         if ". place_in_tray " in line]
                self.assertEqual(lines, ["1", "3", "5"])
                self.assertIn("reason=Fix 2", result.stdout)
                self.assertIn("reason=Fix 4", result.stdout)
                self.assertNotIn("reason=Fix 3", result.stdout)
                self.assertIn("no visual evidence or physical verification", result.stdout)
        self.assertEqual(self.path.read_bytes(), before)

    def test_single_report_and_overlapping_numbers_in_other_session(self):
        for sid, number, cell in ((self.session, 6, "C3"), (self.other, 1, "B1")):
            with self.subTest(sid=sid):
                ref = f"{sid}/{number}"
                result = self.chain(ref)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"Original: {ref}", result.stdout)
                self.assertIn(f"Latest: {ref}", result.stdout)
                self.assertEqual(result.stdout.count(". place_in_tray "), 1)
                self.assertIn(f"P01 -> {cell}", result.stdout)

    def test_invalid_unknown_and_missing_database_do_not_write(self):
        before = self.path.read_bytes()
        for ref in ("1", f"{self.session}/0", f"{self.session}/99", "not-present/1"):
            with self.subTest(ref=ref):
                result = self.chain(ref)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Error:", result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertEqual(self.path.read_bytes(), before)
        self.path = self.path.parent / "absent" / "missing.sqlite3"
        self.assertEqual(self.chain(f"{self.session}/1").returncode, 2)
        self.assertFalse(self.path.parent.exists())
