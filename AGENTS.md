# Instructions for AI agents

Read and follow [CONTRIBUTING.md](CONTRIBUTING.md). It has the setup, the test commands and the test rules.

Also:

- Run `python -m pytest` before you say that work is finished, and report the result.
- Do not weaken a check to make it pass. This includes deleting or skipping tests, adding `xfail`, lowering the coverage limit, or excluding code from coverage.
- Do not change `.github/`, `pytest.ini` or `.coveragerc` unless the task asks for it.
- If you find a defect outside your task, report it. Do not fix it in the same change.
