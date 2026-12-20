"""Check the documented, executable walkthrough through the public CLI."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SupportStatusDemoTest(unittest.TestCase):
    def test_disposable_example_shows_both_reports_and_no_physical_claim(self):
        # Launch outside the repo to check that the script resolves its own fixture.
        with TemporaryDirectory() as cwd:
            result = subprocess.run(
                [sys.executable, str(ROOT / "examples" / "support_status_demo.py")],
                cwd=cwd, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "Before the correction:",
            "  Report 1: P01 -> A1 | manual_review_link_current (no flags)",
            "  Physical verification: unknown",
            "After the correction (same source bytes):",
            "  Report 1: P01 -> A1 | needs_review (record_corrected)",
            "  Report 2: P01 -> B2 | manual_only (no_review_link)",
            "  Physical verification: unknown",
        ])
