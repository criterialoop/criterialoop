# <img src="docs/mark.svg" alt="" width="36"> CriteriaLoop

Open-source experiments for AI coding agents. Compare workflows, check the evidence and report uncertainty.

[Roadmap](ROADMAP.md) · [Release notes](CHANGELOG.md) · [Studio](docs/studio.md) · [Migration](docs/migration.md)

## Execution and evaluation

- **Per-run isolation** uses a fresh container with ephemeral HOME, an isolated workspace and host-captured session output. See [trust boundaries and grading](docs/verified-runs.md).
- **2-Layer Docker Image:** Lean `evalcore-base:latest` (`node:22-bookworm-slim`, Python 3, `git`, `ripgrep`, `jq`, `pytest`, `claude-code`, `codex`, `gemini`) with per-experiment `FROM evalcore-base:latest` extensions.
- [Model profiles and offline checks](docs/providers.md) cover Claude Code, Codex and experimental Gemini CLI. Verify local setup, effort choices and price gaps before running.
- **5 Pluggable Interfaces:** `AgentAdapter`, `ConditionInjector`, `SessionExecutor`, `ProbeAnalyzer`, `ProviderScheduler`.
- **Hardened Evaluation:** `freeze.lock.json` SHA-256 lock, Stage 0 calibration gate, G1/G2/G3 conjunctive gates + 0–10 Product/Process scoring, local scoring, optional qualitative human review with opt-in two-pass Jev advice, bilingual `RAPOR.md`/`REPORT.md` + HTML reports.

## Quick Start

Use Python 3.12+ and uv. From the repository root, build a wheel from this checkout
and use it in a new study. Choose an empty study directory.

```bash
uv sync --locked --extra dev
study="$HOME/eval-studies/my-week-experiment"
mkdir -p "$HOME/eval-studies"
.venv/bin/criterialoop init-experiment my-week-experiment --dir "$study"
uv build --wheel --out-dir "$study/vendor"
cd "$study"
uv add ./vendor/criterialoop-0.3.0-py3-none-any.whl
uv run criterialoop validate --strict-tasks
uv run criterialoop plan --study calibration-v1
```

These commands validate the example and print its plan without contacting a model.
The study uses uv in non-package mode. The wheel is local and ignored by Git.
For a shared study, document how to rebuild it from the exact engine commit or
pass a pinned PEP 508 Git dependency with `--core-dep` when creating the study.
Keep credentials and personal paths out of dependency URLs. Run the remaining
engine commands from the CriteriaLoop repository root.

## Research studio

[Open Studio in your browser](https://criterialoop.github.io/) for design, cases, planning and simulations. Download a backup and restore it in the local Studio to run real experiments.

Run `uv sync --locked --extra design` and then
`.venv/bin/criterialoop studio --workspace "$HOME/eval-studies" --open` to start the local
Turkish interface. Create a version, inspect the pilot and approve each live step
from the same workspace. [Studio setup and safeguards](docs/studio.md) covers
read-only archives, custom task packages and the [project MIT license](LICENSE).

Use **Vaka bankası** to draft bilingual cases, keep source notes, edit public
examples and hidden tests, and verify reference and judge fixtures offline.
See [case authoring](docs/casebank.md) for languages, privacy and supported tasks.

## Research wizard

New research plans use local tests and a human pilot decision. Jev is off by default. [Choose an evaluation method](docs/research.md#evaluation-method) before freezing.

From a private directory outside this checkout, run `criterialoop research-wizard --plan week.yaml` to draft an SDD pilot. Choose
`--template verifier` for the public example verifier. Use a fresh destination
with `--batch --dest ./week-v1` to build the weekly package from the saved plan.
[Research workflow](docs/research.md) covers two-session measurements, offline
smoke tests, revision decisions and the main-study approval requirement.

## Research design

Install with `uv sync --extra dev --extra design`. From a generated weekly project,
run `criterialoop research-design --html design.html --with-example` for an offline
planner with a separate synthetic example. Before calibration it shows workload.
After a verified pilot it can recommend independent task and repetition counts.
Read [design assumptions and limits](docs/design.md) before choosing a main study.

## Main-study reliability

Open **Güvenilirlik** to check thresholds and inspect paired differences,
uncertainty, quality limits and individual question influence. Recompute a
completed main analysis with `criterialoop research-reliability --json`.
See [decision rules and assumptions](docs/reliability.md).

## Run and judge budgets

Use **Koşu bütçesi** in Studio to compare profile counts, independent questions
and repetitions under both caps before creating a new revision. See the
[allocation guide](docs/budget.md) for calibration, V3 checks and limits.
On a registered study, transfer an eligible row to an editable design, select
profiles and cases, then confirm a new revision with documented decisions.

Open **Maliyet** on a registered study to estimate model and Jev costs, inspect
partial totals and optionally set a [USD dispatch limit](docs/costs.md) before
freezing. One running agent step may exceed its hold. Billing remains separate.

## V3 validation

Open **Simülasyonlar** in Studio to compare V2 and V3 on 16,000 prospective
synthetic experiments and the earlier 60,000. See the [validation guide](docs/validation.md)
for the paired results, optional time bound, limitations and replay procedure.

## Personal workspaces

Studio reads your local projects and any read-only archives you explicitly
register with `--library`. A fresh workspace has no run history. Keep studies,
case banks, credentials and backups outside the checkout. See the
[workspace guide](docs/studio.md#inputs) and [contributor notes](docs/HANDOFF.md).

## Historical simulation checks

Open **Simülasyonlar → Arşiv** to compare V1 and V2 on the same 60,000 experiments across 20
synthetic populations and two seeds. [Reproduction and limitations](docs/simulation.md)
include false decisions, withheld decisions and the independent calculation.

## Pilot calibration

Use `criterialoop check-calibration --study calibration-v1 --format markdown` for a
masked review with evidence and proposed task revisions. The JSON view retains
technical identifiers. See [calibration decisions and archive replay](docs/calibration/README.md)
for policy settings, fixture checks and a reproducible offline example.

## Offline regression checks

Run `uv run pytest` with the development dependencies installed. The portable
suite uses synthetic records. See [Archive auditing](docs/archive-audit.md)
for the read-only command, input layout, and interpretation of findings.

## License

The original EvalCore source code, tests, and accompanying software documentation
are available under the [MIT License](LICENSE). The [Studio notice](LICENSE-STUDIO)
is preserved for the original Studio components. Third-party tools,
dependencies, and external study materials retain their own terms. Research
reports and datasets carry their own license notices.
