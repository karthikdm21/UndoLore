"""Use public graph-status CLI with a persisted synthetic manifest and report history."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from undobench.core import Store
from undobench.evidence import import_evidence
from undobench.graph import graph_status
from undobench.reviews import review_evidence


ROOT = Path(__file__).resolve().parents[1]


class GraphStatusTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "fixture.sqlite3"
        self.store = Store(self.db)
        self.addCleanup(self.store.db.close)
        self.session = self.store.create_session()
        data = json.loads((ROOT / "data/fixtures/synthetic_manifest.json").read_text())
        source = data["sources"][0]
        self.source = self.root / source["relative_path"]
        self.source.parent.mkdir()
        payload = b"Synthetic graph review bytes, not video."
        self.source.write_bytes(payload)
        source["sha256"] = hashlib.sha256(payload).hexdigest()
        ref = data["evidence"][0]
        data["evidence"] = [{**ref, "id": "label-" + name, "part_id": f"P{index:02}"}
                            for index, name in enumerate(("A", "B", "C", "D", "E"), 1)]

        def node(key, parents):
            ref = next(ref for ref in data["evidence"] if ref["id"] == "label-" + key)
            return {"id": key, "action": "Synthetic node only", "parts": [ref["part_id"]],
                    "prerequisites": parents, "evidence_ids": [ref["id"]]}

        # Shuffled declaration order, diamond dependency and independent D.
        data["graphs"]["disassembly"]["nodes"] = [
            node("C", ["B", "E"]), node("D", []), node("E", ["A"]),
            node("A", []), node("B", ["A"]),
        ]
        # Same IDs, different edges; changes must never cross graph directions.
        data["graphs"]["reassembly"]["nodes"] = [
            node("A", ["B"]), node("B", []), node("C", ["D"]),
            node("D", []), node("E", []),
        ]
        self.data = data
        self.bundle = self.import_bundle(self.session, data)
        self.session_revision = 0
        self.review_revision = 0

    def import_bundle(self, session, data):
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        return import_evidence(self.store, session, manifest, self.root)["bundle_id"]

    def cli(self, *args, ok=True):
        run = subprocess.run([sys.executable, "-m", "undobench", "--db", str(self.db), *args],
                             cwd=ROOT, capture_output=True, text=True, timeout=15)
        if ok:
            self.assertEqual(run.returncode, 0, run.stderr)
        return run

    def report(self, *, bundle=None, session=None):
        before = self.db.read_bytes()
        run = self.cli("graph-status", session or self.session, bundle or self.bundle)
        result = json.loads(run.stdout)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(result["physical_verification"], "unknown")
        self.assertEqual(result["action_eligibility"], "not_evaluated")
        for graph in result["graphs"].values():
            for node in graph["nodes"]:
                self.assertEqual(node["physical_verification"], "unknown")
                self.assertEqual(node["action_eligibility"], "not_evaluated")
        return {direction: {n["node_id"]: n for n in graph["nodes"]}
                for direction, graph in result["graphs"].items()}

    def review(self, label, decision="accept_label"):
        review_evidence(self.store, self.session, self.bundle, evidence_id="label-" + label,
                        decision=decision, actor="fixture", reason="Synthetic label only",
                        request_id=f"review-{self.review_revision}",
                        expected_review_revision=self.review_revision, confirmed=True)
        self.review_revision += 1

    def confirm(self, label):
        ref = next(ref for ref in self.data["evidence"] if ref["id"] == "label-" + label)
        self.store.confirm_reviewed(self.session, bundle_id=self.bundle,
            evidence_id=ref["id"], expected_review_revision=self.review_revision,
            part_id=ref["part_id"], tray_cell=ref["tray_cell"], actor="fixture",
            request_id=f"step-{self.session_revision}", expected_revision=self.session_revision,
            confirmed=True)
        self.session_revision += 1

    def cover_all(self):
        for name in "ABCDE":
            self.review(name)
            self.confirm(name)

    def test_correction_propagates_to_transitive_dependents_but_not_unrelated_nodes(self):
        self.cover_all()
        before = self.report()
        self.assertTrue(all(node["dependency_state"] == "reported_support_current"
                            for graph in before.values() for node in graph.values()))
        self.cli("correct", self.session, "--target", f"{self.session}/1",
                 "--part", "P01", "--cell", "B2", "--actor", "fixture",
                 "--reason", "Synthetic correction", "--request", "fix", "--revision", "5", "--confirm")
        after = self.report()
        d = after["disassembly"]
        self.assertEqual(d["A"]["direct_state"], "review_required")
        self.assertEqual(d["A"]["evidence"][0]["reports"][0]["reasons"], ["record_corrected"])
        for name in "BCE":
            self.assertEqual(d[name]["direct_state"], "reported_support_current")
            self.assertEqual(d[name]["dependency_state"], "review_required")
            self.assertEqual(d[name]["review_prerequisites"], ["A"])
        self.assertEqual(d["D"]["dependency_state"], "reported_support_current")
        r = after["reassembly"]
        self.assertEqual(r["A"]["dependency_state"], "review_required")
        for name in "BCDE":
            self.assertEqual(r[name]["dependency_state"], "reported_support_current")
        self.assertEqual(self.store.history(self.session)["revision"], 6)
        self.assertEqual(len(self.store.history(self.session)["steps"]), 6)

    def test_unlinked_manual_reports_and_reviews_do_not_fill_missing_prerequisites(self):
        self.review("A")  # Accepted label alone has no report link.
        self.store.confirm(self.session, part_id="P01", tray_cell="A1",
                           actor="fixture", request_id="plain", expected_revision=0, confirmed=True)
        self.session_revision = 1
        self.review("B")
        self.confirm("B")
        d = self.report()["disassembly"]
        self.assertEqual(d["A"]["direct_state"], "unknown")
        self.assertEqual(d["A"]["evidence"][0]["reports"], [])
        self.assertEqual(d["B"]["direct_state"], "reported_support_current")
        self.assertEqual(d["B"]["dependency_state"], "unknown")
        self.assertEqual(d["B"]["unknown_prerequisites"], ["A"])
        self.assertEqual(d["C"]["dependency_state"], "unknown")
        self.assertEqual(set(d["C"]["unknown_prerequisites"]), {"A", "E"})

    def test_nodes_with_unlabeled_parts_stay_unknown(self):
        self.data["graphs"]["disassembly"]["nodes"][3]["parts"].append("P10")
        self.bundle = self.import_bundle(self.session, self.data)
        self.cover_all()
        d = self.report()["disassembly"]
        self.assertEqual(d["A"]["parts_without_labels"], ["P10"])
        self.assertEqual(d["A"]["direct_state"], "unknown")
        self.assertEqual(d["C"]["dependency_state"], "unknown")

    def test_reaccepted_label_does_not_hide_a_flagged_historical_report(self):
        self.cover_all()
        self.review("A", "unclear")
        self.review("A")
        self.confirm("A")
        a = self.report()["disassembly"]["A"]
        self.assertEqual(a["direct_state"], "review_required")
        labels = a["evidence"][0]["reports"]
        self.assertEqual([r["support_state"] for r in labels],
                         ["needs_review", "manual_review_link_current"])
        self.assertEqual(labels[0]["reasons"], ["review_changed"])
        self.source.write_bytes(b"Changed synthetic bytes")
        d = self.report()["disassembly"]
        self.assertEqual(d["D"]["direct_state"], "review_required")
        self.assertIn("source_hash_mismatch", d["D"]["evidence"][0]["reports"][0]["reasons"])

    def test_same_label_ids_in_another_bundle_or_session_do_not_lend_support(self):
        self.cover_all()
        self.data["graphs"]["disassembly"]["version"] = "alternate"
        other_bundle = self.import_bundle(self.session, self.data)
        other_session = self.store.create_session()
        same_bundle_other_session = self.import_bundle(other_session, self.data)
        for bundle, session in ((other_bundle, self.session), (same_bundle_other_session, other_session)):
            report = self.report(bundle=bundle, session=session)
            self.assertEqual(report["disassembly"]["A"]["direct_state"], "unknown")
        before = self.db.read_bytes()
        result = self.cli("graph-status", other_session, self.bundle, ok=False)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.db.read_bytes(), before)

    def test_one_source_scan_only_even_for_multiple_links_and_both_graphs(self):
        self.cover_all()
        selected = self.bundle
        self.data["graphs"]["disassembly"]["version"] = "alternate"
        self.bundle = self.import_bundle(self.session, self.data)
        self.review_revision = 0
        self.review("A")
        self.confirm("A")
        # An unrelated, linked bundle must not trigger another media-root scan.
        from undobench.evidence import source_statuses
        with patch("undobench.evidence.source_statuses", wraps=source_statuses) as scan:
            with Store(self.db, read_only=True) as store:
                graph_status(store, self.session, selected)
            self.assertEqual(scan.call_count, 1)
            self.assertEqual(scan.call_args.args[0]["graphs"]["disassembly"]["version"],
                             "synthetic-v1")

    def test_corrupt_bundle_gives_error_without_scanning_sources_or_writing(self):
        self.cover_all()
        self.store.db.execute("UPDATE evidence_imports SET manifest_json='{}'")
        before = self.db.read_bytes()
        result = self.cli("graph-status", self.session, self.bundle, ok=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("saved manifest does not match the bundle ID", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.db.read_bytes(), before)

    def test_missing_database_is_not_created(self):
        self.db = self.root / "absent" / "state.sqlite3"
        run = self.cli("graph-status", self.session, self.bundle, ok=False)
        self.assertEqual(run.returncode, 2)
        self.assertFalse(self.db.parent.exists())
