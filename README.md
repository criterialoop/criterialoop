# `agent-eval-core` (`v0.1.0`)

Reproducible, AERA/APA/NCME & ETS-aligned experimental benchmark harness for AI agent research series (Skills, Rules/Context/Memory, Hooks, MCP, AI Testing, AI Code Review).

## Key Guarantees

- **Strict Per-Run Isolation:** Zero-state Docker container + ephemeral `HOME` + ephemeral config dir; zero cross-run session or state leakage.
- **2-Layer Docker Image:** Lean `evalcore-base:latest` (`node:22-bookworm-slim`, Python 3, `git`, `ripgrep`, `jq`, `pytest`, `claude-code`, `codex`) with per-experiment `FROM evalcore-base:latest` extensions.
- **5 Pluggable Interfaces:** `AgentAdapter`, `ConditionInjector`, `SessionExecutor`, `ProbeAnalyzer`, `ProviderScheduler`.
- **Hardened Evaluation:** `freeze.lock.json` SHA-256 lock, Stage 0 calibration gate, G1/G2/G3 conjunctive gates + 0–10 Product/Process scoring, 2-pass blind Jev (`jev-1.14.0`, 76k char budget + 25% retry + `jev_prob`), anchor overlay diffs, visual-only blind review UI, bilingual `RAPOR.md`/`REPORT.md` + HTML reports.

## Quick Start

```bash
uv sync --extra dev
uv run evalcore init-experiment my-week-experiment
```

## License

The original EvalCore source code, tests, and accompanying software documentation
are available under the [MIT License](LICENSE). Third-party tools,
dependencies, and external study materials retain their own terms. Research
reports and datasets carry their own license notices.
