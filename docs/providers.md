# Model profiles and offline provider checks

In **Yeni araştırma** or **Yeni sürüm**, select an adapter, catalog ID and requested effort. **Özel kimlik gir** accepts other IDs on that adapter. Keep provider, ID and effort together when interpreting results. Equal effort labels across models do not establish equal resources. The study uses the full task × arm × profile × repetition matrix. Pilot results never select the participating models.

Open **Sağlayıcılar** on the saved revision or run `criterialoop research-providers` in its study directory. The command prints a JSON inventory. An exit code of zero means the inventory was collected. Check the fields before proceeding.

- The check queries the local Docker daemon. It inspects the existing image, checks CLI paths and npm metadata in network-disabled containers, and checks the registration of the named volume without mounting it. It does not invoke a provider CLI, log in, pull an image, read key contents or send a prompt. Use trusted local images and a local Docker daemon.
- A registered volume may be empty or contain expired credentials. The inventory cannot verify quota, applied effort or current entitlements. A matching observation counts only a sealed, completed pilot run for this revision and requested profile with exactly the requested model ID in the run record. An absent model observation contributes zero. These counts describe past records only.
- Missing token prices, incomplete usage assumptions and Jev prices are reported separately. Zero is a valid explicit price. Review the four disjoint rates per model and optional USD cap in [Maliyet](costs.md). Never reuse the same ID across providers within a revision. Pricing keys are exact model IDs.
- Studio and the research wizard reject known provider and effort mismatches. Offline smoke checks installed CLI executables before grading references and records discoverable versions in the smoke receipt and freeze lock. Smoke requires no credentials. A custom ID can still be rejected at runtime. A paid step always needs separate Studio confirmation. Keep old evidence with the core version and image that created it.

## Python shells and trace analysis

Offline smoke runs Bash in both normal (`-c`) and login (`-lc`) modes with networking disabled. In each shell both `python` and `python3` must resolve under `/opt/evalcore-py/bin` with `sys.prefix` equal to `/opt/evalcore-py`. The base image installs a login profile. Agent runs and smoke also mount the same core-owned script read-only, so existing local images with the virtual environment can use it. The freeze includes the script digest. Keep the original core and image for frozen studies.

The analyzer reads captured commands and results without executing them. It reports missing Python commands as sandbox errors, including diagnostics masked by a successful final command. `TraceSummary.extra["shell_checks"]` contains counts by check type in `successful`, counts of `missing_python` and `masked_errors` per tool call, and a `sample_after_last_edit` flag. A single call can contribute to both error counts but produces one error event. A successful example run of `main.py` alone gives no self-verification credit. Tests, recognized validation tools, compilation and Python checks containing assertions can count when the command result supports success. Treat these as behavioral indicators. Static inspection cannot establish branch coverage or correctness.

## Catalog and provenance

The offline catalog in `profiles.py` is a curated subset. It does not synchronize with account tooling or prices. Review the [Claude Code effort table](https://code.claude.com/docs/en/model-config#choose-an-effort-level), OpenAI model cards for [GPT-6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol), [GPT-5.5](https://developers.openai.com/api/docs/models/gpt-5.5), [GPT-5.4](https://developers.openai.com/api/docs/models/gpt-5.4) and [GPT-5.3 Codex](https://developers.openai.com/api/docs/models/gpt-5.3-codex), and the [Gemini model list](https://ai.google.dev/gemini-api/docs/models). CLI releases, model lifecycles, local effort caps and subscriptions may narrow these choices.

## Experimental Gemini CLI

New base builds include Gemini CLI 0.74.1. Preserve any image used by a frozen run. To build a separate tag and select it only for wizard studies containing Gemini, set the following environment in both the Studio and CLI shells.

```sh
criterialoop docker-build-base --tag evalcore-base:gemini-0.74.1 --gemini-version 0.74.1
export EVALCORE_GEMINI_IMAGE=evalcore-base:gemini-0.74.1
```

The general `EVALCORE_DOCKER_IMAGE` override takes precedence. All arms and providers in a mixed study run on the same resolved image. Restart Studio with the same environment after stopping it. Confirm the image ID and CLI versions again before smoke. Never change the image between pilot and main.

- The Gemini adapter accepts explicit `gemini-*` IDs with effort `default`. It sends no effort override. It supports the wizard's prompt, verifier-file and two-session SDD paths. Custom hooks, MCP and system prompt injections are unsupported. Use only trusted tasks. The CLI trusts the isolated workspace and auto-approves tools there. Workspace .env and .gemini entries are rejected at step start.
- Authentication uses a dedicated API key. When authorized, the interactive `criterialoop docker-login --provider gemini` command inside a study prompts in a network-disabled Docker terminal and replaces the key in the named volume `evalcore-gemini-auth`. Use a dedicated restricted key with provider-side spending controls. Keep it out of prompts, project files, browser forms and shell arguments. The agent container receives the key via stdin and the CLI environment. Shell environment redaction is enabled, but untrusted tools or workspace code could still access it. The Docker volume is never mounted in the agent container. Keep raw logs private.
- The adapter parses [headless events](https://geminicli.com/docs/cli/headless/) and requires final per-model statistics to match the requested model. Missing, mixed or mismatched model evidence fails the step. Cached reads are subtracted from prompt tokens. Unallocated token differences or missing counts leave cost unknown. The optional spending guard then blocks the next dispatch. No Gemini prices are assumed.
- The optional test below uses the installed CLI with recorded synthetic responses, a dummy credential and networking disabled. It verifies smoke, frozen CLI identity, SDD resume, fresh change session and token accounting. This does not exercise real authentication, live tool reliability or real billing.

```sh
EVALCORE_GEMINI_SMOKE_IMAGE=evalcore-base:gemini-0.74.1 python -m pytest -q tests/test_providers.py
```
