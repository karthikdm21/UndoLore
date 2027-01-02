from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DemoTests(unittest.TestCase):
    def test_demo_runs_from_repo_without_touching_the_default_database(self):
        db = ROOT / "data/private/sessions.sqlite3"
        def default_db_state():
            if not db.exists():
                return None
            info = db.stat()
            return info.st_size, info.st_mtime_ns

        before = default_db_state()
        result = subprocess.run([sys.executable, "examples/graph_review_demo.py"], cwd=ROOT,
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        pre, post = result.stdout.split("After correction:")
        self.assertIn("root: reported_support_current", pre)
        self.assertIn("dependent: reported_support_current", pre)
        self.assertIn("root: review_required", post)
        self.assertIn("dependent: review_required | flagged or unknown ancestors: root", post)
        self.assertIn("independent: reported_support_current", post)
        self.assertIn("Physical verification: unknown; action eligibility: not_evaluated", pre)
        self.assertIn("Physical verification: unknown; action eligibility: not_evaluated", post)
        self.assertEqual(default_db_state(), before)
