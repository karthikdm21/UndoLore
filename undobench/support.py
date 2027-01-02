"""Current support for historical manual reports; no physical-state inference."""

from .core import ValidationError
from .evidence import evidence_status
from .linked import links_for_session
from .reviews import rows


def records_in_snapshot(store, session_id, *, bundle_id=None, bundles=None):
    """Read support inside the caller's transaction; reuse validated bundle checks."""
    if bundles is None:
        bundles = {}
    steps = [dict(r) for r in store.db.execute(
        "SELECT * FROM steps WHERE session_id=? ORDER BY sequence", (session_id,))]
    corrections = set()
    if store.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='corrections'"
    ).fetchone():
        corrections = {r[0] for r in store.db.execute(
            "SELECT target_sequence FROM corrections WHERE session_id=?", (session_id,))}
    links = links_for_session(store, session_id)
    records = []
    for step in steps:
        link = links.get(step["sequence"])
        if bundle_id is not None and (not link or link["bundle_id"] != bundle_id):
            continue
        reasons = []
        state = "manual_only"
        if link:
            bundle = link["bundle_id"]
            if bundle not in bundles:
                reviews = rows(store, session_id, bundle)
                try:
                    evidence = evidence_status(store, session_id, bundle)
                except ValidationError:
                    evidence = None
                bundles[bundle] = (evidence, reviews)
            evidence, reviews = bundles[bundle]
            if step["sequence"] in corrections:
                reasons.append("record_corrected")
            original = next((r for r in reviews if r["sequence"] == link["review_sequence"]
                             and r["evidence_id"] == link["evidence_id"]), None)
            latest = next((r for r in reversed(reviews) if r["evidence_id"] == link["evidence_id"]), None)
            if original is None or original["decision"] != "accept_label":
                reasons.append("accepted_review_reference_unavailable")
            if latest and latest["sequence"] != link["review_sequence"]:
                reasons.append("review_changed")
            if evidence is None:
                reasons.append("bundle_unavailable")
            else:
                ref = next((r for r in evidence["evidence"] if r["id"] == link["evidence_id"]), None)
                if ref is None or (ref["part_id"], ref["tray_cell"]) != (step["part_id"], step["tray_cell"]):
                    reasons.append("reference_label_mismatch")
                else:
                    source = next(s for s in evidence["current_sources"]
                                  if s["source_id"] == ref["source_id"])
                    if source["status"] != "bytes_match":
                        reasons.append("source_" + source["status"])
            state = "needs_review" if reasons else "manual_review_link_current"
        else:
            reasons.append("no_review_link")
            if step["sequence"] in corrections:
                reasons.append("record_corrected")
        records.append({"step": step, "evidence_reference": link,
                        "support_state": state, "reasons": reasons})
    return records


def support_status(store, session_id):
    """Recheck each linked report in one snapshot, hashing each bundle only once."""
    store.db.execute("BEGIN")
    try:
        session = store._session(session_id)
        records = records_in_snapshot(store, session_id)
        result = {"session_id": session_id, "revision": session["revision"], "records": records,
                  "physical_verification": "unknown", "timebase_status": "declared_not_decoded",
                  "graph_dependency_invalidation": "not_implemented",
                  "semantics": "check-time support for human reports; no physical or assembly eligibility claim"}
        store.db.execute("COMMIT")
        return result
    except Exception:
        store.db.execute("ROLLBACK")
        raise
