# Weekly research plans

Activate the installed environment, then move to a private directory outside
the checkout. Use a separate draft and a fresh destination.
The wizard and preview do not run models. Keep the generated package private while
the experiment is running.

```sh
criterialoop research-wizard --plan week.yaml --template sdd
criterialoop research-wizard --plan week.yaml --batch --dest ./week-v1
cd week-v1
criterialoop validate --strict-tasks
criterialoop research-smoke
```

Each answer is saved to the YAML draft. Enter arms as JSON, profiles as comma-separated provider/model/effort triples and task IDs as a comma-separated list. Override prompts and delayed requests by task. A single dash removes an override.
Return accepts the shown value. Restart with the same path to edit existing
answers. An existing draft takes precedence over the template switch.
Use a new path with `--template verifier` for the optional public example runner.
Both templates use synthetic examples, so select independent cases for another
study if prior exposure matters. The generated README lists the live steps.

## Pilot scope

New Studio and wizard drafts default to one pilot repeat. With
`pilot_scope: standard` the plan preassigns one method per task and profile,
rotating methods across the matrix. Inspect the assignments and omissions in
the preview or protocol. With `pilot_scope: full` it runs every method once
per task and profile for each pilot repeat. For two tasks, two profiles and
two methods, these choices cost four and eight pilot runs. Four main repeats
always cost 32 runs. The main study uses all methods and excludes pilot results.

A single observation checks delivery, measurement and evidence. It cannot
estimate repeat variation or establish a ceiling. Missing evidence still
blocks progress. Inspect failures, record a reasoned human decision per task
and approve the main phase separately. Additional pilots require a reason
and fresh approval. Plans saved without a scope keep the earlier full
matrix and four-observation calibration minimum.

## Evaluation method

New wizard plans use schema version 2. The schema version is independent of the
research revision. Keep historical plans, locks and evidence in their original
runtime. Changing the evaluation method requires a new plan.

| Selection | Plan fields | Required evidence per submission |
|---|---|---|
| Local tests and human pilot decision | `judge: null`, `qualitative: false` | Sealed checks and trace |
| Add human qualitative review | `judge: null`, `qualitative: true` | Also a reasoned pass or fail for each declared criterion |
| Add Jev scoring | `judge: jev-1.14.0`, `qualitative: false` | Also two blind responses for each submission |
| Add both | `judge: jev-1.14.0`, `qualitative: true` | Jev responses and a separate reasoned human decision |

Model profiles specify the agent doing the task. Enter `[]` in the wizard to
save a model-free draft. Studio offers **Taslağı kaydet**. Workload and cost
remain unknown until you choose profiles. Building an executable study requires
at least one profile. When Jev is off, its request count and price are zero.
No key, price, anchors or Jev response files are required.

New plans specify `scoring: requirements`. Assign one stable `requirement`
to every test of the same behavior. An omitted key uses the check ID. A mandatory
multi-rule check marked `-` affects only its gate. Each local requirement earns
an equal share for passing all of its checks. Local requirements share ten
points with Jev off or 8.5 with Jev on. Jev criteria share the other 1.5
equally. Checks linked by criterion ID keep their gates and leave the local
denominator. A linked counterexample zeros that criterion once. A contradictory
confident pass is flagged in the report.

For submissions, two matching choices at selected probability ≥80% each earn
full credit for pass or zero for fail. Other valid pairs earn the mean of the
two pass probabilities times the criterion weight. Incomplete evidence blocks
scoring. Anchor calibration always requires both correct choices at ≥80% each.
The numerical cutoff is seven before rounding. All three mandatory gates
must pass. A failed gate caps the final score at five. The report shows both
raw and final points. Process scores remain separate. When human review is
selected, all decisions are required and a rejection prevents success without
changing points. Pilot approval before main freeze is a separate decision.

Earlier v2 plans without a scoring field retain per-check scoring, mandatory
human review with Jev and advisory-only Jev evidence.

For qualitative review, define separate observations with an ID, question,
pass and fail conditions. Use `human_items` in the task specification or
the case editor. Link all checks of the same criterion by ID. The engine rejects
duplicate IDs, repeated test inputs and equivalent whitespace-normalized
question text. Review semantic overlap manually before freeze.

After grading and tracing, request Jev only if enabled and authorized.
For human review only, use Studio's **Nitel ölçütleri incele** or run `criterialoop review-ui --study STUDY`.
Open the generated local page, inspect the blinded evidence and export the
reasoned decisions to `artifacts/STUDY/review/human-decisions.json`. Keep
this file private. Reopening local review does not call a provider.

## Functional SDD pilot

For a new version 2 SDD plan using `scoring: requirements` and Jev, set
`functional_pilot: true` before freeze to measure behavior separately.
Omitting it retains the original order. Define distinct code quality questions,
with positive and negative examples, before seeing any pilot submission.
Give every executable behavior a local requirement ID. Using the same ID for
a Jev criterion fails validation. Review semantic overlap during task design. All four quality examples must pass functional checks, including the two with negative quality labels. Smoke verifies those examples independently of the two faulty functional references.

