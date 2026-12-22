# Migrating to CriteriaLoop

Use a fresh virtual environment for new studies. Follow the [source installation](../README.md). The distribution and executable change from `agent-eval-core` and `evalcore` to `criterialoop`. Update shell commands in new projects. Python imports remain under `evalcore`. Keep existing EVALCORE_* variables, Docker image names and stored records.

| Existing study | Reproduction source |
| --- | --- |
| Minimal engine, weeks 3 and 4 | Git commit `1ed914d046371d24db3887481c91c2716358646c` for the compatibility setup |
| Pre-transition 0.2.0 | Git commit `295c8070d15645cec5ac815c569eec8a1ae77fe5` |
| Week 5 published data | Run `python3 analyze.py` in the study repository |

Use separate directories and lockfiles. Keep original experiment hashes and evidence intact. A compatibility checkout does not establish the historical execution environment. Do not regenerate past results with a new engine. The scoring gates and user-controlled execution policy are unchanged.

Keep the legacy command in the original environment. New Studio and CLI projects use `criterialoop` in their generated instructions. The frozen Python research template still uses its original spelling.
