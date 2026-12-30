import json
import struct

import pytest
from builders import (
    atlas,
    color_table,
    decode_bgra_texture,
    image_texture,
    include,
    read_package,
    spine,
    sub_atlas,
    texture,
    write_package,
    write_package_with_manifest,
    xnb_file,
)
from PIL import Image

from deppth2 import sggpio

RED = (200, 0, 0, 255)
GREEN = (0, 200, 0, 255)
BLUE = (0, 0, 200, 255)

pytestmark = pytest.mark.usefixtures("small_chunks")


def solid(color, size=(8, 8)):
    return Image.new("RGBA", size, color)


def two_color_sheet():
    sheet = solid(RED, (16, 8))
    sheet.paste(GREEN, (8, 0, 16, 8))
    return sheet


def sprite(name, x=0, **changes):
    details = {
        "rect": {"x": x, "y": 0, "width": 8, "height": 8},
        "topLeft": {"x": 0, "y": 0},
        "originalSize": {"x": 8, "y": 8},
        "scaleRatio": {"x": 1.0, "y": 1.0},
        "isMulti": False,
    }
    details.update(changes)
    return sub_atlas(name, **details)


def write_launch_package(path="Launch.pkg"):
    write_package_with_manifest(
        path,
        [
            image_texture("bin/Win/Atlases/T0", two_color_sheet()),
            image_texture("bin/Win/Atlases/T1", solid(BLUE)),
        ],
        [
            atlas("bin/Win/Atlases/T0", [sprite("GUI\\red"), sprite("GUI\\green", 8)]),
            atlas("bin/Win/Atlases/T1", [sprite("GUI\\Icons\\blue")]),
        ],
    )


