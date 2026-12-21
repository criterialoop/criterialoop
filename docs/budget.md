# Allocating runs before a new study revision

Open **Koşu bütçesi** inside a study or choose **Bütçe seçeneklerini karşılaştır** in the wizard. The home page also links to an editable example at `/#budget`. The example uses 1,800 runs, 4,200 Jev requests, two profiles and two methods. These are illustrative caps. Registered studies start from their own limits.

Changing the calculator does not save changes, select model identities, approve evidence or execute runs. Export the JSON to keep the assumptions and alternatives. Decide which profiles cover the population of interest before comparing treatment outcomes. Create a new revision and recalibrate when changing tasks, profiles or repetitions.

See [USD costs and spending limits](costs.md) for the registered study. Changing this allocation preview does not update its saved plan or dollar limit.

## Transfer a registered option to a research design

1. Open a registered study and select **Koşu bütçesi**. If the selected profiles do not fit, **20 soruluk senaryoyu dene** can raise the preview caps to the minimum needed for the selected repeat floor and reserve. It also sets the question limit to the required floor. The original study stays unchanged.
2. Select **Öneriyi tasarıma aktar** or use **Aktar** on an eligible row in the repeat table. Demo and unsaved wizard previews cannot create a registered revision. The server recomputes eligibility from the source inputs and any verified pilot. A blocked recommendation cannot be transferred.
3. Review the original and target design side by side. All original questions and methods stay selected. If fewer profiles fit, choose the exact identities explicitly. The new run and Jev caps exclude the requested reserve. The protocol records the original scenario caps and the reserved percentage.
4. Select the remaining questions. Built-in examples can be extended with verified English bank cases. Bank studies keep their language. External packages supply their own additional tasks and allow family labels. The server checks case compatibility, normalized family names and shared known bank or built-in source URLs. Independence beyond these checks remains a research assumption.
5. Fill in the relevant decision thresholds. Explain the number of independent cases and repetitions, the profile population, the practical effect and, for SDD, the two quality tolerances. A capacity check cannot prove adequate power. Investigate warnings about identical quality or missing prices.
6. **Tasarımı kaydet** saves one editable local draft per registered source under the workspace's private `.designs` directory. Missing cases do not create placeholders. Reopen it with **Kayıtlı tasarıma dön** after verifying more cases. A stale preview or conflicting draft must be reviewed again.
7. **Yeni sürümü oluştur** requires a complete design and explicit confirmation. It validates the selected row, thresholds, questions, prices and version again, then builds a fresh directory. The source stays unchanged. Review the generated `PROTOCOL.md`, `specs/allocation.json` and archived `specs/source-protocol.md`. The revision must pass smoke, freeze, calibration and review again before main execution. Nothing in this flow starts a job.

The USD forecast uses the target matrix with price and usage assumptions for the selected identities. When available, the estimate projects the verified source pilot. Confirming creation copies saved rates, assumptions and any USD limit into a fresh ledger. Recheck the limit before running. It applies separately to each revision. Pilot observations, decisions, previous spending, provider credentials and execution approvals never transfer.

## Counting work

For q distinct questions, m profiles, a methods, p pilot repetitions and k main repetitions per cell, the complete new revision costs

- q × m × p pilot runs for standard scope, or q × m × a × p for full scope
- q × m × a × k main runs
- zero Jev requests by default. Enabling Jev adds two requests per run and eight control requests per question

A profile is the provider, model and effort combination. All methods cost runs. Only the first two enter the primary contrast. An SDD run can involve several agent calls. Costs exclude dollar prices, prior revisions and retries. Enter the amount available for this new revision. The optional reserve is applied to both caps, rounding remaining capacity down.

For every allowed profile count and k from the selected minimum through the plan's maximum, the search computes the largest integer q allowed by both caps and the optional question limit. New plans retain the chosen pilot scope and repeat count. Plans without a scope keep the earlier minimum of four repeats per cell. The optimizer requires at least 20 questions and keeps all selected questions. Declared family duplicates block recommendations. Independence of other questions remains a study design assumption.

With the example budgets and no reserve, two profiles give the following alternatives.

| Main repeats | Questions | Pilot runs | Main runs | Jev requests |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 87 | 1,392 | 348 | 4,176 |
| 2 | 75 | 1,200 | 600 | 4,200 |
| 3 | 64 | 1,024 | 768 | 4,096 |
| 4 | 56 | 896 | 896 | 4,032 |

For the first row, one more question costs 20 runs and 48 judge requests. Only 24 judge requests remain. Choose four or more main repeats when four-run consistency is an endpoint. One main attempt supports a comparison across questions but cannot measure within-question consistency.

## Ranking

By default retain as many feasible profiles as possible, then optimize the question and repeat allocation. The alternative priority optimizes across profile counts down to the chosen minimum. The smallest supported count is one. An allocation with fewer profiles changes the population under study.

Before verified calibration, maximize q, then minimize total runs. This gives a capacity estimate. Each distinct task ID represents one family unless mapped otherwise. The wizard can price an over-budget draft but cannot use it to bypass the plan validator.

To estimate variance, a registered pilot must cover both methods for each task and profile and pass the [evidence and calibration checks](design.md), including decisions on every question, at least nine independent questions, at least four repeats and positive within-cell variation per profile. A pending or flagged pilot can block recommendations. The budget API never accepts pilot measurements from the browser or main-study outcomes. The example and draft paths have no empirical input.

After approval, use the existing between-question and within-question variance estimates B and W. The ranking minimizes the largest projected standard error sqrt((B + W/k)/q) over all originally selected profiles, avoiding selection based on observed model performance. Ties favor more questions and then fewer runs. Estimates assume future questions are representative and the pilot is stable. For SDD the error is for total seconds alone. If feasible at a given profile count, keep enough questions for both unchanged-quality checks before minimizing that error.

## V3 checks and limits

The final [V3 decision engine](reliability.md) is unchanged. No allocation guarantees a verdict or the target power. The older paired t planning screen estimates power under its separate model. The new screen uses the same family error budget as V3, dividing alpha by m for success and by 3m for SDD.

For a binary success margin, the optimizer reports an optimistic threshold for the **observed** percentage-point gain. It searches integer net successes on the q × k grid. For a fixed total, spreading net successes as evenly as possible maximizes each mixture product by concavity of its log factors. This also minimizes the maximum question effect removed by the V3 sensitivity check. After deleting a maximum, the balanced remainder is at least as favorable as any other allocation of that total. A passing remainder implies the full sample passes because the removed maximum exceeds the tested margin. The optimizer evaluates the V3 mixture at that margin with a small conservative numerical buffer, using the single-pair fractions only when k is one. It excludes allocations that cannot clear the margin even with all wins. Actual heterogeneous data may require larger gains.

SDD keeps the two quality tolerances separate from the time threshold. The displayed quality floor assumes identical results on every question, including the deletion check. A zero tolerance cannot establish strict safety at zero observed difference. An independently documented runtime bound enables the bounded-time feasibility check without deletion. Otherwise the page displays the existing rare-delay adjustment. Missing margins are flagged. These checks cover selected necessary conditions only. A prospective analysis still requires complete sealed observations and the final V3 decision rules.

## Verification

Run `python -m pytest -q tests/test_budget.py` with the development and design extras installed. Tests independently enumerate integer budgets, check the two adjacent net-success counts against actual V3 verdicts, exercise both SDD safety and time constraints, and check that previews leave studies untouched.
