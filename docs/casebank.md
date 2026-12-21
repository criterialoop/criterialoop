# Authoring cases in Studio

Run [Studio](studio.md) and open **Vaka bankası**. The supported editor format is a Python 3.12 standard-library program in main.py. Each invocation consumes one JSON value on stdin and prints compact ASCII-escaped JSON followed by a newline. External multi-file task packages can still use the CLI workflow.

## Prepare a reproducible case

1. Start from **Yeni vaka**, a lead, or an example. The two examples adapt a [CPython date parsing issue](https://github.com/python/cpython/issues/152204) and a [pandas deduplication issue](https://github.com/pandas-dev/pandas/issues/34551). The 15 source candidates in the local list are leads for human review. Studio never fetches a source URL automatically.
2. Record the incident, adaptation, source URLs, dates and evidence notes. Assign a shared family to variants of one incident. Select one independent variant per study. Family and normalized URL overlaps block reuse within a bank plan.
3. Write the request in Turkish, English or both. For SDD supply the delayed request in each selected language. Keep the initial prompt free of future requirements. Review semantic equivalence manually. The language-specific package also selects SDD planning, implementation and follow-up instructions. The judge rubric, model tools, custom instructions and program text retain their authored languages.
4. Set an incomplete starter. Supply at least one public example plus separate initial hidden tests for all three gates. The editor uses critical tests. Include a change test for SDD. The exporter adds the change_ prefix. JSON inputs must be unique. Only public examples are copied to starter/examples.json.
5. Write two distinct correct programs and two incorrect ones. Select the private test that should catch each incorrect program. Leave criteria empty for a purely local case. Group checks by requirement before seeing results. Use the criterion ID for checks of a Jev behavior. An empty requirement uses the test ID. Reserve `-` for mandatory checks combining several behaviors. Read the [scoring rules](research.md) before assigning IDs. Jev control examples use expected decisions across four anchors. Each overlay defaults to the corresponding program and can be separately edited. Correct anchors pass every criterion. Every criterion should flag at least one bad example, and both bad examples need coverage.
6. Save and select **Docker’da doğrula**. This uses a local evalcore-base:latest image ID and fixed python3 main.py arguments. One input at a time enters a disposable, network-disabled grading container. Expected outputs remain outside. A crash cannot count as the intended incorrect output. This checks example behavior. It does not validate Jev agreement, source truth, translation quality, independence of solutions or statistical power.
7. Select **Türkçe kullan** or **İngilizce kullan**. The wizard can add more compatible verified cases. Select the same language in every arm. Review the study and run the standard smoke check before live work. Confirm Jev calibration separately. For a predeclared [functional SDD pilot](research.md#functional-sdd-pilot), calibration can follow local measurement.

## Revisions and privacy

Studio keeps local versioned drafts and validation receipts in the private .casebank directory under the workspace. The directory contains sensitive fixtures. Keep it out of public shares and backups intended for distribution. Changes require a new version and fresh validation. Drafts with missing fields may be stored using a valid slug and title. Resolve an edit conflict by opening the newest revision or assigning a new slug.

Generated studies carry a snapshot of the selected language, starter, tests, references, expected labels and source provenance. The root SOURCES.md records provenance, and the task directory includes a digest of the authored version. The agent receives the selected prompt, starter files and planned intervention only. A blinded judge receives the submitted artifact and the authored rubric. Protect the project directory until the research is complete. Checksums detect accidental drift and cannot authenticate a writer with full filesystem access.

Run `.venv/bin/python -m pytest tests/test_casebank.py` for portable checks. Set `EVALCORE_DOCKER_SMOKE=1` to include the networkless integration test.

## Quality examples for a separate functional pilot

Keep two correct functional references and two independently faulty programs.
The latter must still fail the designated tests. Supply separate code in the
last two Jev example fields. All four Jev examples must now pass the functional
checks. Change only the quality property under review between paired examples.
Freeze the labels before seeing pilot outputs. Local execution verifies behavior
but cannot certify a subjective quality label.
