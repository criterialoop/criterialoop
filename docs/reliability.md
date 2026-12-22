# Reading a main study

Install with `uv sync --locked --extra design`. Open **Güvenilirlik** in [Studio](studio.md).
**Araştırmam** shows the current plan and any missing thresholds before the main report.
**Yapay örnekler** creates four synthetic illustrations in memory. These examples never
enter a study directory, approval record or publication.

After a complete wizard main report, look in `artifacts/<main-id>/` for
`GUVENILIRLIK.md` and `reliability.json`. From the study directory,
`criterialoop research-reliability` recomputes the analysis without writing files.
Add `--json` for machine-readable results. Studio also checks its report receipt
and compares the saved result with a fresh analysis. Reproduce with the same frozen
source, study files and numerical environment. Local hashes detect changes within
the [evidence model](verified-runs.md). They cannot authenticate a malicious host.

## V3 changes

The [V3 validation guide](validation.md) documents the single-pair rate grid
and the optional externally guaranteed total-time limit. The time stress check
below applies when no such limit is available.

## What is compared

Select the thresholds before the pilot. Revisions use a fresh project. Blank
thresholds remain unset. A declared quality tolerance of zero is a real boundary.
An unspecified or zero primary benefit threshold disables practical benefit and
equivalence decisions.

The plan's first two methods define the contrast, separately for each provider,
model and effort combination. Other methods must have complete evidence but are
outside this decision. All differences are oriented to favor the second method.

- Standard studies use the change in the proportion of passing scorecards,
  in percentage points, against `minimum_gain_pp`.
- SDD uses seconds saved, including preparation, implementation and the later
  change, against `design.minimum_seconds`. This measures agent time. Human
  effort, calendar latency and price require separate measurements.
- SDD full success requires completion, all original checks on the first delivery,
  and every original and new check on the final delivery. Set
  `design.max_success_loss_pp` to the tolerable drop in that rate.
- SDD regression counts a run once if any initially passing original check fails
  after the change. Set `design.max_regression_increase_pp` to the tolerable rise
  in this rate. A rise from 3% to 4% is one percentage point.

Every planned main slot must be present exactly once with matching evidence.
Calibration and smoke measurements are excluded. Timeout and turn-budget failures
count as unsuccessful. In SDD, incomplete pairs suppress time and regression
estimates and block a decision. Missing planning checkpoints also block the
decision. With no full success in either method, speed cannot establish benefit.

## How to interpret the evidence

Average repetitions within each question and method, then average paired
question differences with equal weight. Repetition numbers do not imply shared
random seeds. The sampling unit is a question, as discussed in
[Adding Error Bars to Evals](https://arxiv.org/abs/2411.00640).
The project requires at least 20 independent questions and withholds inference
when questions share a declared family. This is a policy floor. It cannot guarantee
adequate precision. Declare related cases in `design.families`. Undeclared cases
default to distinct families. The software cannot establish independence or
representativeness from names.

For family error budget α, use a two-sided interval with error δ = α / K, where K
counts all profiles times the number of decision metrics (three for SDD, one
otherwise). [Bonferroni adjustment](https://itl.nist.gov/div898/handbook/prc/section4/prc473.htm)
also multiplies each two-sided p-value by K, capped at one. The displayed p-value
tests zero mean difference. Threshold decisions use the unrounded intervals.

- For time, use the paired Student t interval with q − 1 degrees of freedom
  and standard error sd(differences) / √q. The interval is exact under independent
  normal differences, approximate otherwise. Zero observed variance withholds it.
  Check skew and outliers before publication.
- For rates, divide each paired percentage-point difference by 100 to get X
  in [−1, 1]. Following the [betting approach for bounded means](https://arxiv.org/abs/2010.09686),
  the implementation fixes fractions 0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 0.95 and 0.999.
  For a candidate mean u in (−1, 1), multiply the factors
  `1 − f + f(1 + X)/(1 + u)` across questions for each f, then average
  the products to obtain W(u). Under independent draws with common mean ≤ u,
  every product has expectation ≤ 1. Markov's inequality bounds the probability
  of W(u) ≥ 2/δ by δ/2. Invert this monotone test by bisection for the lower
  endpoint and repeat with −X for the upper endpoint. The two-sided zero-null
  p-value is `min(1, 2/max(W_X(0), W_−X(0)))`. This conservative interval retains
  uncertainty even when every observed difference is zero.

The entire primary interval must lie above +m for benefit, below −m for harm or
strictly inside (−m, +m) for practical equivalence. This is a conservative
[interval criterion for equivalence](https://journals.sagepub.com/doi/full/10.1177/1948550617697177).
For each SDD quality measure the lower endpoint must exceed the negative tolerance
for non-inferiority. An upper endpoint below that boundary supports harm, even
when time improves. A missing tolerance, uncertain safety or zero full successes
for the second method prevents a favorable conclusion. An unresolved comparison
is **Kanıt yetersiz**. A common verdict requires agreement across all profiles.

## Additional safeguards in schema 2

The original intervals, effects and p-values stay visible. Extra checks can
withhold a claim. They do not promote an inconclusive result to a finding.

- For q independent questions, set p = 1 − α^(1/q). With independent draws,
  the probability of seeing zero events at that hypothetical frequency is
  (1 − p)^q = α. This is the one-sided zero-count binomial limit, checked
  against [SciPy's exact interval](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats._result_classes.BinomTestResult.proportion_ci.html).
  We stress the reported time interval [L,H] using [L − pT,H + pT] where T
  is the study's per-call timeout. The original time claim must survive both
  directions. The use of one call is a conservative project policy, a
  hypothetical delay or saving. It does not measure unseen events, bound
  end-to-end duration, or create a new confidence interval. The median of
  paired question differences is descriptive. The target remains mean savings.
  For q = 160, T = 7,200 and α = 0.05 the shift is ±133.55 seconds.
  A 15-second equivalence margin is then unreachable, even for identical
  population means. Plan independent coverage before running the study.
  Avoid tuning the timeout after looking at outcomes. The four teaching
  examples in Studio use 180 seconds, separate from the locked simulations.
- Each rate claim must also hold after any single question is omitted.
  For a fixed sample size each bound is monotone in each observation. Removing
  the largest observation gives the smallest lower bound, removing the smallest
  gives the largest upper bound. Only relevant endpoints are checked for a
  one-sided claim. The separate influence display still summarizes means.
- In complete SDD data, sort repetitions within each arm and compare the paired
  time vectors across questions. At least two distinct repeated vectors with
  sub-millisecond detail trigger an independence review. This heuristic can flag
  legitimate ties and miss related cases. Record known families explicitly.
- Evidence of unacceptable quality loss can still support harm when the time
  claim fails its stress check.

See [paired validation](simulation.md) for consequences, including lost power.
The [planner](design.md) approximates power for
one outcome against zero. It does not guarantee a threshold decision, simultaneous
quality preservation or the same power for bounded outcomes. Avoid choosing
questions, thresholds or the stopping time after viewing main outcomes. Repeated
pilot selection can narrow the population represented. Report that selection,
the actual cases and environments, and the limits of any generalization.
