import pytest
from builders import (
    atlas,
    include,
    read_package,
    sub_atlas,
    texture,
    write_package,
    write_package_with_manifest,
    xnb_bytes,
)

from deppth2 import sggpio

OLD = xnb_bytes(bgra=b"\x01\x01\x01\xff")
NEW = xnb_bytes(bgra=b"\x02\x02\x02\xff")
NEWEST = xnb_bytes(bgra=b"\x03\x03\x03\xff")

pytestmark = pytest.mark.usefixtures("small_chunks")


def write_sheets(path, sprite, **sheets):
    write_package_with_manifest(
        path,
        [texture(name, data) for name, data in sheets.items()],
        [atlas(name, [sub_atlas(sprite)]) for name in sheets],
    )


def contents(path):
    with sggpio.open_package(path, "rm") as package:
        return [
            (entry.name, entry.data, entry.manifest_entry.subAtlases[0]["name"])
            for entry in package
        ]


def files_in(folder):
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_patch_replaces_and_adds_entries(workdir, run_cli):
    write_sheets("a.pkg", "old", T0=OLD, T1=OLD)
    write_sheets("p.pkg", "new", T1=NEW, T2=NEW)

    run_cli("patch", "a.pkg", "p.pkg")

    assert contents("a.pkg") == [("T0", OLD, "old"), ("T1", NEW, "new"), ("T2", NEW, "new")]


def test_later_patch_wins(workdir, run_cli):
    write_sheets("a.pkg", "old", T0=OLD)
    write_sheets("p1.pkg", "new", T0=NEW)
    write_sheets("p2.pkg", "newest", T0=NEWEST)

    run_cli("patch", "a.pkg", "p1.pkg", "p2.pkg")

    assert contents("a.pkg") == [("T0", NEWEST, "newest")]


def test_patch_leaves_no_extra_files_and_keeps_the_patch(workdir, run_cli):
    write_sheets("a.pkg", "old", T0=OLD)
    write_sheets("p.pkg", "new", T0=NEW)
    before = files_in(workdir)

    run_cli("patch", "a.pkg", "p.pkg")

    after = files_in(workdir)
    assert set(after) == {"a.pkg", "a.pkg_manifest", "p.pkg", "p.pkg_manifest"}
    assert after["p.pkg"] == before["p.pkg"]
    assert after["p.pkg_manifest"] == before["p.pkg_manifest"]


def test_patch_with_no_patches_keeps_the_same_bytes(workdir, run_cli):
    write_sheets("a.pkg", "old", T0=OLD, T1=NEW)
    before = files_in(workdir)

    run_cli("patch", "a.pkg")

    assert files_in(workdir) == before


def test_patch_reports_a_missing_package(workdir, run_cli):
    write_sheets("p.pkg", "new", T0=NEW)
    before = files_in(workdir)

    with pytest.raises(FileNotFoundError):
        run_cli("patch", "missing.pkg", "p.pkg")

    assert files_in(workdir) == before


@pytest.mark.xfail(
    raises=AssertionError,
    reason="Patching a package without a manifest fails after the package is renamed",
)
def test_failed_patch_keeps_a_package_without_manifest(workdir, run_cli):
    write_package("a.pkg", [texture("T0", OLD)])
    write_sheets("p.pkg", "new", T0=NEW)
    before = files_in(workdir)

    with pytest.raises(FileNotFoundError):
        run_cli("patch", "a.pkg", "p.pkg")

    assert files_in(workdir) == before


@pytest.mark.xfail(
    raises=AssertionError,
    reason="A wrong patch path is noticed only after the package is renamed",
)
def test_failed_patch_keeps_the_package_if_a_patch_is_missing(workdir, run_cli):
    write_sheets("a.pkg", "old", T0=OLD)
    before = files_in(workdir)

    with pytest.raises(FileNotFoundError):
        run_cli("patch", "a.pkg", "missing.pkg")

    assert files_in(workdir) == before


@pytest.mark.xfail(
    raises=AttributeError,
    reason="A package that has a texture without an atlas cannot be patched",
)
def test_patch_keeps_a_texture_without_atlas(workdir, run_cli):
    write_package_with_manifest(
        "a.pkg", [texture("Plain", OLD), texture("T0", OLD)], [atlas("T0")]
    )
    write_sheets("p.pkg", "new", T0=NEW)

    run_cli("patch", "a.pkg", "p.pkg")

    assert {e.name: e.data for e in read_package("a.pkg")} == {"Plain": OLD, "T0": NEW}


@pytest.mark.xfail(
    raises=AssertionError,
    reason="Patch leaves out manifest entries that have no texture, such as includes",
)
def test_patch_keeps_includes(workdir, run_cli):
    write_package_with_manifest("a.pkg", [texture("T0", OLD)], [atlas("T0"), include("Other")])
    write_sheets("p.pkg", "new", T0=NEW)

    run_cli("patch", "a.pkg", "p.pkg")

    assert {e.name for e in read_package("a.pkg_manifest")} == {"T0", "Other"}
