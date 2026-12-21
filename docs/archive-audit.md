# Auditing historical experiments

This independent check recounts archived observations without loading the weekly
experiment plugin, importing a submission, invoking Docker, contacting a model,
or rewriting any score. It supports single-study archives. Live studies use [verified runs](verified-runs.md). Historical archives remain read-only.

## Run locally

From the core checkout with Python 3.12 or later, install development
dependencies once with `uv sync --frozen --extra dev`. The following commands
can then run offline.

```sh
uv run --no-sync python -m pytest -q
uv run --no-sync python -m evalcore.audit /path/to/weekly-repo/artifacts/main-v1
uv run --no-sync python -m evalcore.audit /path/to/weekly-repo/artifacts/calibration-v1
```

The command prints JSON to stdout. Keep it private until reviewed. It includes
study metadata, condition names, model names and run IDs. It omits candidate
text, credential data and the blind mapping. Exit codes are:

- **0** — checks completed without review signals.
- **1** — results are available, with exclusions, discrepancies or review signals.
- **2** — invalid invocation, inconsistent archive, or missing required evidence.
  No partial result should be published.

A clean audit cannot establish the validity of a research hypothesis, the
honesty of archived evidence, or the completeness of a grader. Work with trusted
local archives. The matrix and freeze lock are compared for equality, not
authenticated against an external signature.

## Evidence and denominators

The archive must retain the original internal capture links. Each run's
`capture/session.jsonl` resolves to its selected
`attempts/<attempt_id>/capture/session.jsonl`. Preserve these links when moving
an archive. The auditor checks identities across the frozen matrix, manifests,
grades, traces and results. It checks presence and size of session logs for
included observations. Only the targeted TDD replay parses event content.

- The cell key combines task, condition, provider, model, effort and execution
  mode. Repetitions start at 1. Ambiguous blocks with duplicate repeats are
  rejected. The frozen plan supplies the denominator.
- Infrastructure errors are excluded before aggregation. Timeouts and
  exhausted budgets remain unsuccessful observations under this protocol.
  Pending rows, missing evidence and unresolved scores invalidate the recount.
- `conditions` reports successful runs, valid runs, complete and incomplete
  cells, and cells with all planned repetitions successful. A 3/3 observation
  in a planned four-repeat cell is incomplete. For designs with different
  repetition counts, inspect individual cells before interpreting consistency.
- If present, the legacy `final_analysis.json` table is checked against the
  recount. The auditor does not rewrite it. It does not recompute rubric scores.
- For archived Jev results the two requests are checked for matching evidence
  and question IDs, answer coverage and judge identity. Rule filenames, internal
  identifiers and truncation markers trigger review. The scanner is limited to
  known patterns. The evidence may be legitimate even when flagged.
- The TDD check looks for a specific Claude Bash heredoc pattern with linked
  tool results. It flags contradictions for review only. A command transcript
  cannot prove filesystem order or the quality of a test.
- Calibration uses scorecards or the historical deterministic Gate 2 report.
  These are separate measures. Per-profile flags use descriptive defaults
  (mean below 4 or at least 9, fewer than four observations, constant scores,
  possible gate caps, and unanimous violations with high scores). A uniformly
  failing critical check across at least four valid observations also warrants
  review. These thresholds do not approve or automatically revise a task.

## Portable checks

Run `python -m pytest tests/test_archive_audit.py tests/test_retrospective.py`
for synthetic archive and pairing tests. Keep study-specific expected results
with the original archive outside the checkout.
