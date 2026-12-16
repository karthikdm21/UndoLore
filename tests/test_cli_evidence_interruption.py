"""Exercise the public CLI through a complete synthetic evidence interruption."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class EvidenceInterruptionCliTest(unittest.TestCase):
    def test_missing_source_preserves_history_without_confirming_new_report(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / "session.sqlite3"

            def cli(*args, code=0):
                result = subprocess.run(
                    [sys.executable, "-m", "undobench", "--db", str(db), *args],
                    cwd=ROOT, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, code, result.stderr)
                return result.stdout if code == 0 else result.stderr

            fixture = ROOT / "data" / "fixtures" / "synthetic_manifest.json"
            manifest = json.loads(fixture.read_text(encoding="utf-8"))
            source = root / manifest["sources"][0]["relative_path"]
            source.parent.mkdir()
            payload = b"Fake source for byte checks; not playable video."
            source.write_bytes(payload)
            manifest["sources"][0]["sha256"] = hashlib.sha256(payload).hexdigest()
            path = root / "synthetic-manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")

            session = cli("new").strip()
            bundle = json.loads(cli("import-evidence", session, str(path),
                                    "--media-root", str(root)))["bundle_id"]
            cli("review-evidence", session, bundle, "--evidence", "synthetic-label",
                "--decision", "accept_label", "--actor", "sample-reviewer",
                "--reason", "Synthetic test claim", "--request", "accept-1",
                "--review-revision", "0", "--confirm")
            linked = ("confirm-reviewed", session, bundle, "--evidence", "synthetic-label",
                      "--part", "P01", "--cell", "A1", "--actor", "sample-human",
                      "--review-revision", "1", "--confirm")
            cli(*linked, "--request", "linked-1", "--revision", "0")

            source.unlink()  # The next process has the saved record, but no source.
            self.assertIn("source bytes", cli(*linked, "--request", "linked-2",
                                             "--revision", "1", code=2))
            history = cli("history", session)
            self.assertIn("revision 1", history)
            self.assertIn("historical manual review", history)
            before = db.read_bytes()
            status = json.loads(cli("review-status", session, bundle))
            self.assertEqual(status["labels"][0]["label_state"], "needs_review")
            self.assertEqual(status["labels"][0]["source_status"], "missing")
            self.assertEqual(status["physical_verification"], "unknown")
            self.assertIn("current source support not assessed here", cli("resume", session))
            self.assertEqual(db.read_bytes(), before)

            cli("correct", session, "--target", f"{session}/1", "--part", "P01",
                "--cell", "B2", "--reason", "Synthetic transcription correction",
                "--actor", "sample-human", "--request", "correction-1",
                "--revision", "1", "--confirm")
            history = cli("history", session)
            steps = [line for line in history.splitlines() if "place_in_tray" in line]
            self.assertEqual(len(steps), 2)
            self.assertIn("P01 -> A1", steps[0])
            self.assertIn("historical manual review", steps[0])
            self.assertIn("P01 -> B2", steps[1])
            self.assertNotIn("historical manual review", steps[1])
            resumed = cli("resume", session)
            self.assertIn("P01: last reported tray B2", resumed)
            self.assertIn("current physical location UNKNOWN", resumed)
            self.assertIn("No next assembly action is established", resumed)
