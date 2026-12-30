# Contributing to deppth2

These rules apply to everyone, including people who use AI tools. If you submit it, you are responsible for it.

## Set up

Use Python 3.12 or newer for development. From the repository folder:

    python -m pip install -e . -r requirements-dev.txt

## Run the tests

    python -m pytest

To see each test as a sentence, add `--testdox`.

To check the coverage of your changes the way the pull request check does, commit your work, then run:

    git fetch origin
    python -m pytest --cov --cov-report=xml
    diff-cover coverage.xml --compare-branch origin/master --fail-under 90

If you work from a fork, compare with the remote that points to `SGG-Modding/deppth`.

## What a pull request needs

- All tests pass on Windows and Linux.
- Tests run at least 90% of the application lines you changed. Lines you did not touch do not count.
- A bug fix has a test that fails without the fix.
- A new feature has tests for its result and for the errors a user can cause.

Coverage only shows that a line ran. Reviewers also check that the test would catch a mistake.

## How to write a test

If you have not written tests before, start with the [guide with examples](tests/README.md).

- **Use the public functions.** Test through the command line, the functions in `deppth2.deppth2`, or `sggpio.open_package`. Do not test functions whose names start with `_`.
- **Check the result.** Compare names, bytes, pixels or atlas data.
- **Only fake `texconv.exe`.** Use the real code for everything else.
- **Make test data in code.** `tests/builders.py` has helpers. Never commit files from the games; they are copyrighted.
- **Use temporary folders.** Use pytest's `tmp_path`. Do not use fixed paths such as a Steam folder.
- **Keep packages small.** Use the `small_chunks` fixture to test chunk limits without 32 MB files.
- **Give a reason for a skip.** If a test needs something optional, say what is missing.

## Known defects

A test for a known defect describes the correct behavior and has an `xfail` mark:

    @pytest.mark.xfail(raises=KeyError, reason="Uncompressed packages with several chunks cannot be read")

The test run accepts this failure. When the defect is fixed, the test passes and the run fails until you remove the mark. Do not change the test to match the wrong behavior.

Do not add an `xfail` mark to make your own change pass.
