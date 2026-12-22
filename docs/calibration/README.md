# Pilot decisions and historical replay

Run from a weekly project after freezing, running, grading, tracing and
completing any required judging. Use a new pilot ID after changing inputs.
Historical plans without an explicit scope use the original four-observation
minimum. New [research plans](../research.md#pilot-scope) validate the exact
assigned matrix. A single repeat is a technical screen. Neither a clean screen
nor a passing judge check replaces the human review before the main study.

```sh
criterialoop check-calibration --study calibration-v1 --format markdown
criterialoop check-calibration --study calibration-v1 --verify-references > pilot.json
```

The first command issues recommendations without executing reference code.
The second also runs trusted weekly gold and negative fixtures. Review their
code first. At least one passing gold and two correctly rejected negatives
are required per task. Equivalent implementations and event detectors still
need independent validation. Live scoring writes verified scorecards.
Exit 0 means no outstanding live diagnostic, 1 requests review, 2 blocks
evaluation on invalid inputs. A missing manifest or required judge response
blocks the command. Infrastructure exclusions appear as missing slots.
The legacy Python helper `scoring.check_calibration_gate` summarizes scores
only. Use the CLI for matrix, trace, evidence and reference checks.

The Markdown view uses Turkish advice and substitutes labels for profile
and arm names within each report. Check IDs, task names and researcher notes
can reveal the experiment. Review before sharing. Technical JSON contains
actual identifiers, policy, cell statistics, task decisions and review holds.
No command edits a question, launches model runs, determines statistical
power or grants permission to freeze a main study.

## Policy

Add settings under `calibration_gate` in the weekly `specs/study.yaml`
before freeze. This example presumes a matched two-arm pilot for task T.

```yaml
calibration_gate:
  target_a_score_min: 3.5
  target_a_score_max: 8.0
  ceiling_reject_threshold: 9.0
  minimum_repeats: 4
  required_conditions: {T: [A, B]}
  target_probes: {T: suite_ran}
  exposure_conditions: [B]
  control_blocks: [auxiliary]
  revision_limit: 2
  revisions: {T: 0}
  revision_notes:
    T:
      ceiling: "If confirmed, remove the sample implementation. Retain the public contract."
      floor: "If confirmed, supply the unrelated parser. Keep the verification requirement."
```

- A cell uses task, provider, model, effort, mode and condition. Listed
  control blocks remain visible and separate. Each primary profile needs
  all declared arms. For designs that deliberately change mode across arms,
  use separate pilots or review unmatched cells manually.
- A configured probe counts only explicit `applied` and `violated` outcomes.
  Missing, inapplicable or ambiguous events never count as clean runs.
  Exposure checks flag unavailable, metadata-only, merely available or
  wrong-target exposure. They cannot prove that an instruction was read.
  Optional `min_combined_violation_rate` requires an observed target violation
  in each cell and a minimum aggregate rate within each task and arm.
  Use only where that expectation applies to every arm, e.g. a baseline pilot.
- Missing runs, execution issues and measurement contradictions take priority.
  A high score plus a target violation in the same run calls for inspection.
  Differences between matched profiles or arms call for a comparison before
  changing difficulty. A cap pileup needs at least two capped scores and half
  the cell. A floor candidate has a low mean, zero passes or all gates failing
  across runs. Ceiling candidates meet the mean threshold. Constant,
  high or universally passing cells also require review. These are screening
  rules. A single arm cannot establish a treatment effect.
- Researcher-authored notes supplement generic action advice. Valid keys
  are `coverage`, `execution`, `measurement`, `profile`, `contrast`, `cap`,
  `floor`, `ceiling`, `distribution`, `sample`, `pilot`, `keep`. No model
  drafts or validates task-specific wording. Treat changes as hypotheses.
  Change one factor, check the references and rerun affected cells under
  a new freeze. Repeat deficits exclude control blocks and entirely absent
  arms. They are not estimates of statistical power or cost.
- For live studies declare completed revision counts before freeze. The
  revision hold requests a manual scope decision. Keep pilot evidence
  separate from the main analysis.

## Historical pilots

Use your own local policy file containing the fields under `calibration_gate`
without the wrapper key. Supply pilot directories from the same experiment
in chronological order. Keep the policy and reports outside this checkout.

```sh
criterialoop replay-calibration --format markdown --policy /path/to/policy.yaml \
  /path/to/project/artifacts/calibration-v1 /path/to/project/artifacts/calibration-v2
```

Replay reads unsealed archives only, calls the independent auditor, verifies
the rubric against each freeze, and compares per-cell counts and means.
It checks scorecard caps and pass criteria, or reconstructs the historical
deterministic score over active dimensions. The latter uses archived target
labels and leaves full pass counts unknown. Neither path re-runs historical
graders, providers or judges. Changes to any tracked file under a task
count as a revision, including grader-only changes. Only earlier supplied
rounds contribute. Main studies, mixed experiments and mixed score bases
are rejected. Replay exit 0 means the analysis ran. Archived reports always
have `ok=false`. Historical consistency cannot prove that raw records were
complete, a detector was correct, or suggested changes would improve a pilot.