def files_in(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def names_in(path):
    return [entry.name for entry in read_package(path)]


def pixels_in(image_path):
    with Image.open(image_path) as image:
        return {color for _, color in image.convert("RGBA").getcolors()}


def dds_file(width, height, payload):
    return (
        b"DDS "
        + struct.pack("<7I", 124, 0x81007, height, width, len(payload), 0, 1)
        + b"\x00" * 44
        + struct.pack("<II4s5I", 32, 4, b"DX10", 0, 0, 0, 0, 0)
        + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
        + struct.pack("<5I", 98, 3, 0, 1, 0)
        + payload
    )


def test_extract_writes_sheets_and_atlases(workdir, run_cli):
    write_launch_package()

    run_cli("extract", "Launch.pkg")

    assert files_in(workdir / "Launch") == {
        "textures/atlases/T0.png",
        "textures/atlases/T1.png",
        "manifest/T0.atlas.json",
        "manifest/T1.atlas.json",
    }
    with Image.open("Launch/textures/atlases/T0.png") as image:
        assert image.tobytes() == two_color_sheet().tobytes()
    details = json.loads((workdir / "Launch/manifest/T0.atlas.json").read_text())
    assert details["name"] == "bin/Win/Atlases/T0"
    assert details["subAtlases"] == [sprite("GUI\\red"), sprite("GUI\\green", 8)]


def test_extract_writes_other_entries_to_their_folders(workdir, run_cli):
    write_package_with_manifest(
        "a.pkg", [spine("Hero"), color_table("Lut")], [include("Other"), include("More")]
    )

    run_cli("extract", "a.pkg", "-t", "out")

    files = files_in(workdir / "out")
    assert "spines/Hero.entry" in files
    assert any(name.startswith("textures/3d/Lut.") for name in files)
    assert (workdir / "out/manifest/includes.txt").read_text().split() == ["Other", "More"]


def test_extract_writes_only_matching_entries(workdir, run_cli):
    write_launch_package()

    run_cli("extract", "Launch.pkg", "-t", "out", "-e", "*1")

    assert files_in(workdir / "out") == {"textures/atlases/T1.png", "manifest/T1.atlas.json"}


@pytest.mark.xfail(
    raises=AssertionError,
    reason="Entries with the same file name overwrite each other when extracted",
)
def test_extract_keeps_entries_with_the_same_file_name(workdir, run_cli):
    write_package("a.pkg", [image_texture("One/T0", solid(RED)), image_texture("Two/T0", solid(GREEN))])

    run_cli("extract", "a.pkg", "-t", "out")

    images = (workdir / "out/textures").rglob("*.png")
    assert sorted(pixels_in(path).pop() for path in images) == sorted([RED, GREEN])


@pytest.mark.xfail(
    raises=AssertionError,
    reason="Extracting again overwrites images that were edited",
)
def test_extract_again_keeps_edited_images(workdir, run_cli):
    write_launch_package()
    run_cli("extract", "Launch.pkg")
    edited = workdir / "Launch/textures/atlases/T1.png"
    solid(GREEN).save(edited)

    run_cli("extract", "Launch.pkg")

    assert pixels_in(edited) == {GREEN}


def test_extract_writes_each_subtexture_to_its_own_file(workdir, run_cli):
    write_launch_package()

    run_cli("extract", "Launch.pkg", "-t", "out", "-s")

    folder = workdir / "out/textures/GUI"
    assert files_in(folder) == {
        "red.png",
        "red.json",
        "green.png",
        "green.json",
        "Icons/blue.png",
        "Icons/blue.json",
    }
    assert pixels_in(folder / "red.png") == {RED}
    assert pixels_in(folder / "green.png") == {GREEN}
    assert pixels_in(folder / "Icons/blue.png") == {BLUE}
    assert json.loads((folder / "green.json").read_text()) == sprite("GUI\\green", 8)


def test_extracted_subtexture_gets_its_margin_back(workdir, run_cli):
    details = sprite(
        "a",
        topLeft={"x": 3, "y": 5},
        originalSize={"x": 40, "y": 30},
        scaleRatio={"x": 2.0, "y": 1.5},
    )
    write_package_with_manifest(
        "a.pkg", [image_texture("T0", solid(RED))], [atlas("T0", [details])]
    )

    run_cli("extract", "a.pkg", "-t", "out", "-s")

    with Image.open("out/textures/a.png") as image:
        assert image.size == (20, 20)
        assert image.getbbox() == (3, 5, 11, 13)


@pytest.mark.parametrize(
    "options, expected",
    [([], {"a.png": RED}), (["--include-mip"], {"a.png": RED, "a_1.png": GREEN})],
    ids=["default", "--include-mip"],
)
def test_smaller_mip_copies_are_extracted_only_on_request(workdir, run_cli, options, expected):
    sprites = [sprite("a"), sprite("a", 8, isMip=True)]
    write_package_with_manifest(
        "a.pkg", [image_texture("T0", two_color_sheet())], [atlas("T0", sprites)]
    )

    run_cli("extract", "a.pkg", "-t", "out", "-s", *options)

    images = (workdir / "out/textures").glob("*.png")
    assert {path.name: pixels_in(path).pop() for path in images} == expected


def test_subtextures_need_a_manifest(workdir, run_cli, capsys):
    write_package("a.pkg", [image_texture("T0", solid(RED))])

    run_cli("extract", "a.pkg", "-t", "out", "-s")

    assert files_in(workdir / "out") == {"textures/atlases/T0.png"}
    assert "requires a manifest" in capsys.readouterr().out


def test_texture_without_atlas_is_extracted_whole(workdir, run_cli, capsys):
    write_package_with_manifest(
        "a.pkg",
        [image_texture("T0", solid(RED)), image_texture("Plain", solid(BLUE))],
        [atlas("T0", [sprite("red")])],
    )

    run_cli("extract", "a.pkg", "-t", "out", "-s")

    assert pixels_in(workdir / "out/textures/atlases/Plain.png") == {BLUE}
    assert pixels_in(workdir / "out/textures/red.png") == {RED}
    assert "No atlas for subtextures found" in capsys.readouterr().out


BC3_RED = b"\xff\xff" + b"\x00" * 6 + struct.pack("<HHI", 0xF800, 0xF800, 0)


@pytest.mark.parametrize(
    "image_format, pixels, version, expected",
    [
        pytest.param(0, b"\x1e\x14\x0a\x80" * 16, 6, (10, 20, 30, 128), id="BGRA"),
        pytest.param(0, b"\x1e\x14\x0a\x80" * 16, 5, (10, 20, 30, 128), id="BGRA, XNB 5"),
        pytest.param(6, BC3_RED, 6, (255, 0, 0, 255), id="BC3"),
        pytest.param(12, b"\x80" * 16, 6, (0, 0, 0, 128), id="A8"),
        pytest.param(27, b"\x40\x80" * 16, 6, (64, 64, 64, 128), id="LA"),
    ],
)
def test_extract_reads_image_format(workdir, run_cli, image_format, pixels, version, expected):
    write_package("a.pkg", [texture("T0", xnb_file(image_format, 4, 4, pixels, version=version))])

    run_cli("extract", "a.pkg", "-t", "out")

    assert pixels_in(workdir / "out/textures/atlases/T0.png") == {expected}


def test_extract_names_an_unknown_image_format(workdir, run_cli):
    write_package("a.pkg", [texture("T0", xnb_file(99, 4, 4, b""))])

    with pytest.raises(Exception, match="99"):
        run_cli("extract", "a.pkg", "-t", "out")


def test_extract_then_pack_gives_the_same_package(workdir, run_cli):
    write_launch_package()

    run_cli("extract", "Launch.pkg")
    run_cli("pack", "-s", "Launch", "-t", "Again.pkg")

    with sggpio.open_package("Launch.pkg", "rm") as package:
        before = {e.name: (e.data, e.manifest_entry.subAtlases) for e in package}
    with sggpio.open_package("Again.pkg", "rm") as package:
        after = {e.name: (e.data, e.manifest_entry.subAtlases) for e in package}
    assert after == before


def test_pack_uses_the_edited_image(workdir, run_cli):
    write_launch_package()
    run_cli("extract", "Launch.pkg")
    solid(GREEN).save("Launch/textures/atlases/T1.png")

    run_cli("pack", "-s", "Launch", "-t", "Edited.pkg")

    sheets = {e.name: decode_bgra_texture(e) for e in read_package("Edited.pkg")}
    assert sheets["bin/Win/Atlases/T0"].tobytes() == two_color_sheet().tobytes()
    assert sheets["bin/Win/Atlases/T1"].tobytes() == solid(GREEN).tobytes()


def test_pack_includes_only_matching_entries(workdir, run_cli):
    write_launch_package()
    run_cli("extract", "Launch.pkg")

    run_cli("pack", "-s", "Launch", "-t", "Patch.pkg", "-e", "*T1*")

    assert names_in("Patch.pkg") == ["bin/Win/Atlases/T1"]
    assert names_in("Patch.pkg_manifest") == ["bin/Win/Atlases/T1"]


def test_pack_does_not_change_the_source_folder(workdir, run_cli):
    write_launch_package()
    run_cli("extract", "Launch.pkg")
    before = {name: (workdir / "Launch" / name).read_bytes() for name in files_in(workdir / "Launch")}

    run_cli("pack", "-s", "Launch", "-t", "Again.pkg")

    after = {name: (workdir / "Launch" / name).read_bytes() for name in files_in(workdir / "Launch")}
    assert after == before


def test_pack_skips_an_atlas_without_its_image(workdir, run_cli, capsys):
    write_launch_package()
    run_cli("extract", "Launch.pkg")
    (workdir / "Launch/textures/atlases/T0.png").unlink()

    run_cli("pack", "-s", "Launch", "-t", "Again.pkg")

    assert names_in("Again.pkg") == ["bin/Win/Atlases/T1"]
    assert names_in("Again.pkg_manifest") == ["bin/Win/Atlases/T1"]
    assert "Could not find atlas image" in capsys.readouterr().out


def test_pack_prefers_a_dds_image(workdir, run_cli):
    write_launch_package()
    run_cli("extract", "Launch.pkg")
    compressed = bytes(range(64))
    (workdir / "Launch/textures/atlases/T1.DDS").write_bytes(dds_file(8, 8, compressed))

    run_cli("pack", "-s", "Launch", "-t", "Again.pkg")

    data = {e.name: e.data for e in read_package("Again.pkg")}["bin/Win/Atlases/T1"]
    assert data == xnb_file(28, 8, 8, compressed)


def test_pack_names_the_package_after_the_source_folder(workdir, run_cli):
    write_launch_package("Original.pkg")
    run_cli("extract", "Original.pkg", "-t", "MyFolder")

    run_cli("pack", "-s", "MyFolder")

    assert len(names_in("MyFolder.pkg")) == 2


@pytest.mark.xfail(
    raises=AssertionError,
    reason="Packing the current folder without a target writes a file named .pkg",
)
def test_pack_names_the_package_after_the_current_folder(workdir, run_cli, monkeypatch):
    write_launch_package("Original.pkg")
    run_cli("extract", "Original.pkg", "-t", "MyFolder")
    monkeypatch.chdir(workdir / "MyFolder")

    run_cli("pack")

    assert [p.name for p in workdir.rglob("*.pkg") if p.name != "Original.pkg"] == ["MyFolder.pkg"]


def test_pack_needs_a_manifest_folder(workdir, run_cli):
    (workdir / "src").mkdir()

    with pytest.raises(FileNotFoundError):
        run_cli("pack", "-s", "src", "-t", "a.pkg")

    assert not (workdir / "a.pkg").exists()


def lost_by_pack(entry, kind):
    mark = pytest.mark.xfail(
        raises=AssertionError, reason=f"Pack leaves out every {kind} without a warning"
    )
    return pytest.param(entry, id=kind, marks=mark)


@pytest.mark.parametrize(
    "entry",
    [
        lost_by_pack(spine("Extra"), "spine"),
        lost_by_pack(color_table("Extra"), "3D texture"),
        lost_by_pack(image_texture("Extra", solid(BLUE)), "texture without atlas"),
    ],
)
def test_entry_survives_extract_and_pack(workdir, run_cli, entry):
    write_package_with_manifest(
        "a.pkg", [image_texture("T0", solid(RED)), entry], [atlas("T0", [sprite("red")])]
    )

    run_cli("extract", "a.pkg", "-t", "out")
    run_cli("pack", "-s", "out", "-t", "b.pkg")

    assert set(names_in("b.pkg")) == {"T0", "Extra"}


@pytest.mark.xfail(
    raises=AssertionError,
    reason="Pack does not read includes.txt, so package includes are lost",
)
def test_includes_survive_extract_and_pack(workdir, run_cli):
    write_package_with_manifest(
        "a.pkg",
        [image_texture("T0", solid(RED))],
        [atlas("T0", [sprite("red")]), include("Other")],
    )

    run_cli("extract", "a.pkg", "-t", "out")
    run_cli("pack", "-s", "out", "-t", "b.pkg")

    assert set(names_in("b.pkg_manifest")) == {"T0", "Other"}
