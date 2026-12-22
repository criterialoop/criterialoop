# CriteriaLoop Studio

Studio is a Turkish, local, single-user front end for the [weekly workflow](research.md).
It serves bundled assets without a CDN or hosted database. The core CLI runs each action
in its own project directory. Select a dedicated workspace outside the checkout.

```sh
uv sync --locked --extra design --extra dev
.venv/bin/criterialoop studio --workspace "$HOME/eval-studies" --open
```

The default address is `http://127.0.0.1:8765/`. Use `--port 0` to select a free port.
Keep the process running while working. The server reconstructs progress from local files
on restart. The latest job message is session-only. Use one instance per workspace and
avoid simultaneous CLI jobs or edits in the same project.

## Browser Studio

[criterialoop.github.io](https://criterialoop.github.io/) serves the same Studio
HTML, CSS and JavaScript and runs the Python engine in a WebAssembly worker.
Plans, case drafts, the budget planner, simulation reports and file backups work
in the browser; the workspace is stored in that browser's IndexedDB. No local
installation is needed for those operations. Firefox, Chromium and Safari versions
with WebAssembly, IndexedDB and Web Locks are required. First use downloads the
runtime and the budget planner lazily downloads the numerical libraries.

To continue with Docker verification, provider access and real runs, download a
Studio backup in **Ayarlar**, start the local Studio as above, and restore the file.
Imported cases require local verification before being included in a study. The
browser cannot launch the CLI, run Docker or access provider credentials. If you
have drafts from the earlier web planner, use **Önceki tarayıcı taslakları** in
**Ayarlar** to import them. The original browser records are preserved.

The public site is built from this repository by `scripts/build_studio_web.py`.
The separate GitHub Pages repository runs the build and deploys the generated
artifact automatically. The source revision of a deployment is available at
`/source-revision.txt` on the public site. The Python runtime and packages are
versioned and verified at build time and served from the same site.

## Eight steps in Studio

1. **Araştırma konusu** — Choose a template and describe the research question and success criterion.
2. **Vakalar** — Choose a package and select tasks, including verified cases from the case bank.
3. **Araştırma koşuları ve planı** — Set methods, repetitions, thresholds and limits.
4. **Modeller ve hakem** — Add agents when ready. Local checks are the default. Select Jev scoring and human review independently. See [requirement scoring](research.md) for the weights and gate rules.
5. **Pilot** — Review the [pilot scope](research.md#pilot-scope) and method assignments selected in step 3. Create the project, review cost and quota settings, run local checks and freeze. Confirm account access and pricing. Studio checks local CLI and volume registration. Jev calibration (if enabled), pilot runs and evidence collection stay here.
6. **Kalibrasyon** — Check the pilot report and record a reasoned decision for each case, including when Jev is off.
7. **Ana koşu** — Freeze the approved plan and authorize execution separately.
8. **Değerlendirme, rapor ve nihai sonuç** — Evaluate the main runs, generate reports and open the final analysis.

Use **Geri** to edit earlier choices and **Taslağı kaydet** to keep a local snapshot.
Resume under **Taslaklar**. Incomplete drafts cannot run. After creation, use **Yeni taslak**
for changes. **Araçlar ve kayıtlar** contains the planner, providers, costs and evidence.
Before the pilot freeze, supply usage and price estimates for metered agents and any
enabled Jev requests. Subscription mode still requires checking account access and
available credits. An estimate is not a spending cap or authorization.

## Local history and file backups

**Geçmiş** shows drafts, local revisions and the next action. Use **Ayarlar → Yedeği indir**
to download a private JSON file (up to 32 MiB). It includes the current workspace's
wizard drafts, case definitions, plans, prompts, configured pricing and limits,
allocation drafts, decision notes, run counts and Markdown reports. External studies,
archive libraries, custom package directories, provider credentials, raw logs,
run evidence and verification receipts stay on the original device. Free text is
screened for recognizable secrets and local paths. The file is not encrypted.

Select **Yedekten geri yükle** and review the counts before confirming. Studio checks
the format, manifest and checksum, skips identical records and offers a separate copy
for conflicting content. Cancel to leave the workspace alone. The checksum detects
changes but does not identify who wrote the file.

Open imported drafts in **Geçmiş**. Reverify imported cases locally in **Vaka bankası**
and reconnect any custom task packages before using them. Restored studies are
read-only history. Use **Yeni taslak aç** to prepare a separate version with fresh
evidence, local settings and approvals. Only the original workspace can resume an
existing run. Anyone with access to that workspace can read its history. Keep the
backup elsewhere before deleting the folder or changing devices.

## Create a revision from an allocation

Use **Koşu bütçesi** on a registered study. Choose the suggested allocation or
an eligible alternative, save an incomplete design locally, then select actual
cases and record design rationales. See [the transfer guide](budget.md#transfer-a-registered-option-to-a-research-design).
The current study, run evidence and approvals stay separate.

## Model profiles

Select a provider and model in the editor, or enter a custom model ID. Open **Sağlayıcılar** to inspect the image, CLI versions, Docker volume registration, pilot observations and price gaps. Account access remains unverified. See [provider setup and limits](providers.md) before using the experimental Gemini CLI adapter.

## Cost controls

Before freeze, open **Maliyet** to review [model and Jev prices, projected usage
and optional spending controls](costs.md). Saving a scenario changes the pinned
inputs. Rerun offline smoke. No charge or approval is issued by saving.

## Reliability

Select **Güvenilirlik** on a study. Check the required thresholds before the pilot.
Use **Yapay örnekler** to explore synthetic outcomes. After reporting, select a
model profile and expand **Hesabı incele** to inspect each interval and threshold.
See [the analysis guide](reliability.md) for assumptions and export paths.

## Simulation checks

Open **Simülasyonlar** for [V3 validation](validation.md). Choose **Arşiv** for earlier synthetic scenarios. The [simulation guide](simulation.md) explains the known effects, assumptions and engine fingerprints.

## Inputs

History starts empty. The project list is scoped to the selected workspace
and explicitly registered studies. Archive reports are shown only when supplied
through a local library. Use synthetic fixtures in contributions. Never commit
the library file, local absolute paths or private evidence.

- `--workspace` is the directory for new versions. Direct children with `specs/plan.yaml` appear on restart.
- Repeat `--study /path/to/project` for existing, trusted wizard projects outside the workspace. These are writable. Legacy plugins in `experiment.py` require the CLI.
- **Vaka bankası** creates versioned cases directly in Studio. See [authoring cases](casebank.md).
- Repeat `--package /path/to/cases` for trusted custom task packages. Use distinct directory names. Each contains subdirectories matching the [weekly task format](research.md). Review the fixtures and private tests when editing prompts. A prompt change cannot regenerate them.
- `--library /path/to/library.json` adds read-only archives. Each entry contains a title, absolute repository directory with RAPOR.md and/or REPORT.md, and optionally the JSON array from replay-calibration. Use null if unavailable. These records cannot authorize runs.

```json
[
  ["Earlier study", "/absolute/path/to/week-one", null],
  ["Another study", "/absolute/path/to/week-two", "/absolute/path/to/replay.json"]
]
```

## Running a study

1. Select **Yeni araştırma**. Choose a template, select profiles, verify question families, outcomes, arms, repeats and limits. Saving creates a new directory. For changes select **Yeni taslak**. Review the generated protocol.
2. Prepare the local Docker image, provider CLI access, authentication volumes and, only when requested, Jev credentials as for the CLI. Never put credentials in research prompts. Studio does not configure credentials or provision accounts.
3. Run **Yerel doğrulamayı başlat** and inspect the outcome. Freeze a version. The first attempt and remaining attempts need separate confirmation. Jev is off by default. Enabling it adds separately confirmed anchor checks and blind evaluation. In step 4, **İşlevsel SDD pilotunu Jev kalibrasyonundan önce ölç** lets a new SDD plan display its [local results](research.md#functional-sdd-pilot) after grading and tracing in step 5. Final scoring waits for successful Jev calibration. The confirmation number covers planned volume for that action. The CLI may reuse cached responses. Retries, subscriptions and actual charges need independent tracking.
4. Run grading and trace analysis. Complete any [selected qualitative review](research.md#evaluation-method). Generate reports, then check calibration. Review the evidence and the [design projection](design.md). Record an attributed decision on each task. Apply task or repetition changes in a new revision with a fresh pilot. A cleared approval gate does not establish adequate power.
5. Freeze and run the main study. Each stage requires a separate action. **Raporlar** exposes the phase-specific Markdown, CSV and JSON files. Studio copies both language reports alongside the original dataset for each phase. Report receipts check the output files and compare the dataset to sealed run scores. Root summaries reflect the last CLI report. No publication takes place.

The planner is a scenario explorer. Its synthetic tab uses sample limits of 1,800 runs and
4,200 judge requests. Neither limit is read from provider accounts. Plan limits validate
the matrix size. They cannot enforce a monetary ceiling.

## Operating boundaries

Use only trusted local projects and the built-in loopback binding. The interface uses a host check,
same-origin POST, per-process token, fixed command arguments and a single job slot. Anyone with
access to the local user account can control the server. Do not expose the port through a proxy.
Keep task packages, account settings, raw evidence and local library paths private.
The browser sees study metadata and requested report files. Live actions send prompts or blinded
solutions to the configured services. A local user with write access can rewrite checksums.
No result should be treated as a signed attestation. Historical reports are presented as supplied.

Help for a blocked workflow is in the CLI runbook. Inspect the original evidence before retrying.
Changes to the pinned core, Docker image or frozen inputs may require restoring the matching
version or starting a new study. Optional visual-only human adjudication in custom task packages
still uses the separate CLI review utility.

## Supplementary review

Open **Araçlar ve kayıtlar → Ek hakem** to select several human or external AI
review modes in a single private package. See the [offline review guide](review-pack.md).
Supplementary decisions do not affect frozen scores.

## Tests and licensing

Run `.venv/bin/python -m pytest tests/test_studio.py tests/test_studio_backup.py`. The loopback test requires local socket access.
For the Docker-backed SDD integration use `EVALCORE_DOCKER_SMOKE=1` and run `tests/test_research.py`.
These checks use fixtures and do not require live provider calls.

The [project MIT license](../LICENSE) covers the original core, Studio,
and supplementary review software. Keep the existing
[Studio notice](../LICENSE-STUDIO) with the original Studio components.
Weekly study materials and third-party dependencies have separate terms.

## Terminal commands

For pilot and main runs, retries, Jev calibration, judging and the pilot calibration
report, select **Terminal komutunu al**. Review the volume and account restrictions.
Bash is the default. Select **tmux kullan** for a named tmux session. Copy one
command into a terminal on the same machine and run it once. A detached session
can be reattached with `tmux attach -t SESSION`. Studio never starts these commands.
The first run uses `--limit 1`. Resume, quota waiting and subscription safeguards
follow the current study settings. Disable extra usage in the provider account
when using subscription-only mode. Jev requests have separate costs.

After the command exits, select **Tamamlandı · Kayıtları oku**. If the dialog has
closed, use **Tamamlandı · Son kaydı oku** on the study. Studio checks the local
exit record, frozen study and evidence files. It displays a summary and keeps
raw sessions private. A missing record, error or quota pause does not confirm
success. Obtain a fresh command after the study state changes. Local validation,
freeze, grading, trace analysis and reporting remain available in Studio.
