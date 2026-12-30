import sys

import pytest
from builders import atlas, sub_atlas, texture, write_package, write_package_with_manifest

pytestmark = pytest.mark.usefixtures("small_chunks")


@pytest.fixture
def listed(run_cli, capsys):
    def run(*arguments):
        run_cli("list", *arguments)
        return capsys.readouterr().out.splitlines()

    return run


def test_list_shows_entries_and_their_sprites(workdir, listed):
    write_package_with_manifest(
        "a.pkg",
        [texture("Atlases/T0"), texture("Atlases/T1"), texture("Plain")],
        [
            atlas("Atlases/T0", [sub_atlas("GUI\\one"), sub_atlas("GUI\\two")]),
            atlas("Atlases/T1", [sub_atlas("GUI\\three")]),
        ],
    )

    assert listed("a.pkg") == [
        "Atlases/T0",
        "  GUI\\one",
        "  GUI\\two",
        "Atlases/T1",
        "  GUI\\three",
        "Plain",
    ]


def test_list_works_without_a_manifest(workdir, listed):
    write_package("a.pkg", [texture("Atlases/T0")])

    assert listed("a.pkg") == ["Atlases/T0"]


@pytest.mark.parametrize(
    "patterns, expected",
    [
        (["T0"], ["One/T0"]),
        (["T*"], ["One/T0", "One/T1"]),
        (["T0", "Other"], ["One/T0", "Two/Other"]),
        (["Missing"], []),
    ],
    ids=["one name", "wildcard", "two names", "no match"],
)
def test_list_matches_patterns_with_the_file_name(workdir, listed, patterns, expected):
    write_package("a.pkg", [texture("One/T0"), texture("One/T1"), texture("Two/Other")])

    assert listed("a.pkg", *patterns) == expected


@pytest.mark.xfail(
    sys.platform != "win32",
    raises=AssertionError,
    reason="Outside Windows, patterns do not match names that contain a backslash",
)
def test_list_matches_names_that_contain_a_backslash(workdir, listed):
    write_package("a.pkg", [texture("One\\T0"), texture("One\\T1")])

    assert listed("a.pkg", "T0") == ["One\\T0"]


def test_list_does_not_change_the_package(workdir, listed):
    write_package_with_manifest("a.pkg", [texture("T0")], [atlas("T0")])
    before = {path.name: path.read_bytes() for path in workdir.iterdir()}

    listed("a.pkg")

    assert {path.name: path.read_bytes() for path in workdir.iterdir()} == before


def test_list_reports_a_missing_package(workdir, listed):
    with pytest.raises(FileNotFoundError, match="missing.pkg"):
        listed("missing.pkg")
