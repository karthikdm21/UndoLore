"""Find a previous synthetic session without reading or changing its reports."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from undobench.core import Store


ROOT = Path(__file__).resolve().parents[1]


def cli(path, *args):
    return subprocess.run(
        [sys.executable, "-m", "undobench", "--db", str(path), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=15,
    )


class SessionDiscoveryTests(unittest.TestCase):
    def test_recovers_ids_in_creation_order_and_can_resume_selected_session(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.sqlite3"
            with Store(path) as store:
                old, new, tied = (store.create_session() for _ in range(3))
                earlier = "2026-01-01T00:00:00+00:00"
                later = "2026-01-02T00:00:00+00:00"
                store.db.executemany("UPDATE sessions SET created_at=? WHERE id=?",
                                     [(earlier, old), (later, new), (later, tied)])
                store.confirm(old, part_id="P01", tray_cell="B2", actor="fixture-actor",
                              request_id="fixture-step", expected_revision=0, confirmed=True)
                # An old database must remain usable without a schema migration.
                store.db.execute("DROP TABLE corrections")
            before = path.read_bytes()
            result = cli(path, "sessions")
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = json.loads(result.stdout)["sessions"]
            self.assertEqual(rows, [
                *[{"id": i, "created_at": later, "revision": 0} for i in sorted((new, tied))],
                {"id": old, "created_at": earlier, "revision": 1},
            ])
            resume = cli(path, "resume", rows[-1]["id"])
            self.assertEqual(resume.returncode, 0, resume.stderr)
            self.assertIn("P01: last reported tray B2", resume.stdout)
            self.assertIn("current physical location UNKNOWN", resume.stdout)
            self.assertEqual(path.read_bytes(), before)

    def test_empty_existing_database_has_no_invented_sessions(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.sqlite3"
            with Store(path):
                pass
            before = path.read_bytes()
            result = cli(path, "sessions")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {"sessions": []})
            self.assertEqual(path.read_bytes(), before)

    def test_missing_database_is_an_error_not_an_empty_session_list(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "absent" / "synthetic.sqlite3"
            result = cli(path, "sessions")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("Error:", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertFalse(path.parent.exists())
