"""Run the support-status walkthrough against a disposable synthetic session."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def main():
    with TemporaryDirectory(prefix="undolore-support-") as directory:
        root = Path(directory)
        db = root / "demo.sqlite3"

        def cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "undobench", "--db", str(db), *args],
                cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True, timeout=15,
            ).stdout

        def show_status(label):
            report = json.loads(cli("support-status", session))
            print(label)
            for record in report["records"]:
                step = record["step"]
                reasons = ", ".join(record["reasons"]) or "no flags"
                print(
                    f'  Report {step["sequence"]}: {step["part_id"]} -> {step["tray_cell"]}'
                    f' | {record["support_state"]} ({reasons})'
                )
            print(f'  Physical verification: {report["physical_verification"]}')

        fixture = ROOT / "data" / "fixtures" / "synthetic_manifest.json"
        manifest = json.loads(fixture.read_text(encoding="utf-8"))
        source_metadata = manifest["sources"][0]
        source = root / source_metadata["relative_path"]
        source.parent.mkdir(parents=True)
        payload = b"Synthetic source bytes for a review-link demo, not a video."
        source.write_bytes(payload)
        source_metadata["sha256"] = hashlib.sha256(payload).hexdigest()
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        session = cli("new").strip()
        bundle = json.loads(cli(
            "import-evidence", session, str(manifest_path), "--media-root", str(root),
        ))["bundle_id"]
        evidence = ("--evidence", "synthetic-label")
        cli("review-evidence", session, bundle, *evidence, "--decision", "accept_label",
            "--actor", "sample-reviewer", "--reason", "Accepted synthetic label",
            "--request", "review-1", "--review-revision", "0", "--confirm")
        cli("confirm-reviewed", session, bundle, *evidence, "--review-revision", "1",
            "--part", "P01", "--cell", "A1", "--actor", "sample-human",
            "--request", "report-1", "--revision", "0", "--confirm")
        show_status("Before the correction:")

        cli("correct", session, "--target", f"{session}/1", "--part", "P01", "--cell", "B2",
            "--reason", "Synthetic tray label transcribed incorrectly", "--actor", "sample-human",
            "--request", "correction-1", "--revision", "1", "--confirm")
        show_status("After the correction (same source bytes):")


if __name__ == "__main__":
    main()
