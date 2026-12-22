# Verified runs and offline grading

Use a new study ID for runs on this branch. Historical studies remain readable
through the [offline auditor](archive-audit.md). Do not generate new seals over
historical evidence, mix attempts across versions, or edit the old reports.

## Boundaries

1. Freeze the matrix, weekly source and inputs, packaged core source, and
   Docker image ID. Hidden fixtures under task directories are included. Keep
   real credentials outside the project inputs. Study code, adapters, Docker
   images, reference overlays and the host are trusted research inputs.
2. A short-lived helper reads the provider credential from a read-only volume.
   The CLI gets that credential through stdin and an ephemeral config directory.
   Model execution has no auth-volume mount and cannot sync changes back.
   Reauthenticate separately if credentials expire. The CLI and its native
   tools still share a user inside the container. A live credential can be read
   there. This is not a secret broker. Use restricted research accounts.
3. Each agent step keeps its native toolchain and normal network profile.
   The root filesystem is read-only with temporary storage. Resource limits
   are two CPUs, 4 GiB and 512 processes. The writable workspace contains
   the starter and intervention. Hook scratch space is separate from host
   stdout, stderr and session files. Hook data remains candidate-visible and
   is supplementary evidence. Handoffs retain the protocol's intentional
   session or workspace continuity. Unsupported links or special files in a
   submitted tree stop collection.
4. The scheduler selects a unique attempt and inventories the capture,
   deliverables and final workspace using SHA-256. Grading, tracing, judging,
   resume and publication check the selected evidence. Derived records have
   separate digest files. The score depends on the evaluation records and the
   judge result depends on the raw question and answer files. Checksums detect
   drift. A party able to rewrite both files and digests can replace them.
   Retain an independent archival copy for external verification.
5. A blind request with known identity hints or truncation markers requires
   review. An oversized request stops instead of silently discarding evidence.
   Changed inputs cannot reuse old answers. Resolve an unsafe package in a
   new version and preserve the original. No text pattern scan proves anonymity.

## Choosing a grader

For private behavioral checks create `tasks/<id>/grader/cases.json`. Each
case runs the public command in a fresh, offline, unprivileged container.
Only the candidate tree is mounted read-only and copied to disposable storage.
The controller streams one input, checks exit status and compares stdout to
the expected text, including its final newline. It retains the case list and
expected answers outside the container. Example for a line-oriented command:

```json
{
  "command": ["python3", "main.py"],
  "cases": [
    {"id":"basic","gate":"G1_CONTRACT_BUILD","dimension":"correctness_completeness","stdin":"ready\n","stdout":"READY\n"},
    {"id":"edge","gate":"G2_CRITICAL_CORRECTNESS","dimension":"robustness_edge_cases","stdin":"a b\n","stdout":"A B\n"},
    {"id":"reject","gate":"G3_CRITICAL_SAFETY_RULES","dimension":"solution_performance_security","stdin":"invalid\n","stdout":"REJECTED\n"}
  ]
}
```

This example shows the transport contract only. Choose assertions that actually
test the requirements. For wizard plans, follow the [local scoring and human review rules](research.md#evaluation-method). Legacy standalone rubrics require evidence for every weighted dimension. Use distinct IDs and at least one critical check for every
gate. Noncritical checks can set `critical` to false. Match the behavior against
gold and intentionally wrong references with `criterialoop verify-tasks`.

If cases.json is absent the compatibility path runs a weekly Python grade.py
and submitted code together in an offline container. It stages grade.py,
schemas, starter, the selected session, workspace and deliverables. The
candidate can inspect or interfere with an in-process grader. Migrate private
or adversarial evaluations to separate cases. Existing reference-only Python
self-tests still execute trusted researcher fixtures locally. Never use
candidate submissions as reference fixtures. The TDD contradiction detector
covers the known linked Bash test/write pattern and stops scoring for review.
It cannot certify arbitrary event sequences.

## Interpreting results

- Infrastructure failures are retained in manifests and exclusions.json.
  Timeouts and exhausted budgets count as unsuccessful observations. Missing
  evidence or unresolved grading prevents final report generation.
- An exact consistency numerator requires k successful observations in a
  complete planned cell. An incomplete cell contributes to neither numerator
  nor denominator. The commercial cost of failed attempts is not inferred.
  A single pass-to-k report requires uniform planned k.
- Calibration checks split task, condition, provider, model, effort and
  execution mode. Warnings about floors, ceilings, constant scores or missing
  observations withhold automatic acceptance. The checks do not establish
  statistical power, authorize a main run or redesign tasks.
- Use the current CLI for new runs. Weekly scripts that bypass these commands
  and read or rewrite raw scorecards directly bypass the protections.

## Reproduce checks

After installing development dependencies, run the portable tests with
`uv run --no-sync python -m pytest -q`. See the [archive guide](archive-audit.md)
for read-only validation of local records. The opt-in Docker
tests use an already built evalcore-base:latest, local fake credentials,
synthetic commands and simulated judge responses. They make no provider calls.

```sh
EVALCORE_DOCKER_SMOKE=1 uv run --no-sync python -m pytest -q tests/test_live_integrity.py
```
