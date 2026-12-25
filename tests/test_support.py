import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from undobench.core import Store, ValidationError
from undobench.evidence import import_evidence
from undobench.reviews import review_evidence
from undobench.support import support_status

ROOT = Path(__file__).resolve().parents[1]


class SupportTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "state.sqlite3"
        self.store = Store(self.db)
        self.addCleanup(self.store.db.close)
        self.session = self.store.create_session()
        data = json.loads((ROOT / "data/fixtures/synthetic_manifest.json").read_text())
        self.source = self.root / data["sources"][0]["relative_path"]
        self.source.parent.mkdir()
        self.source.write_bytes(b"Synthetic bytes only. No real media or physical test.")
        data["sources"][0]["sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        data["evidence"].append({**data["evidence"][0], "id": "another-label"})
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps(data))
        self.bundle = import_evidence(self.store, self.session, manifest, self.root)["bundle_id"]

    def review(self, decision="accept_label", revision=0):
        review_evidence(self.store, self.session, self.bundle, evidence_id="synthetic-label",
                        decision=decision, actor="sample-reviewer", reason="Synthetic review only",
                        request_id=f"review-{revision}", expected_review_revision=revision, confirmed=True)

    def confirm(self, revision=0, review_revision=1):
        return self.store.confirm_reviewed(self.session, bundle_id=self.bundle,
            evidence_id="synthetic-label", expected_review_revision=review_revision,
            part_id="P01", tray_cell="A1", actor="sample-human", request_id=f"step-{revision}",
            expected_revision=revision, confirmed=True)

    def test_session_views_batch_evidence_lookups_without_crossing_sessions(self):
        self.review()
        linked = self.confirm()
        other = self.store.create_session()
        for session in (self.session, other):
            for n in range(1 if session == self.session else 0, 12):
                self.store.confirm(session, part_id="P02", tray_cell="B2", actor="sample",
                                   request_id=f"plain-{n}", expected_revision=n, confirmed=True)
        for session in (self.session, other):
            for view in ("history", "support"):
                with self.subTest(session=session, view=view):
                    queries = []
                    self.store.db.set_trace_callback(queries.append)
                    try:
                        if view == "history":
                            refs = [s.get("evidence_reference")
                                    for s in self.store.history(session)["steps"]]
                        else:
                            refs = [r["evidence_reference"]
                                    for r in support_status(self.store, session)["records"]]
                    finally:
                        self.store.db.set_trace_callback(None)
                    expected = [None] * 12
                    if session == self.session:
                        expected[0] = linked["evidence_reference"]
                    self.assertEqual(refs, expected)
                    reads = [q for q in queries if "step_evidence" in q.lower()]
                    self.assertLessEqual(len(reads), 2, "count schema + evidence reads per view")

    def test_empty_and_plain_manual_records_have_no_invented_support(self):
        self.assertEqual(support_status(self.store, self.session)["records"], [])
        self.store.confirm(self.session, part_id="P01", tray_cell="A1", actor="sample",
                           request_id="plain", expected_revision=0, confirmed=True)
        report = support_status(self.store, self.session)
        self.assertEqual(report["records"][0]["support_state"], "manual_only")
        self.assertIsNone(report["records"][0]["evidence_reference"])
        self.assertEqual(report["physical_verification"], "unknown")
        self.assertEqual(report["graph_dependency_invalidation"], "not_implemented")

    def test_correction_invalidates_original_without_inheriting_support(self):
        self.review()
        original = self.confirm()
        before = support_status(self.store, self.session)
        self.assertEqual(before["records"][0]["support_state"], "manual_review_link_current")
        self.store.correct(self.session, target=f"{self.session}/1", reason="Synthetic correction",
                           part_id="P02", tray_cell="B2", actor="sample", request_id="correction",
                           expected_revision=1, confirmed=True)
        after = support_status(self.store, self.session)
        self.assertEqual([r["support_state"] for r in after["records"]], ["needs_review", "manual_only"])
        self.assertIn("record_corrected", after["records"][0]["reasons"])
        self.assertEqual(after["records"][0]["evidence_reference"], original["evidence_reference"])
        self.assertEqual(self.store.history(self.session)["steps"][0], original)
        self.assertEqual(len(after["records"]), 2)

    def test_changed_review_invalidates_old_link_even_if_label_later_reaccepted(self):
        self.review()
        self.confirm()
        self.review("unclear", 1)
        self.assertEqual(support_status(self.store, self.session)["records"][0]["reasons"], ["review_changed"])
        self.review("accept_label", 2)
        self.assertEqual(support_status(self.store, self.session)["records"][0]["support_state"], "needs_review")
        self.confirm(revision=1, review_revision=3)
        self.assertEqual([r["support_state"] for r in support_status(self.store, self.session)["records"]],
                         ["needs_review", "manual_review_link_current"])

    def filtered_cli(self):
        result = subprocess.run([sys.executable, "-m", "undobench", "--db", str(self.db),
                                 "support-status", self.session, "--needs-review-only"],
                                cwd=ROOT, check=True, capture_output=True, text=True, timeout=15)
        return json.loads(result.stdout)

    def test_filtered_cli_keeps_full_counts_when_no_record_is_flagged(self):
        report = self.filtered_cli()
        self.assertEqual(report["records"], [])
        self.assertEqual(report["session_counts"], {
            "manual_only": 0, "manual_review_link_current": 0, "needs_review": 0})
        self.store.confirm(self.session, part_id="P01", tray_cell="A1", actor="sample",
                           request_id="manual", expected_revision=0, confirmed=True)
        report = self.filtered_cli()
        self.assertEqual(report["records"], [])
        self.assertEqual(report["session_counts"]["manual_only"], 1)
        self.assertEqual(report["physical_verification"], "unknown")

    def test_filtered_cli_shows_only_flagged_records_in_historical_order(self):
        self.review()
        self.confirm()
        self.confirm(revision=1)
        self.review("unclear", 1)
        self.review("accept_label", 2)
        self.confirm(revision=2, review_revision=3)
        before = self.db.read_bytes()
        report = self.filtered_cli()
        self.assertEqual(report["filter"], "needs_review")
        self.assertEqual(report["session_counts"], {
            "needs_review": 2, "manual_review_link_current": 1, "manual_only": 0})
        self.assertEqual([(r["step"]["sequence"], r["reasons"]) for r in report["records"]],
                         [(1, ["review_changed"]), (2, ["review_changed"])])
        self.assertEqual(self.db.read_bytes(), before)

    def test_missing_and_changed_sources_are_rechecked_without_erasing_records(self):
        self.review()
        self.confirm()
        self.source.write_bytes(b"Changed synthetic fixture")
        record = support_status(self.store, self.session)["records"][0]
        self.assertEqual(record["support_state"], "needs_review")
        self.assertIn("source_hash_mismatch", record["reasons"])
        self.source.unlink()
        self.assertIn("source_missing", support_status(self.store, self.session)["records"][0]["reasons"])
        self.assertEqual(self.store.history(self.session)["revision"], 1)

    def test_other_labels_in_same_bundle_do_not_invalidate_current_review(self):
        self.review()
        self.confirm()
        review_evidence(self.store, self.session, self.bundle, evidence_id="another-label",
                        decision="reject_label", actor="sample-reviewer", reason="Unrelated label",
                        request_id="other-review", expected_review_revision=1, confirmed=True)
        record = support_status(self.store, self.session)["records"][0]
        self.assertEqual(record["support_state"], "manual_review_link_current")
        self.assertEqual(record["reasons"], [])

    def test_source_resolution_problem_preserves_link_and_history(self):
        self.review()
        original = self.confirm()
        with patch("undobench.evidence.Path.resolve", side_effect=PermissionError):
            record = support_status(self.store, self.session)["records"][0]
        self.assertEqual(record["support_state"], "needs_review")
        self.assertEqual(record["reasons"], ["source_unreadable"])
        self.assertEqual(record["evidence_reference"], original["evidence_reference"])
        self.assertEqual(self.store.history(self.session)["steps"], [original])
        self.assertEqual(support_status(self.store, self.session)["records"][0]["support_state"],
                         "manual_review_link_current")

    def test_unavailable_bundle_does_not_erase_an_existing_review(self):
        self.review()
        self.confirm()
        snapshot = self.store.db.execute("SELECT manifest_json FROM evidence_imports").fetchone()[0]
        changed = json.loads(snapshot)
        changed["evidence"][0]["start_pts"] += 1
        for raw in ("not json", json.dumps(changed, sort_keys=True, separators=(",", ":"))):
            with self.subTest(snapshot=raw[:10]):
                self.store.db.execute("UPDATE evidence_imports SET manifest_json=?", (raw,))
                before = self.db.read_bytes()
                with patch("undobench.evidence.source_statuses") as scan:
                    record = support_status(self.store, self.session)["records"][0]
                scan.assert_not_called()
                self.assertEqual(record["support_state"], "needs_review")
                self.assertEqual(record["reasons"], ["bundle_unavailable"])
                self.assertEqual(self.db.read_bytes(), before)

    def test_review_reference_unavailable_is_not_current(self):
        self.review()
        self.confirm()
        with patch("undobench.support.rows", return_value=[]):
            record = support_status(self.store, self.session)["records"][0]
        self.assertEqual(record["support_state"], "needs_review")
        self.assertEqual(record["reasons"], ["accepted_review_reference_unavailable"])

    def test_session_isolation_and_unknown_session_do_not_mutate(self):
        self.review()
        self.confirm()
        other = self.store.create_session()
        self.assertEqual(support_status(self.store, other)["records"], [])
        before = self.db.read_bytes()
        with self.assertRaises(ValidationError):
            support_status(self.store, "unknown")
        self.assertEqual(support_status(self.store, self.session)["revision"], 1)
        self.assertEqual(self.db.read_bytes(), before)

    def test_read_only_old_schema_is_not_migrated(self):
        old = self.root / "legacy.sqlite3"
        with Store(old) as writer:
            session = writer.create_session()
            writer.confirm(session, part_id="P01", tray_cell="A1", actor="sample",
                           request_id="plain", expected_revision=0, confirmed=True)
            writer.db.execute("DROP TABLE corrections")  # Simulate a pre-correction database.
        before = old.read_bytes()
        with Store(old, read_only=True) as reader:
            self.assertEqual(support_status(reader, session)["records"][0]["support_state"], "manual_only")
        self.assertEqual(old.read_bytes(), before)

    def test_new_process_recovery_after_correction_matches_independent_expected_labels(self):
        self.review()
        self.confirm()
        self.store.correct(self.session, target=f"{self.session}/1", reason="Synthetic correction",
                           part_id="P01", tray_cell="B2", actor="sample", request_id="correction",
                           expected_revision=1, confirmed=True)
        before = self.db.read_bytes()
        result = subprocess.run([sys.executable, "-m", "undobench", "--db", str(self.db),
                                 "support-status", self.session], cwd=ROOT,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        expected = [(1, "needs_review", ["record_corrected"]), (2, "manual_only", ["no_review_link"])]
        actual = [(r["step"]["sequence"], r["support_state"], r["reasons"]) for r in report["records"]]
        self.assertEqual(actual, expected)
        self.assertEqual(report["revision"], 2)
        self.assertEqual(before, self.db.read_bytes())


if __name__ == "__main__":
    unittest.main()
