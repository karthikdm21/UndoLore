"""Reading session history through the public CLI must not initialize storage."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from undobench.core import Store


ROOT = Path(__file__).resolve().parents[1]


def read_history(path, session):
    return subprocess.run(
        [sys.executable, "-m", "undobench", "--db", str(path), "history", session],
        cwd=ROOT, capture_output=True, text=True, timeout=15,
    )


class HistoryCliTests(unittest.TestCase):
    def test_missing_database_is_not_created(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "missing" / "session.sqlite3"
            result = read_history(path, "sample-session")
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn("Error:", result.stderr)
            self.assertFalse(path.parent.exists())

    def test_legacy_history_is_printed_without_migrating_database(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "legacy.sqlite3"
            with Store(path) as store:
                session = store.create_session()
                store.confirm(session, part_id="P01", tray_cell="A1", actor="sample",
                              request_id="sample-report", expected_revision=0, confirmed=True)
                # Before corrections were introduced, only sessions and steps existed.
                store.db.execute("DROP TABLE corrections")
            before = path.read_bytes()
            result = read_history(path, session)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("1. place_in_tray P01 -> A1", result.stdout)
            self.assertIn("revision 1", result.stdout)
            self.assertTrue(path.read_bytes() == before, "viewing history changed the database")
