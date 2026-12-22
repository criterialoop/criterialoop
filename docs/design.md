# Planning from a verified pilot

Install the optional dependencies with `uv sync --locked --extra design --extra dev` in the core checkout. Activate its virtual environment and change to a weekly directory created by the [research wizard](research.md).

```sh
criterialoop research-design --html design.html --with-example
criterialoop research-design --metric seconds --effect 25 --power 0.80 --json
criterialoop research-design --metric success --effect 10 --json
```

The example thresholds are illustrative. Choose a meaningful difference before seeing treatment outcomes. Record the primary outcome, contrast, task population, intended generalization, margins, budgets and decision rule in advance. Use the weekly plan's optional settings in new studies.

```yaml
minimum_gain_pp: 10
design:
  minimum_seconds: 25
  power: 0.80
  alpha: 0.05
  max_repeats: 12
  families: {}
```

Map related task IDs to the same source in `families`. Unmapped IDs count as distinct cases. A researcher must review this assumption, task representativeness and selection bias. The planner cannot infer dependence from similar prompts. Declared duplicates block extrapolation.

## Reading the output

- `waiting` gives workload only. Run smoke and calibration, then generate a verified calibration report using the weekly runbook. Rebuild the HTML after changes. The optional example uses seeded synthetic data.
- `review` requires investigation of pilot issues, dependent tasks or zero repeat variation. Incomplete or altered evidence can fail the command outright. The engine uses the current calibration report, its reviews and sealed results. It never uses main-study results.
- `extend` requests broader pilot coverage. The screen of nine independent questions and four repeats per question, arm and profile is a local policy. For normal differences the relative standard error of the sample variance is sqrt(2/(q−1)), still 50% at nine. Four repeats provide three within-cell degrees of freedom. Both variance components can remain very uncertain.
- `threshold` requires a minimum meaningful difference. CLI overrides and HTML changes only explore scenarios. Record the choice separately in the plan.
- `estimate` returns a feasible prospective design under the stated assumptions. `budget` gives the uncovered requirement and the JSON includes the best affordable estimate when the search allows one. `range` means no candidate met the target within the search.
- The HTML is an offline snapshot of aggregate scenarios. It cannot launch runs, grant approval or write a plan. JSON includes detailed identifiers and review issues. Check it before sharing. Review new questions and recalibrate a new revision before using a recommendation.

## What is estimated

Compare the first two arms within each fixed provider, model and effort profile. A question is paired across arms. Repetitions within and across arms are assumed conditionally independent. Repeat numbers do not identify shared random seeds.

For SDD the default outcome is total agent seconds including preparation, initial work and the change. All completed attempts contribute, including incorrect attempts. Inspect correctness separately. For success the measurement is 100 or 0 for preserved success in SDD or a passed scorecard in other studies. Effect sizes are absolute seconds or percentage points.

For each profile, compute the average within-question sum of the two arms' sample variances W. Let D be each question's difference of arm means with r pilot repeats. Estimate B = max(0, sample variance of D − W/r). The projected variance of a question difference with k main repeats is B + W/k. Extra repeats reduce the second term. More independent tasks reduce the variance of the overall mean, (B + W/k)/q.

The two-sided paired t planning model uses q−1 degrees of freedom and noncentrality sqrt(q) × effect / sqrt(B + W/k). The implementation evaluates the equivalent squared noncentral t through the noncentral F distribution. The per-profile significance threshold is alpha divided by the number of profiles. Each profile must independently meet the requested power. This does not give joint power across all profiles. Additional arms count toward cost only.

For every k from 2 through the configured maximum, search integer q from max(20, pilot task count) through 100,000. The 20-task floor is a local caution for the approximation. Price a complete new version with every task recalibrated. Total runs equal q × profiles × arms × (pilot repeats + k). Judge requests include two passes per run and eight anchor requests per question. Costs exclude prior versions, retries and dollar pricing. Minimize total runs within both caps, then judge requests, then k. Compare a scenario with variance increased by 50% as a sensitivity check.

## Limits and references

These are conditional planning estimates. A 50% stress scenario is not a confidence bound. Heavy tails, rare failures, correlated runs, task selection after screening and shifts in the task mix can invalidate the projection. Review the design on fresh representative cases. A faster incomplete solution can lower total time. The success analysis tests differences, so it cannot establish equivalence or noninferiority. Plan any required preservation margin and multiple endpoints separately before making a no-harm claim.

For background see [Adding Error Bars to Evals](https://arxiv.org/abs/2411.00640) on evaluation uncertainty and [R's paired t-test power documentation](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/power.t.test.html) for the reference calculation used by the numerical regression test. The policy thresholds above are project choices.
