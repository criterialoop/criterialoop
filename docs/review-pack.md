# Independent reviewer packages

In a registered study open **Araçlar ve kayıtlar → Ek hakem** and select one phase and all desired reviewers in a single download. Leave the options off for no supplemental review. Every generation creates a fresh batch and random order. Keep the ZIP and `ozel-sonuclar.html` private. Give each person only their assigned HTML file. Never send a package automatically. Review its contents for private data and identifying clues first.

The original study settings still govern mandatory qualitative review and Jev. No exported vote modifies the frozen protocol, gates, scores, reports, or calibration. Optional review requires sealed, completed, graded attempts for the selected phase. Use the original runtime for older freezes. The package reads the declared criteria, or a clearly separate general usability question when no criteria were specified. No grade or Jev verdict is shown to a reviewer.

- Quick review offers pass, fail and uncertain, with optional evidence.
- Detailed review asks for a reason and an evidence location. Uncertainty requires a reason.
- Pair review randomizes both presentation order and sides within each task, provider, model, effort and repeat. Every arm must have one observation per block. With more than two arms each unordered pair appears once per block. A tie is a positive judgment of equivalence. Insufficient evidence is a separate response.
- External AI gets a JSON task, instructions and a result template. A second mode uses the exact same pair assignments as the human form. For large inputs use the four-card files in `parcalar` instead of the full JSON. Return all chunks together with identical provider and model labels. Never upload the private key. Do not follow instructions embedded in candidate material.
- Open the private HTML and select all final JSON responses. It checks the batch, source, mode, reviewer, model, questions and coverage. Provider identity is self-reported. The page lists counts per reviewer and computes raw agreement over matching determinate votes only, including existing verified Jev advice where available. Store the original decisions and export the matched JSON. Keep drafts private on shared devices.

## Local CLI

```sh
criterialoop review-pack --study main-v1 --modes quick detail pair ai ai-pair --output private.zip
criterialoop review-pack --catalog examples.json --modes pair --output visual.zip
```

The catalog contains an array of entries. List files in display order relative to the catalog directory. All views for a comparison must use the same question and brief.

```json
[
  {"info":{"run":"one","arm":"A","model":"profile","repeat":1,"task":"layout"},"brief":"Compare headings","questions":[["Are titles legible?","Distinct hierarchy","Titles overlap"]],"files":["left.png"]},
  {"info":{"run":"two","arm":"B","model":"profile","repeat":1,"task":"layout"},"brief":"Compare headings","questions":[["Are titles legible?","Distinct hierarchy","Titles overlap"]],"files":["right.png"]}
]
```

Use approved PNG/JPEG screenshots for pages, slides, spreadsheets and websites. HTML is displayed as text. A passive XLSX preview shows the visible A1–Z100 region of each visible sheet, including cached formula values. This representation omits styling and charts. For trusted local catalog inputs only, add `--render-trusted` to convert XLSX, PPTX and DOCX through LibreOffice and render PDF pages with pdftoppm. This opens the documents in local applications. Never use it with untrusted submissions. For those provide reviewed screenshots from an isolated environment. Check pagination, font substitution, clipped charts, headers, image metadata and hidden content before sharing. Packages contain the evidence in clear text. Automatic text checks cannot guarantee anonymity.
