# Paired validation of V3

Open **Simülasyonlar** or visit `/#validation/fresh` in Studio. Choose a row to
see the true effect, observed example, engine decisions, intervals and counts.
The first example prioritizes a false claim, then a disagreement. The CSV
contains counts for the selected dataset. The development CSV includes both
seeds. Studio also keeps the historical [V1 and V2 results](simulation.md).

## What changed

For standard success comparisons with one repetition per question, V3 uses
the same bounded-mean construction with fixed fractions 0.10, 0.20, 0.25,
0.30, 0.35, 0.40, 0.50, 0.75 and 0.999. The design fixes these fractions
before looking at any trial. This gives more weight to moderate alternatives.
Each factor retains its expectation bound. The division by the number of
fractions, multiplicity adjustment, and deletion checks still apply.
Other rate designs keep their earlier fractions. See the
[method and assumptions](reliability.md) and the
[bounded-mean betting approach](https://arxiv.org/abs/2010.09686).

For SDD, the default retains the earlier rare-event check. The optional
`design.runtime_bound` requires `seconds` and a textual `evidence` statement
in the plan. Supply it only when an independent constraint guarantees the
entire measured runtime of each method, including preparation and change,
lies in [0,B]. A per-call timeout and a pilot maximum do not establish this.
If one complete run exceeds B the profile is withheld, without clipping,
replacing the limit, or selecting a fallback based on outcomes. Incomplete
runs still block time conclusions. The tool cannot verify the researcher's
justification or infer the support of unseen tasks from observed ones.

Given that constraint the per-question mean difference lies in [−B,B].
Apply the original bounded-mean mixture to the normalized differences,
then scale its endpoints back to seconds. This replaces both the paired t
approximation and the additional hypothetical one-call shock for this design.
It preserves the mean estimand. The quality checks and family error budget
still apply. Report the external assumption whenever using this mode.

## Results

The [prospective protocol](validation-plan.md) and generator were committed
at 815c4cb. The engine and comparison runner were fixed at a8ca6e3 before
generating prospective outcomes. The V2 comparator is the original analysis
module from 8c4dc0d. Both versions received the same ordered trials. The
comparison covers inference, excluding providers, judge quality and capture.
This is an internal synthetic evaluation, without external peer review.

| Dataset | Version | Correct | False | Withheld |
|---|---|---:|---:|---:|
| Development, 60,000 | V2 | 9,800 | 4 | 50,196 |
| Development, 60,000 | V3 | 10,135 | 8 | 49,857 |
| Prospective, 16,000 | V2 | 4,025 | 1 | 11,974 |
| Prospective, 16,000 | V3 with identical information | 4,408 | 1 | 11,591 |
| Prospective, 16,000 | V3 with four known bounds | 7,408 | 1 | 8,591 |

The additional 3,000 correct decisions require information that was available
only in the four bounded synthetic populations. Each has a 120-second limit
guaranteed by the generator. Three yielded 1,000 correct decisions each.
The exact-boundary population remained unresolved. Time studies without
this information can still have very low power. The 60,000 old experiments
received no additional information. The increase from four to eight false
claims there occurred at the exact rate margin.

Under the specified mix of fresh cases, the lower bound on the paired gain
with all information was 19.21 percentage points. The largest one-sided
simultaneous upper limit for the false-claim fraction was 0.794%.
The calculation uses [exact binomial limits](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats._result_classes.BinomTestResult.proportion_ci.html)
with a Bonferroni split. The denominator includes every draw in the scenario.
The separate conditional rate excludes withheld decisions. All five working
criteria passed. Neither the synthetic prevalence nor these thresholds define a
universal deployment guarantee. The fresh set is now seen. Reserve new
populations for future confirmatory comparisons.

## Replay from a source checkout

Use a checkout with 8c4dc0d in its Git history and the locked environment.
The commands write audit outputs to a temporary folder. They do not overwrite
the bundled results.

```sh
uv sync --locked --extra design --extra dev
base=$(mktemp -d)
git archive 8c4dc0deef1d2870f7f02d7e41032bdb13ffcf86 src/evalcore | tar -x -C "$base"
PYTHONPATH=src .venv/bin/python -B scripts/compare_engines.py "$base/src/evalcore/reliability.py" > "$base/development.json"
PYTHONPATH=src .venv/bin/python -B scripts/compare_engines.py "$base/src/evalcore/reliability.py" --fresh > "$base/fresh.json"
cmp "$base/development.json" src/evalcore/assets/validation-development.json
cmp "$base/fresh.json" src/evalcore/assets/validation-fresh.json
.venv/bin/python -m pytest tests/test_validation.py
```

The runner checks the V2 module hash before loading it, compares development
inputs and V2 counts against the archives and checks decisions by a separate
raw-data calculation. The fresh generator uses separate Philox streams for
each case and draw. The runner records generator, environment, engine and
input provenance. Studio verifies pinned report checksums and reconciles
counts, transitions and examples before display. Reproducing identical bytes
requires the same numerical environment. Hashes detect local drift but do
not authenticate an untrusted host.
