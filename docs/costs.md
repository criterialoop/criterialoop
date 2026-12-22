# Estimating USD usage and controlling dispatch

Open a registered wizard study and choose **Maliyet**. A preview or JSON export makes no provider request, grants no approval and changes no study inputs. The separate **Koşu bütçesi** page compares possible designs. Prices here apply to the saved revision, including its pilot. Creating another revision starts a separate ledger and requires reviewing the settings again.

## Before smoke and freeze

1. Check the exact model IDs, the offline USD rates per million tokens and the unit of the Jev price. Enter verified prices for missing entries. The bundled list is an editable starting point. It does not sync with provider tariffs. Blank means unknown. An explicit zero means free.
2. For a preliminary estimate, enter the mean number of uncached input, cache creation, cache read and output tokens per agent step for each profile. Supply all four numbers or leave the entire profile blank. Use zero for a bucket known to be unused.
3. For optional enforcement enter a total USD limit and a positive amount to hold before **each agent step**. Choose a conservative hold. A retry reserve of 20% leaves 80% available to first attempts. Saving a limit requires complete prices. With metered Jev, also enter a positive input token estimate per request. Agent usage assumptions are optional. Leaving the limit blank disables enforcement.
4. Choose **Ayarları bu sürüme kaydet** to persist settings. Run offline smoke again before freezing. The saved scenario and revision hash live in `specs/spending.json`. Check the active limit on the workflow page. Approval for each paid phase remains separate.
5. Back up the local ledger in `artifacts/spending.sqlite3` alongside the study when idle. Never publish the ledger, credentials or raw runs. Saved settings are locked after freeze or first dispatch. A post-freeze scenario is a preview only.

## Model login and quota waits

In **Maliyet → Model oturumu ve kota** each revision has two independent switches. Both default to off for compatibility. Save before the offline smoke check and freeze. Budget transfers with saved settings retain the switches. A fresh wizard revision needs a new review.

- **Yalnızca abonelik oturumuyla çalıştır** restricts agent dispatch to recognizable Claude subscription and ChatGPT logins. The runner rejects API-key and unrecognized credentials before sending the agent prompt. This option is unavailable for Gemini. Turning it off retains the configured provider login. No option purchases credits or automatically changes login methods. Jev remains separately metered.
- **Kota dolunca otomatik bekle** enables `--auto-wait` for the first agent run, normal runs and retries. The CLI also honors the saved setting. Only the affected provider queue waits. Studio shows the local retry time. A rejected attempt stays in the attempt history and the same planned run restarts in a clean workspace. Partial work can consume quota. A restart needs a new launch and honors any remaining saved wait. A failed login needs attention.

For five-hour and weekly limits, the scheduler prefers a reported reset time or relative duration with a short margin. A recognized window without a usable time can incur a full window of waiting. An unclassified throttle defaults to 15 minutes. Keep the process running for automatic resumption. A spending stop still takes priority over retries.

A subscription login cannot enforce an account spending limit. Disable [Claude usage credits](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans) and check [ChatGPT personal credits and automatic reload](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-plus-and-pro-plans). Existing credits can be spent before the CLI receives a quota rejection. Studio asks for confirmation of the account settings before subscription-only agent runs. CLI users must verify those account settings independently. The model API equivalent is still tracked for comparison.

## Jev pricing

With Jev off, its cost is zero and its price is optional. With Jev on, choose one price in **Maliyet**. A flat price applies to each dispatched request. For metered pricing enter USD per million input tokens and leave the flat price blank. The optional per-request token estimate drives projections and, with a limit enabled, the pre-dispatch hold. Include the state and questions. Without an estimate the Jev projection stays unknown. Each new response is priced separately from its reported `usage.input_tokens`, even without a limit. Missing or invalid counts and mismatched model IDs leave the metered charge unknown. The actual cost can exceed the hold.

A study can supply a metered default in `specs/pricing.yaml`. For example, check the [model tariff](https://docs.typesafe.ai/models) and [usage fields](https://docs.typesafe.ai/api/system-one) before applying this global endpoint example.

```yaml
judges:
  jev-1.14.0:
    input_per_mtok: 0.042
```

At 1,000 input tokens per request the example yields $0.006048 for 144 requests. This is a scenario. A numeric value directly under the model ID still means USD per request. Existing saved flat-price settings retain their ledger keys.

## What is counted

Per-step API equivalent equals the sum of each disjoint token count times its USD rate divided by one million. [Codex usage](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/protocol.rs) includes cached reads in input. Subtract these reads before billing the input bucket. Claude reports separate buckets. A missing required rate or missing usage leaves the amount unknown. Reports label partial sums and withhold cost per success for incomplete groups. Published run tables cover final scored attempts. The ledger also covers retries and Jev.

For SDD the direct method has two agent steps per run and the plan-first method has three. Other wizard methods use one. Multiply each method cost by questions and repetitions for that phase. Only when Jev is enabled, add eight Jev control requests per question and two Jev requests per planned run. Cached responses and dry runs cause no new charge. Forced passes count again. The estimate including reserve divides the central estimate by one minus the reserved fraction.

With Jev enabled, 2 questions × 2 profiles × 2 arms × 8 repetitions give 64 runs, 160 SDD agent steps and 144 Jev requests. At illustrative prices of $0.001 per step and $0.01 per Jev request the estimate is $1.60. A 20% reserve brings the target to $2.00. These numbers are synthetic.

After verified approval for every pilot question, Studio prices each complete pilot run and projects the observed mean, minimum and maximum separately by provider, model, effort and arm. The range describes scenarios, with no coverage guarantee. Incomplete groups fall back to labeled manual assumptions or remain unknown. Main outcomes never inform these projections. The plan estimate includes the pilot, so do not add recorded spending to it. Compare the main-only row with remaining headroom.

## Operating limits

- The ledger tracks a model API equivalent plus either metered or flat Jev pricing. It does not query invoices, subscription quotas, taxes, dynamic tiers or discounts. Optional subscription and invoice amounts are for comparison in the local JSON export only. No amount reported by a CLI is treated as a verified bill.
- With a cap enabled, CriteriaLoop serializes billable steps across providers in the same study. Each dispatch reserves funds before the provider CLI step or individual Jev request. Reservations and settlement are committed separately, with upward rounding to a billionth of a dollar. Ordinary calls must fit both the non-reserved allowance and the total balance. Repeating the same run step or Jev pass may use the reserve. The limit spans controls, pilot and main.
- The CLI can make multiple internal calls per step. A step already in flight can exceed the hold or total limit. CriteriaLoop blocks the next dispatch. Only a provider-side control can enforce a hard invoice limit. Ledger locking and writes are excluded from agent timing.
- A crash leaves the pending hold visible. Failed requests, missing telemetry and model mismatches can leave an unknown amount. With a cap, either condition blocks further dispatch, including after restart. Inspect provider records before continuing. Preserve evidence, restore a consistent backup if available or create a new revision with the remaining budget. Never clear entries to resume. CLI exit 78 signals a spending stop. An unavailable or inconsistent ledger can also prevent operation.
- The ledger starts with dispatches made by this version in wizard studies. It does not reconstruct legacy expenses. Existing archives and standalone non-wizard workflows are outside the spending guard. Local files are not a tamper-proof billing system.

Run `python -m pytest -q tests/test_costs.py` for offline examples and `EVALCORE_DOCKER_SMOKE=1 python -m pytest -q tests/test_research.py::test_sdd_offline_pipeline` for the isolated pilot and main fixture.
