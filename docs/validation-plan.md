# V3 validation plan, frozen before drawing validation outcomes

Compare V2 at 8c4dc0d and V3. Match the 60,000 previously seen experiments as
a development replay only. Keep both 40k and 20k series separate in exports.
Use the locked cases and independent Philox streams in scripts/fresh_cases.py
for the first prospective comparison. One thousand experiments per population,
seed 37190413, one profile, 10 percentage points or 15 seconds as primary margins,
5 points per quality tolerance, alpha .05, operational timeout 7,200 seconds.
Run all draws once after freezing the decision code. No early stopping or
recalibration on the validation data. Publish all cases even on failure.

The four physically bounded generators guarantee each total time ≤120 seconds
by construction. Give V3 the declared bound only on those four. Report V3
without this information as well, and use identical trial rows for all versions.
Time cases without this guarantee retain V2's protection. The observed maximum
alone cannot supply this guarantee. Preserve the population mean target.

A false claim is any definitive verdict inconsistent with the analytic target.
At an exact threshold any definitive claim is false in this set. Report wrong,
correct and withheld counts over all draws and also the error fraction among
definitive decisions. Compare paired gains and losses. There is no single
real-world risk represented by this artificial mix.

Working acceptance criteria for this validation, selected by the implementer

- More correct decisions on the development replay and on the fresh suite,
  including a net gain without additional bound information.
- On the fresh suite the one-sided 95% Hoeffding lower bound for the average
  paired increase in correct classification must exceed zero. For n independent
  paired experiments with differences in [−1,1], subtract sqrt(2 log(20)/n).
- For every fresh scenario, at most 1% observed false claims and a one-sided
  exact binomial upper bound below 2%, using alpha .05/16 for simultaneous
  protection across the 16 scenarios. On development, no scenario above 1%.
- Report all V2 risk increases and abstentions. No tuning of margins, scenario
  mix, trial counts or rule selection after examining the fresh results.
  The study is an internal synthetic validation, without external peer review.
