"""Audit a synthetic graph before and after a manual report correction."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def main():
    with TemporaryDirectory(prefix="undolore-graph-") as directory:
        root = Path(directory)
        db = root / "graph.sqlite3"

        def cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "undobench", "--db", str(db), *args],
                cwd=ROOT, check=True, capture_output=True, text=True, timeout=15,
            ).stdout

        fixture = ROOT / "data/fixtures/synthetic_manifest.json"
        manifest = json.loads(fixture.read_text(encoding="utf-8"))
        source = manifest["sources"][0]
        path = root / source["relative_path"]
        path.parent.mkdir(parents=True)
        payload = b"Demo source bytes only; no video."
        path.write_bytes(payload)
        source["sha256"] = hashlib.sha256(payload).hexdigest()
        ref = manifest["evidence"][0]
        names = ("root", "dependent", "independent")
        manifest["evidence"] = [
            {**ref, "id": name + "-label", "part_id": f"P{n:02}"}
            for n, name in enumerate(names, 1)
        ]
        nodes = []
        for label, name in zip(manifest["evidence"], names):
            nodes.append({
                "id": name, "action": "Synthetic label only",
                "parts": [label["part_id"]],
                "prerequisites": ["root"] if name == "dependent" else [],
                "evidence_ids": [label["id"]],
            })
        manifest["graphs"]["disassembly"]["nodes"] = nodes
        manifest["graphs"]["reassembly"]["nodes"] = [
            {**node, "prerequisites": []} for node in nodes
        ]
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        session = cli("new").strip()
        bundle = json.loads(cli("import-evidence", session, str(manifest_path),
                                "--media-root", str(root)))["bundle_id"]

        def show(label):
            report = json.loads(cli("graph-status", session, bundle))
            print(label)
            for graph in report["graphs"].values():
                assert graph["review_status"] == "human_review_declared_only"
            for direction, graph in report["graphs"].items():
                print(direction + ":")
                for node in graph["nodes"]:
                    upstream = node["review_prerequisites"] + node["unknown_prerequisites"]
                    detail = " | flagged or unknown ancestors: " + ", ".join(upstream) if upstream else ""
                    print(f"  {node['node_id']}: {node['dependency_state']}{detail}")
            print(f"Physical verification: {report['physical_verification']}; "
                  f"action eligibility: {report['action_eligibility']}")

        for n, label in enumerate(manifest["evidence"]):
            evidence = ("--evidence", label["id"])
            cli("review-evidence", session, bundle, *evidence, "--decision", "accept_label",
                "--actor", "fixture-reviewer", "--reason", "Accepted synthetic label",
                "--request", f"review-{n}", "--review-revision", str(n), "--confirm")
            cli("confirm-reviewed", session, bundle, *evidence, "--review-revision", str(n + 1),
                "--part", label["part_id"], "--cell", label["tray_cell"],
                "--actor", "fixture-human", "--request", f"report-{n}",
                "--revision", str(n), "--confirm")

        print("Synthetic graph audit (temporary database, fake source bytes, no video).")
        show("Before correction:")
        cli("correct", session, "--target", f"{session}/1", "--part", "P01", "--cell", "B2",
            "--reason", "Synthetic tray label correction", "--actor", "fixture-human",
            "--request", "correction", "--revision", "3", "--confirm")
        show("After correction:")
        print("History is preserved; a correction is not proof of a physical change.")


if __name__ == "__main__":
    main()
