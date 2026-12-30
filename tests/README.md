# How to write a test

This guide is for people who have not written tests before. The rules for all tests are in [CONTRIBUTING.md](../CONTRIBUTING.md).

A test is a small function that uses deppth2 and checks the result. If the result is wrong, the test fails. Tests tell you when a change breaks something that worked before.

## Run the tests

Do the setup in [CONTRIBUTING.md](../CONTRIBUTING.md) first. Then, from the repository folder:

| Command | What it does |
|---|---|
| `python -m pytest` | Runs all tests |
| `python -m pytest --testdox` | Runs all tests and shows each one as a sentence |
| `python -m pytest tests/test_list.py` | Runs one file |
| `python -m pytest -k missing` | Runs the tests that have "missing" in their name |

With `--testdox`, the name of each test becomes a sentence:

```text
patch
 ✓ patch replaces and adds entries
 ✓ later patch wins
 » patch keeps includes
```

`✓` is passed, `✗` is failed, and `»` is a known defect or a skipped test.

Each test has one of these results:

- **PASSED**: the result is correct.
- **FAILED**: the result is wrong. Read the lines that start with `E`. They show what the test expected and what it got.
- **XFAIL**: the test failed because of a defect that we know about. This is not a problem.
- **SKIPPED**: the test cannot run on this computer. For example, `texconv.exe` needs Windows.

## The three parts of a test

```python
from builders import texture, write_package


def test_list_shows_only_the_matching_entry(run_cli, capsys):
    write_package("a.pkg", [texture("One/T0"), texture("One/T1")])

    run_cli("list", "a.pkg", "T1")

    assert capsys.readouterr().out == "One/T1\n"
```

1. **Prepare.** Make the files that the test needs. This test writes a package with two textures.
2. **Act.** Do the one thing that you want to test. This line does the same as `deppth2 list a.pkg T1`.
3. **Check.** `assert` compares the result with the correct result. The test fails if they are different.

pytest finds the function because its name starts with `test_` and it is in a file whose name starts with `test_`.

## Tools you can use

Names in the parentheses of a test, such as `run_cli`, are fixtures. pytest prepares them for you. You do not import them.

| Fixture | What it gives you |
|---|---|
| `run_cli` | Runs a deppth2 command in an empty temporary folder |
| `workdir` | The path of that temporary folder |
| `small_chunks` | Makes the chunk limit small, so that you can test it with small packages |
| `capsys` | The text that the command printed |

`builders.py` has functions that make test data, such as `write_package`, `texture`, `atlas` and `write_image`. Look there before you write your own.

## Test an error

Errors are results too. Use `pytest.raises` to check that the command stops with the correct error:

```python
import pytest


def test_list_names_the_missing_package(run_cli):
    with pytest.raises(FileNotFoundError, match="missing.pkg"):
        run_cli("list", "missing.pkg")
```

## Write a good test

- **Name the behavior.** Write the name as a short sentence that says what deppth2 does. `test_list_reports_a_missing_package` tells the reader what broke. `test_list_2` does not.
- **Test one behavior.** If the name needs "and", think about two tests.
- **Know the correct result before you run the test.** Do not copy the output of the program into the `assert`. If the program is wrong, the test is then wrong too.
- **Check the result, not only that the command ran.** A test without a check can pass when the output is wrong.
- **Make sure that it can fail.** Break the code on purpose, run the test, and see it fail. Then undo the change. For a bug fix, run the test without the fix.

## Which file to use

Put the test in the file for the command, such as `test_list.py` for `list`. Put tests of the package format in `test_package_roundtrip.py`. If you are not sure, copy the test that is most like yours and change it.
