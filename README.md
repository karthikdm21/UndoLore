# UndoLore

UndoBench is the local project and Python package behind this repository.

A local Python/SQLite experiment for recording a person's part-and-tray reports and reviewing them after an interruption. All records are manually confirmed assertions. They do not establish visual or physical correctness.

The current fixture is one synthetic ten-block kit (`P01`-`P10`) with tray cells `A1`-`D4`. No real kit or media is included.

## Implemented

- Separate persistent sessions with numbered reports and validated inputs.
- Explicit confirmation, revision checks and idempotent request retries.
- Read-only resume summaries with report references and unknown physical locations.
- Appended corrections with original-record links, actor, reason and timestamp; earlier reports stay intact.
- [Evidence metadata, source-byte checks and manual label reviews](docs/evidence_contract.md).
- Read-only checks of the evidence supporting each recorded report.
- Bundle-level dependency audit of flagged or missing report links in both declared graphs.

## Run

Use Python 3.10+ from the repository root. Only the standard library is needed; there are no packages to install or API keys to configure.

```powershell
python -m undobench demo
```

Type `yes` to record the synthetic example. Other input records nothing. This demo uses a temporary database that is removed on normal exit, ignoring `--db`. An abnormal termination may leave temporary files.

A persistent session and one correction, in Windows PowerShell:

```powershell
python -m undobench inventory
$session = python -m undobench new
python -m undobench confirm $session --part P01 --cell A1 --actor sample-human --request step-1 --revision 0 --confirm
python -m undobench correct $session --target "$session/1" --part P02 --cell B2 --reason "Synthetic label transcribed incorrectly" --actor sample-reviewer --request correction-1 --revision 1 --confirm
python -m undobench history $session
python -m undobench resume $session
python -m undobench support-status $session
```

Lost the session ID after closing your shell? Run `python -m undobench sessions` with the same database. The JSON list shows each session's ID, UTC creation time and revision, newest created first (ties are sorted by ID). Copy an ID into `python -m undobench resume SESSION`. The list does not include actors, report details or media paths. An existing empty database returns `{"sessions": []}`; a missing database returns an error rather than creating one.

`--confirm` is a deliberate assertion, not authentication. Use synthetic actor labels and reasons. IDs accept 1-64 ASCII letters, digits, underscores or hyphens; parts and cells must match the inventory. Errors return a nonzero exit code without appending a report.

## Corrections and uncertainty

Each correction requires a full same-session `session-id/step-number` target, a changed part or cell, explicit confirmation and a nonblank reason of at most 300 characters without control characters. Use the current revision displayed by history. To amend a correction, target that correction's step; previously corrected targets cannot be branched. If you select an older step in the chain, the error identifies its latest correction as a full `session-id/step-number` reference. The rejected command does not write a report. To inspect only that report's correction history, copy any reference in the chain into the read-only command:

```powershell
python -m undobench chain "$session/1"
```

It prints the original and latest references and their intervening reports, oldest first, including the recorded reasons. An uncorrected report appears once. Other reports are excluded, even when they refer to the same part. Use the same `--db` as before. This filters recorded history; it does not establish where the part is now.

An identical request ID and input replay the stored result, even after later reports. Different input or command type using the same request ID is rejected. Invalid targets, cross-session targets and stale revisions cannot append records.

Resume cites the latest confirmed event and latest effective report per part. Corrections amend a report at its original historical position: correcting an older report does not override a later placement report. Replacing a mistaken part ID removes that assertion from the effective summary unless another report supports it. History retains the full correction chain and reasons.

Reported cells are historical assertions. Unreported parts and **all current physical locations remain UNKNOWN**. The program does not infer tray occupancy, detect movement, verify physical reconciliation or recommend assembly actions.

## Check evidence after an interruption

Run `python -m undobench support-status SESSION` to recheck the whole session without changing it. The JSON lists each historical report and its reasons:

