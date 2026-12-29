import sys

import pytest

from deppth2 import cli, sggpio


@pytest.fixture
def small_chunks(monkeypatch):
    size = 4096
    monkeypatch.setattr(sggpio, "CHUNK_SIZE", size)
    return size


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def run_cli(workdir, monkeypatch):
    def run(*arguments):
        monkeypatch.setattr(sys, "argv", ["deppth2", *map(str, arguments)])
        cli.main()

    return run
