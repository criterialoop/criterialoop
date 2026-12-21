# Validating the decision engine

Open **Simülasyonlar → Arşiv** in [Studio](studio.md) without selecting a study.
Use the error filter to find scenarios with a false claim by either version.
**Tüm senaryolar** shows paired counts across the selected series. Select a decision to inspect the first experiment
with that outcome. The table shows the population effects, observations,
intervals and the engine's rationale. Each series is downloadable as JSON.

The bundled simulations are synthetic checks of [paired inference](reliability.md).
They use one profile and two methods, with no study files, model calls, human
ratings, network requests or judge calls. They exercise the analysis from
individual trials onward. They cannot establish that a particular benchmark,
its task selection, grades or model outputs are valid. This is a separate
numerical implementation in the same project, without external peer review.

## Comparing the two engines

Both series were replayed with the original engine at commit 28881f6 and the
V2 engine at 8c4dc0d. Every plan and ordered input sequence matched by SHA-256.
The original reports remain in simulation-v1.json and simulation-v1-check.json.
The pinned simulation-v1-index.json records those checksums, input hashes and
original decisions (0 benefit, 1 harm, 2 equivalent, 3 withheld). The second
implementation checks the original verdict sequence and the new decisions.
Studio shows transitions and first changed examples with their trial IDs.

| Experiments | False claims, old → new | Correct claims, old → new | Withheld, old → new |
|---|---:|---:|---:|
| First 40,000 | 1,586 → 4 | 13,193 → 6,530 | 25,221 → 33,466 |
| Second 20,000 | 840 → 0 | 6,571 → 3,270 | 12,589 → 16,730 |
| Both | 2,426 → 4 | 19,764 → 9,800 | 37,810 → 50,196 |

These are counts across selected stress conditions. They cannot estimate
real-world accuracy. Both series were seen during development. Neither is
a fresh external validation. All 12,386 changed decisions were withheld.
Of those, 2,422 were previously wrong and 9,964 were previously correct.
The new checks found no missing events directly. In the three regular time
controls the 7,200-second timeout led to 9,000 lost correct decisions. In the
quality-loss control 2,973 of 3,000 true harms were still identified. The
remaining four false benefits occurred exactly at the 10-point rate boundary.
The first such observation was experiment 854 of the first series. Its observed
gain was 29.375 points. Even after the most favorable question was removed,
the lower bound was 10.36 points, still above the margin.

## Reproduce

For these historical results, run from commit 8c4dc0d in the locked environment. See [V3](validation.md) for current commands. Each run emits JSON on stdout.

```sh
uv sync --locked --extra design --extra dev
.venv/bin/python -m evalcore.simulation --workers 5 > first.json
.venv/bin/python -m evalcore.simulation --workers 5 --seed 47931 --draws 1000 > check.json
.venv/bin/python -m evalcore.simulation --case rare --seed 20261217 --index 0
.venv/bin/python -m pytest tests/test_simulation.py
```

To audit the frozen engine itself, use a checkout with the original commit
in history. The following reads that source without modifying the worktree.

```sh
base=$(mktemp -d)
git archive 28881f652b0db1ae2c12f4fc8015886371ce710c src/evalcore | tar -x -C "$base"
PYTHONPATH="$base/src" .venv/bin/python -B scripts/replay_baseline.py > "$base/index.json"
cmp "$base/index.json" src/evalcore/assets/simulation-v1-index.json
```

The trial index starts at zero. Studio numbers experiments from one. Each trial
gets a PCG64 generator seeded from the series seed, stable scenario stream ID
and index. The two series contain 2,000 and 1,000 fresh draws per scenario
respectively. Paired controls share draws across scenarios. Worker count does
not affect trial identities. JSON includes library versions, a source fingerprint
and a content checksum. Archive the complete environment for numerical replay.

After changing the engine or scenarios, review the results and replace the two
files in `src/evalcore/assets/` as `simulation.json` and `simulation-check.json`
respectively. Studio rejects a stale fingerprint or checksum. Hashes detect
accidental drift and cannot authenticate a malicious release.

## Two different checks

1. Generate the paired outcomes and run the production `analyze` function on
   every complete trial matrix. Compare the mean effects and verdict to a separate
   calculation on raw arrays. The reference uses sample moments, a t critical value
   and finite products directly at each decision boundary. It tests every distinct deletion for rates and separately applies the time stress and duplicate checks. It does not call the
   engine's interval inversion or classification functions. Both calculations
   use the same decision policy and SciPy distribution library. A mismatch aborts
   the run. Tests also check displayed time intervals against
   [SciPy's one-sample t test](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ttest_1samp.html)
   and enumerate the exact probability mass for a two-point rate null.
2. Compare each verdict to the predefined population truth. This second check
   can fail even if the two implementations agree. A definitive label that
   conflicts with truth is wrong. At an exact margin any strict decision is
   wrong in these scenarios. Withheld decisions are counted separately.
   Report the wrong count over all experiments, the conditional fraction among
   definitive decisions when available, and misses of any true effect by its
   interval. The first proportion uses a per-scenario 95%
   [Clopper–Pearson interval](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats._result_classes.BinomTestResult.proportion_ci.html).
   These intervals measure Monte Carlo uncertainty for a fixed generator.
   There is no pooled accuracy claim or simultaneous guarantee across scenarios.

## Generators and original findings at 28881f6

Time savings are A minus B. The baseline is Gaussian with standard deviation
25 seconds. A signed shock occurs independently on 1% of questions in rare-event
scenarios. Positive execution times encode the signed difference. Other controls
replicate the same 20 questions eight times with or without family declarations.
For quality controls A always succeeds, and B loses an old check with probability
0%, 5% or 20%. Both quality effects are therefore identical in these controls.
Margins are 15 seconds and 5 percentage points per quality outcome. Standard
success scenarios draw independent Bernoulli outcomes for A (50%) and B
(25%, 50%, 60% or 75%), with a 10-point margin. All use family alpha 0.05.
These are synthetic settings only.

| Scenario | False claims in 2,000 | False claims in 1,000 | Explanation |
|---|---:|---:|---|
| Rare delay | 413 | 213 | All false benefits missed the rare loss |
| Same delay, 640 questions | 1 | 4 | 1,995 and 996 decisions were withheld |
| Rare gain | 395 | 230 | Missing the gain led to false harm |
| Rare delay around a zero baseline | 388 | 195 | Missing the delay led to false equivalence |
| Unreported copies | 318 | 174 | Pseudoreplication narrowed the interval |
| Declared copies | 0 | 0 | All decisions were withheld |

With a 29-second baseline and a 4,800-second penalty at probability 0.01,
the population savings are −19 seconds. A random set of 160 independent
questions misses the penalty with probability 0.99^160, about 20.03%.
A narrow observed t interval can then support the opposite conclusion.
More questions can reduce this failure mode while leaving substantial uncertainty.
Sample plausible rare tasks explicitly, justify population weights, declare
families and report the unresolved share. The simulations do not modify
production thresholds or certify a universal minimum sample size.