- `manual_only`: no review link. A correction never inherits evidence from the original.
- `manual_review_link_current`: the exact accepted review is still the latest for that label, the label matches the report, the source bytes match, and the report was not corrected.
- `needs_review`: a linked report was corrected, the review changed, or its evidence cannot be confirmed. Reaccepting the label later does not rebind the old report.

For a long session, run `python -m undobench support-status SESSION --needs-review-only`. It returns only flagged linked reports, still in their original order and with their reasons. The `session_counts` field counts **all** reports by support state before filtering. An empty list means no linked reports were flagged, not that every report has evidence or any part was physically verified. Omit the flag for the unchanged full report.

The check uses one database snapshot. Files can change afterward. A matching digest checks the saved manifest or source bytes, not the truth of the label or the state of a physical object.

Try the full before-and-after walkthrough without creating a session in your usual database:

```powershell
python examples/support_status_demo.py
```

The script runs the public CLI with its own temporary database and fake source bytes (not a video). It records `P01 -> A1` with an accepted review, then appends a correction to `B2`. The original stays in history but shows `needs_review` with `record_corrected`. The replacement shows `manual_only` because it did not inherit the old review. Physical verification stays `unknown` throughout.

## Check dependent evidence after a correction

For an imported evidence bundle, run:

```powershell
python -m undobench graph-status SESSION BUNDLE
```

The JSON audit checks the exact saved graph versions and current support of linked reports. It distinguishes a node's direct report support from issues inherited from declared prerequisites. Corrections, changed reviews or missing/mismatched source bytes flag their linked reports and downstream metadata nodes for review. Missing links or parts without labels leave support unknown. A fresh link does not hide a flagged historical one. This is not an action planner or a claim that a prerequisite physically succeeded.

Try a small reproducible before/after example:

```powershell
python examples/graph_review_demo.py
```

The three synthetic nodes demonstrate a direct correction, a dependent node flagged through its prerequisite, and an unrelated node that keeps its existing report support. The demo uses a temporary database and fake bytes, never video or physical kit data. See the [graph audit contract](docs/evidence_contract.md#read-only-graph-dependency-audit).

## Storage

Normal commands persist sessions, revisions, numbered reports and correction metadata in ignored `data/private/sessions.sqlite3`, relative to the code directory. Reports store request IDs, part/cell IDs, actors, UTC times and `manual_report` evidence mode. Accepted writes and revision changes are transactional.

`new` creates an empty session without resetting existing ones. To select another database, put `--db` before the command, for example `python -m undobench --db ./data/private/experiment.sqlite3 new`; use the same option for subsequent commands. Process restarts do not reset saved data. No summary is stored separately. `sessions`, `history`, `chain`, `resume` and the evidence and graph status commands open SQLite read-only. These commands never create missing databases, apply schema migrations or change session state.

Older databases gain an additive `corrections` table on their next writable command; original reports are preserved. Read-only resume can also read older databases without migration. There is no reset/delete command. Deliberately deleting a selected database and its SQLite sidecars after stopping commands removes all its sessions; back it up first if needed.

## Test

```powershell
python -m unittest discover -s tests -v
python -m compileall -q undobench tests
git diff --check
```

Tests use temporary synthetic data. They cover validation, isolation, ordering, retries, stale revisions, rollback, correction chains, legacy-database compatibility, read-only enforcement and process reload. A relocated-code test checks restart behavior without claiming a laptop reboot. No third-party lint or type-check tools are configured.

## Limits and next steps

This command-line tool validates graph metadata and checks evidence references, but it does not decode video, verify actions with computer vision, or decide which assembly steps are safe. It has no AI/API integration or frontend. It has not been evaluated with a real kit or participants. SQLite files are neither encrypted nor tamper-proof.

The synthetic CLI interruption test covers recording, reload, missing evidence and correction. A read-only graph review now traces flagged or missing evidence links across declared prerequisites. Media playback, verified actual before/after conditions, persistent invalidation or physical action planning, and participant evaluation remain future work.

Private briefs, learning notes, runtime databases, media, environments, `.env` files and caches are excluded from Git. Keep personal data out of actor labels and reasons; ignore rules do not detect secrets.
