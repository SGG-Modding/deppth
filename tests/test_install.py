import configparser
import os
import shutil
import subprocess
import sys
import zipfile
from email.parser import Parser
from pathlib import Path

import pytest
from builders import texture, write_package

from deppth2 import deppth2 as application

ROOT = Path(__file__).resolve().parent.parent
COMMANDS = [
    ("list", "ls"),
    ("extract", "ex"),
    ("pack", "pk"),
    ("patch", "pt"),
    ("hadespack", "hpk"),
    ("hadespack-3d", "hpk-3d"),
]


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    folder = tmp_path_factory.mktemp("wheel")
    source = folder / "source"
    source.mkdir()
    for name in ["setup.py", "README.md", "LICENSE", "MANIFEST.in"]:
        shutil.copy(ROOT / name, source)
    shutil.copytree(
        ROOT / "deppth2", source / "deppth2", ignore=shutil.ignore_patterns("__pycache__")
    )
    command = [sys.executable, "-m", "pip", "wheel", str(source), "-w", str(folder)]
    result = subprocess.run(
        [*command, "--no-deps", "--no-build-isolation", "--no-index"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (wheel,) = folder.glob("*.whl")
    target = folder / "installed"
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(target)
    return target


@pytest.fixture
def run_installed(installed, tmp_path):
    search_path = os.pathsep.join(filter(None, [str(installed), os.environ.get("PYTHONPATH")]))

    def run(*arguments):
        return subprocess.run(
            [sys.executable, *arguments],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": search_path, "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    return run


def test_wheel_has_every_application_file(installed):
    expected = {
        path.relative_to(ROOT)
        for path in (ROOT / "deppth2").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }

    actual = {
        path.relative_to(installed)
        for path in (installed / "deppth2").rglob("*")
        if path.is_file()
    }

    assert Path("deppth2/texconv/texconv.exe") in actual
    assert actual == expected


def test_wheel_has_the_application_version(installed):
    (metadata,) = installed.glob("*.dist-info/METADATA")

    assert Parser().parsestr(metadata.read_text("utf-8"))["Version"] == application.__version__


def test_installed_command_lists_a_package(installed, run_installed, tmp_path):
    write_package(tmp_path / "a.pkg", [texture("T0")])
    (entry_points,) = installed.glob("*.dist-info/entry_points.txt")
    config = configparser.ConfigParser()
    config.read(entry_points)
    module, function = config["console_scripts"]["deppth2"].split(":")
    script = (
        f"import sys, {module} as m; print(m.__file__); "
        f"sys.argv = ['deppth2', 'list', 'a.pkg']; m.{function}()"
    )

    result = run_installed("-c", script)

    assert result.returncode == 0, result.stderr
    loaded_from, *listed = result.stdout.splitlines()
    assert Path(loaded_from).resolve().is_relative_to(installed.resolve())
    assert listed == ["T0"]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="python -m deppth2 imports main from the wrong module",
)
def test_python_dash_m_runs_the_command(run_installed, tmp_path):
    write_package(tmp_path / "a.pkg", [texture("T0")])

    result = run_installed("-m", "deppth2", "list", "a.pkg")

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["T0"]


@pytest.mark.parametrize("name, alias", COMMANDS)
def test_short_command_name_is_the_same_command(run_cli, capsys, name, alias):
    pages = []
    for command in (name, alias):
        with pytest.raises(SystemExit) as stop:
            run_cli(command, "--help")
        assert stop.value.code == 0
        pages.append(capsys.readouterr().out)

    first, second = (page.partition("options:")[2] for page in pages)
    assert first and first == second


def test_no_command_prints_help_and_fails(run_cli, capsys):
    with pytest.raises(SystemExit) as stop:
        run_cli()

    assert stop.value.code == 1
    output = capsys.readouterr().out
    assert all(name in output for name, _ in COMMANDS)


@pytest.mark.parametrize("arguments", [["unknown"], ["list"], ["extract", "a.pkg", "--unknown"]], ids=" ".join)
def test_wrong_arguments_are_refused(run_cli, arguments):
    with pytest.raises(SystemExit) as stop:
        run_cli(*arguments)

    assert stop.value.code == 2