After authorized pilot runs, grade and trace all attempts. Run
`criterialoop report --study PILOT_ID --functional` to print a read-only JSON
summary of sealed evidence. It shows first delivery, change success, regressions,
timing and local points out of 8.5. It cannot issue a final scorecard or
calibration approval. Missing attempts, inconsistent checks or damaged
evidence stop the report.

| Jev example check | Functional pilot | Quality, combined score and main study |
|---|---|---|
| Pending or valid failure | Local measurement available | Blocked |
| Incomplete or invalid | Blocked for integrity review | Blocked |
| Passed | Available | Submission judging may proceed with authorization. Main still requires pilot approval. |

A failed example stays failed. No automatic retries, silent reweighting or
reuse of the old pilot under a changed plan. Qualitative human review remains
a separate optional condition. The CLI and Studio require the same evidence.

## Check saved judge examples

Inside a frozen study, run `criterialoop calibrate-anchors --offline` to read the
same evidence as Studio. No API key or new request is needed. Exit code 0
means passed or disabled, 1 means a failed evaluation and 2 means missing
or invalid evidence. The JSON shows both choices and their probabilities. Diagnostics count
valid choices, choices below the threshold, agreeing pairs and fully
passing examples separately. Reversed passes share the same evidence.
They cannot establish a population error rate.

For current SDD plans, both examples and submissions provide the task,
change request and complete final implementation. Plan files, expected
labels and grading fixtures stay out of this evidence. The reader validates
the option order, answer type, complete probability distribution, highest
choice and normalized confidence. Arithmetic checks allow floating-point
noise up to 0.000001. The 80% threshold uses the unrounded selected probability
in each pass. A malformed response is a technical error.

For a new plan with Jev enabled, authorize the first paid check separately.
The live command `criterialoop calibrate-anchors` checks four examples per task
twice, with reversed options on the second pass. Both choices must match the
expected label and each chosen probability must reach 80%. A separate
confidence value cannot substitute. Incomplete and failed checks block the default pilot. The functional SDD option above permits local measurement on a complete negative verdict. Reopening results never retries a request. Restore missing evidence from
a trusted backup or revise the plan in a fresh directory. Changing the evidence
invalidates the corresponding pilot review. Human pilot approval remains
mandatory even when the judge is disabled.

## Review the design

- Replace example model IDs with profiles available to your accounts. Provider
  adapters are checked locally. Confirm account access and CLI versions separately.
- Arm IDs, profiles, questions, selected tasks, repetitions and spending limits
  belong in the draft. Run and judge caps validate the planned matrix. They do
  not meter retries, subscriptions or dollars. When enabled, Jev volume assumes two passes
  per run plus four two-pass anchors per task.
- A custom `package` points to a directory of task folders relative to the draft.
  Use the generated tasks as examples. Provide one prompt, starter, isolated
  cases, gold and alternate overlays, two negative overlays with expectations,
  and, only for Jev, four judge anchors and atomic questions. Revalidate prompt changes
  against all tests. The SDD template uses main.py, change.md and new cases
  with IDs beginning with change_. Keep initial cases covering all three gates.
- The smoke check uses a local Docker image, offline reference grading and
  optional dry judge packaging. It does not validate live CLI or judge behavior.
  The pilot and main freeze require matching smoke inputs. A changed input,
  image, core or matrix requires fresh smoke and a new pilot.
- `check-calibration --verify-references` produces a review ID. Record one
  attributed decision per task. Approve clear tasks, or document a justified
  exception for reviewable statistical signals. A hard hold cannot be waived.
  Reject, revise, repeat and exclude leave the task pending. They never mutate
  frozen data or dispatch agents. Change the draft and increment revision in
  a fresh destination to apply design changes. Every task in a new version is
  recalibrated. The last recorded decision governs until freeze.
- Review history and pilot evidence are needed to load the main study.
  Preserve them with the original project. Checksums detect changes. They
  do not authenticate a reviewer with write access to the entire archive.
  Standalone legacy projects remain outside this workflow.

## SDD

The direct arm has one implementation invocation. In the other arm a planning
invocation requests SPEC.md, PLAN.md and TASKS.md, then a second invocation
resumes the same session. Restrictions on implementation files apply to the
programming step. The planning turn allows only the three named documents.
This permission is absent from the direct and delayed requests. Both arms keep their workspace for a fresh session
with an identical delayed change request. No test-first instruction is added.
The planning invocation and its startup overhead count toward initial time.
The configured limits apply to each invocation. Document this additional
opportunity to use tools and budget when interpreting the result.

The initial submission is graded against the original private cases. All of
those cases run again alongside the change cases. The report records each
previously passing case that now fails. The pre-code checkpoint compares
non-document files with the starter and checks for three nonempty documents.
This observes saved state. It cannot prove the semantic quality, creation
order within a turn, or later use of the documents.

Read `artifacts/<study>/SDD.md` and `sdd.json` alongside the generic product scores. Compare profiles
and tasks separately. A positive net time saving means that the later saving
exceeded the initial overhead on these observations. Interpret it alongside
initial success, change success, preserved success and regressions. Incomplete
or timed-out groups receive no time comparison. The pilot is excluded from
main results. No automatic publication or statistical inference is performed.
