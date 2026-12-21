# `agent-eval-core` (`v0.1.0`)

Reproducible, AERA/APA/NCME & ETS-aligned experimental benchmark harness for AI agent research series (Skills, Rules/Context/Memory, Hooks, MCP, AI Testing, AI Code Review).

## Key Guarantees

- **Strict Per-Run Isolation:** Zero-state Docker container + ephemeral `HOME` + ephemeral config dir; zero cross-run session or state leakage.
- **2-Layer Docker Image:** Lean `evalcore-base:latest` (`node:22-bookworm-slim`, Python 3, `git`, `ripgrep`, `jq`, `pytest`, `claude-code`, `codex`) with per-experiment `FROM evalcore-base:latest` extensions.
- **5 Pluggable Interfaces:** `AgentAdapter`, `ConditionInjector`, `SessionExecutor`, `ProbeAnalyzer`, `ProviderScheduler`.
- **Hardened Evaluation:** `freeze.lock.json` SHA-256 lock, Stage 0 calibration gate, G1/G2/G3 conjunctive gates + 0–10 Product/Process scoring, 2-pass blind Jev (`jev-1.14.0`, 76k char budget + 25% retry + `jev_prob`), anchor overlay diffs, visual-only blind review UI, bilingual `RAPOR.md`/`REPORT.md` + HTML reports.

## Quick Start

Use Python 3.12+ and uv. From the repository root, build a wheel from this checkout
and use it in a new study. Choose an empty study directory.

```bash
uv sync --locked --extra dev
study="$HOME/eval-studies/my-week-experiment"
mkdir -p "$HOME/eval-studies"
.venv/bin/evalcore init-experiment my-week-experiment --dir "$study"
uv build --wheel --out-dir "$study/vendor"
cd "$study"
uv add ./vendor/agent_eval_core-0.1.0-py3-none-any.whl
uv run evalcore validate --strict-tasks
uv run evalcore plan --study calibration-v1
```

These commands validate the example and print its plan without contacting a model.
The study uses uv in non-package mode. The wheel is local and ignored by Git.
For a shared study, document how to rebuild it from the exact engine commit or
pass a pinned PEP 508 Git dependency with `--core-dep` when creating the study.
Keep credentials and personal paths out of dependency URLs. Run the remaining
engine commands from the EvalCore repository root.

## License

The original EvalCore source code, tests, and accompanying software documentation
are available under the [MIT License](LICENSE). Third-party tools,
dependencies, and external study materials retain their own terms. Research
reports and datasets carry their own license notices.
