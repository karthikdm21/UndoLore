"""Read-only bundle review: link flags and unknowns follow declared graph edges."""

from .core import ValidationError
from .evidence import evidence_status
from .reviews import rows
from .support import records_in_snapshot


CURRENT = "reported_support_current"
REVIEW = "review_required"
UNKNOWN = "unknown"


def summarize_evidence(evidence, records):
    grouped = {ref["id"]: [] for ref in evidence["evidence"]}
    sources = {s["source_id"]: s["status"] for s in evidence["current_sources"]}
    for record in records:
        ref = record["evidence_reference"]
        if ref["evidence_id"] not in grouped:
            raise ValidationError("saved report link references unknown evidence in this bundle")
        step = record["step"]
        grouped[ref["evidence_id"]].append({
            "report": f"{step['session_id']}/{step['sequence']}",
            "review_sequence": ref["review_sequence"],
            "support_state": record["support_state"],
            "reasons": record["reasons"],
        })

    result = {}
    for ref in evidence["evidence"]:
        links = grouped[ref["id"]]
        if any(link["support_state"] == "needs_review" for link in links):
            state = REVIEW
        elif not links:
            state = UNKNOWN
        else:
            state = CURRENT
        result[ref["id"]] = {
            "evidence_id": ref["id"],
            "part_id": ref["part_id"],
            "source_status": sources[ref["source_id"]],
            "direct_state": state,
            "reports": links,
        }
    return result


def combined(states):
    if REVIEW in states:
        return REVIEW
    if UNKNOWN in states:
        return UNKNOWN
    return CURRENT


def trace_graph(graph, evidence):
    # The imported manifest is validated: each graph is an acyclic set of nodes.
    # Audit both directions independently, even if their node IDs are the same.
    nodes = {node["id"]: node for node in graph["nodes"]}
    direct = {}
    for key, node in nodes.items():
        labels = [evidence[ref] for ref in node["evidence_ids"]]
        covered_parts = {ref["part_id"] for ref in labels}
        missing_parts = [part for part in node["parts"] if part not in covered_parts]
        states = [ref["direct_state"] for ref in labels]
        if missing_parts:
            states.append(UNKNOWN)
        direct[key] = {
            "node_id": key,
            "evidence": labels,
            "prerequisites": node["prerequisites"],
            "parts_without_labels": missing_parts,
            "direct_state": combined(states),
        }

    ancestors = {}

    def upstream(key):
        if key not in ancestors:
            sources = set(nodes[key]["prerequisites"])
            for parent in nodes[key]["prerequisites"]:
                sources.update(upstream(parent))
            ancestors[key] = sources
        return ancestors[key]

    result = []
    for key, item in direct.items():
        dependencies = upstream(key)
        review = [parent for parent in nodes if parent in dependencies
                  and direct[parent]["direct_state"] == REVIEW]
        unknown = [parent for parent in nodes if parent in dependencies
                   and direct[parent]["direct_state"] == UNKNOWN]
        state = combined([item["direct_state"]] +
                         [direct[parent]["direct_state"] for parent in dependencies])
        result.append({
            **item, "review_prerequisites": review,
            "unknown_prerequisites": unknown, "dependency_state": state,
            "physical_verification": "unknown",
            "action_eligibility": "not_evaluated",
        })
    return {"version": graph["version"],
            "review_status": "human_review_declared_only", "nodes": result}


def graph_status(store, session_id, bundle_id):
    """Inspect current report support for exactly one immutable manifest snapshot."""
    store.db.execute("BEGIN")
    try:
        session = store._session(session_id)
        evidence = evidence_status(store, session_id, bundle_id)
        reviews = rows(store, session_id, bundle_id)
        records = records_in_snapshot(store, session_id, bundle_id=bundle_id,
                                      bundles={bundle_id: (evidence, reviews)})
        labels = summarize_evidence(evidence, records)
        graphs = {direction: trace_graph(graph, labels)
                  for direction, graph in evidence["manifest"]["graphs"].items()}
        result = {
            "session_id": session_id, "bundle_id": bundle_id,
            "revision": session["revision"], "review_revision": len(reviews),
            "synthetic": evidence["synthetic"], "graphs": graphs,
            "physical_verification": "unknown",
            "timebase_status": "declared_not_decoded",
            "action_eligibility": "not_evaluated",
            "graph_dependency_invalidation": "read_only_review_not_persisted",
            "semantics": "audit of declared evidence dependencies; not completion, "
                         "current physical state or permission for an action",
        }
        store.db.execute("COMMIT")
        return result
    except Exception:
        store.db.execute("ROLLBACK")
        raise
