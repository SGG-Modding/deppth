import itertools
import json
import sys
from pathlib import Path

import pytest
from builders import read_sprites, write_image, write_image_details
from PIL import Image

from deppth2 import deppth2, sggpio

RED = (200, 0, 0, 255)
GREEN = (0, 200, 0, 255)
BLUE = (0, 0, 200, 255)

on_linux = pytest.mark.xfail(
    sys.platform != "win32",
    raises=KeyError,
    reason="hadespack fails on images in subfolders when the path separator is /",
)


def colors(image):
    return {color for _, color in image.getcolors(maxcolors=1 << 24)}


@on_linux
def test_sprites_are_named_after_their_folders(workdir, run_cli):
    write_image(workdir / "src" / "top.png", RED)
    write_image(workdir / "src" / "GUI" / "icon.png", GREEN)
    write_image(workdir / "src" / "GUI" / "Icons" / "icon.png", BLUE)

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    sprites = read_sprites("Team-Mod.pkg")
    assert {name: colors(sprite.image) for name, sprite in sprites.items()} == {
        "Team-Mod\\top": {RED},
        "Team-Mod\\GUI\\icon": {GREEN},
        "Team-Mod\\GUI\\Icons\\icon": {BLUE},
    }


@pytest.mark.xfail(
    sys.platform != "win32",
    raises=AssertionError,
    reason="Sprite names use the path separator of the computer that packs them",
)
def test_sprite_names_do_not_depend_on_the_computer(workdir, run_cli):
    write_image(workdir / "src" / "top.png")

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    with sggpio.open_package("Team-Mod.pkg", "rm") as package:
        (entry,) = package
    assert entry.name == "bin/Win/Atlases/Team-Mod0"
    assert [s["name"] for s in entry.manifest_entry.subAtlases] == ["Team-Mod\\top"]


def test_only_the_expected_files_are_left(workdir, run_cli):
    write_image(workdir / "src" / "a.png")

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    assert {p.name for p in workdir.iterdir()} == {
        "src",
        "Team-Mod",
        "Team-Mod.pkg",
        "Team-Mod.pkg_manifest",
    }
    assert [p.name for p in (workdir / "src").iterdir()] == ["a.png"]


def test_skippack_makes_the_folder_that_pack_accepts(workdir, run_cli):
    write_image(workdir / "src" / "a.png", GREEN)

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--skippack")
    assert not (workdir / "Team-Mod.pkg").exists()

    run_cli("pack", "-s", "Team-Mod", "-t", "Later.pkg")
    assert colors(read_sprites("Later.pkg")["Team-Mod\\a"].image) == {GREEN}


def test_running_again_replaces_the_old_result(workdir, run_cli):
    write_image(workdir / "src" / "old.png", RED)
    run_cli("hpk", "-s", "src", "-t", "Team-Mod")
    (workdir / "src" / "old.png").unlink()
    write_image(workdir / "src" / "new.png", GREEN)

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    assert list(read_sprites("Team-Mod.pkg")) == ["Team-Mod\\new"]


def test_sprites_have_a_gap_between_them(workdir, run_cli):
    for i in range(12):
        write_image(workdir / "src" / f"s{i}.png", (20 * i, 100, 50, 255), (10 + i, 9 + i % 4))

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    sprites = list(read_sprites("Team-Mod.pkg").values())
    assert len(sprites) == 12
    for one, two in itertools.combinations(sprites, 2):
        horizontal = max(one.box[0] - two.box[2], two.box[0] - one.box[2])
        vertical = max(one.box[1] - two.box[3], two.box[1] - one.box[3])
        assert max(horizontal, vertical) >= 1, (one.name, two.name)


def test_transparent_margin_is_trimmed_and_recorded(workdir, run_cli):
    write_image(workdir / "src" / "a.png", RED, (20, 30), margin=(5, 6, 4, 10))

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    sprite = read_sprites("Team-Mod.pkg")["Team-Mod\\a"]
    assert sprite.image.size == (11, 14)
    assert colors(sprite.image) == {RED}
    assert sprite.topLeft == {"x": 5, "y": 6}
    assert sprite.originalSize == {"x": 20, "y": 30}
    assert sprite.scaleRatio == {"x": 1.0, "y": 1.0}


def write_images_for_two_sheets(folder):
    write_image(folder / "wide.png", RED, (4000, 100))
    write_image(folder / "tall.png", GREEN, (100, 4000))


def test_images_that_cannot_share_a_sheet_use_several(workdir, run_cli):
    write_images_for_two_sheets(workdir / "src")

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--skippack")

    found = {}
    for number in (0, 1):
        sheet = Image.open(workdir / f"Team-Mod/textures/atlases/Team-Mod{number}.png")
        atlas = json.loads((workdir / f"Team-Mod/manifest/Team-Mod{number}.atlas.json").read_text())
        (sprite,) = atlas["subAtlases"]
        rect = sprite["rect"]
        found[Path(sprite["name"].replace("\\", "/")).name] = (
            (rect["width"], rect["height"]),
            sheet.getpixel((rect["x"], rect["y"])),
        )
    assert found == {"wide": ((4000, 100), RED), "tall": ((100, 4000), GREEN)}
    assert len(list((workdir / "Team-Mod" / "manifest").iterdir())) == 2


def test_sheet_too_big_for_a_package_is_refused_with_advice(workdir, run_cli):
    write_images_for_two_sheets(workdir / "src")

    with pytest.raises(OSError, match="BC7"):
        run_cli("hpk", "-s", "src", "-t", "Team-Mod")


def test_image_larger_than_a_sheet_is_refused(workdir, run_cli):
    write_image(workdir / "src" / "a.png", size=(4097, 4))

    with pytest.raises(ValueError, match="larger than max size"):
        run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    assert not (workdir / "Team-Mod.pkg").exists()


def test_hulls_are_left_out_by_default(workdir, run_cli):
    write_image(workdir / "src" / "a.png")

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    assert read_sprites("Team-Mod.pkg")["Team-Mod\\a"].hull == []


@pytest.mark.parametrize("margin", [(0, 0, 0, 0), (3, 5, 1, 2)], ids=["no margin", "margin"])
def test_hull_is_centered_on_the_trimmed_sprite(workdir, run_cli, margin):
    left, top, right, bottom = margin
    size = (16 + left + right, 12 + top + bottom)
    write_image(workdir / "src" / "a.png", RED, size, margin)

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--includehulls")

    hull = read_sprites("Team-Mod.pkg")["Team-Mod\\a"].hull
    assert {(p["x"], p["y"]) for p in hull} == {(-8, -6), (7, -6), (7, 5), (-8, 5)}


def test_image_too_thin_for_a_hull_is_still_packed(workdir, run_cli):
    write_image(workdir / "src" / "line.png", RED, (10, 1))

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--includehulls")

    sprite = read_sprites("Team-Mod.pkg")["Team-Mod\\line"]
    assert (sprite.image.size, sprite.hull) == ((10, 1), [])


@pytest.mark.xfail(
    raises=IndexError,
    reason="Hulls cannot be made for images without transparency",
)
def test_image_without_alpha_gets_a_hull(workdir, run_cli):
    write_image(workdir / "src" / "a.png", mode="RGB")

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--includehulls")

    hull = read_sprites("Team-Mod.pkg")["Team-Mod\\a"].hull
    assert {(p["x"], p["y"]) for p in hull} == {(-8, -6), (7, -6), (7, 5), (-8, 5)}


@pytest.mark.parametrize(
    "size, packed_size",
    [((30, 15), (20, 10)), ((31, 16), (21, 11))],
    ids=["exact", "rounded"],
)
def test_lowres_shrinks_sprite_but_keeps_its_size_in_game(workdir, run_cli, size, packed_size):
    original = workdir / "src" / "a.png"
    write_image(original, GREEN, size)
    before = original.read_bytes()

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--lowres")

    sprite = read_sprites("Team-Mod.pkg")["Team-Mod\\a"]
    assert sprite.image.size == packed_size
    assert colors(sprite.image) == {GREEN}
    assert sprite.originalSize == {"x": size[0], "y": size[1]}
    assert sprite.scaleRatio["x"] == pytest.approx(size[0] / packed_size[0])
    assert sprite.scaleRatio["y"] == pytest.approx(size[1] / packed_size[1])
    assert original.read_bytes() == before


def test_details_file_sets_scale_and_hull(workdir, run_cli):
    image = workdir / "src" / "a.png"
    hull = [{"x": -8, "y": 6}, {"x": 8, "y": -6}, {"x": 1, "y": 2}]
    write_image(image)
    write_image_details(image, scaleRatio={"x": 2.0, "y": 1.5}, hull=hull)

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    sprite = read_sprites("Team-Mod.pkg")["Team-Mod\\a"]
    assert sprite.scaleRatio == {"x": 2.0, "y": 1.5}
    assert sprite.originalSize == {"x": 32, "y": 18}
    assert sprite.hull == hull


def test_lowres_shrinks_the_hull_from_the_details_file(workdir, run_cli):
    image = workdir / "src" / "a.png"
    write_image(image, RED, (42, 36), margin=(6, 3, 6, 3))
    write_image_details(
        image,
        hull=[{"x": -15, "y": -15}, {"x": 15, "y": -15}, {"x": 15, "y": 15}],
        topLeft={"x": 6, "y": 3},
        rect={"x": 0, "y": 0, "width": 30, "height": 30},
    )

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--lowres")

    hull = read_sprites("Team-Mod.pkg")["Team-Mod\\a"].hull
    expected = [(-10, -10), (10, -10), (10, 10)]
    assert len(hull) == len(expected)
    for point, (x, y) in zip(hull, expected):
        assert abs(point["x"] - x) <= 1
        assert abs(point["y"] - y) <= 1


def test_lowres_explains_an_incomplete_details_file(workdir, run_cli):
    image = workdir / "src" / "a.png"
    write_image(image)
    write_image_details(image, hull=[{"x": 0, "y": 0}])

    with pytest.raises(ValueError, match="--lowres needs topLeft and rect"):
        run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--lowres")


@on_linux
def test_extracted_sprites_can_be_packed_again(workdir, run_cli):
    first = write_image(workdir / "src" / "GUI" / "a.png", RED, (20, 30), (5, 6, 4, 10))
    second = write_image(workdir / "src" / "b.png", BLUE)
    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "--includehulls")

    run_cli("extract", "Team-Mod.pkg", "-t", "out", "--subtextures")
    folder = workdir / "out" / "textures" / "Team-Mod"
    assert Image.open(folder / "GUI" / "a.png").tobytes() == first.tobytes()
    assert Image.open(folder / "b.png").tobytes() == second.tobytes()

    run_cli("hpk", "-s", folder, "-t", "Team-Again")
    before, after = read_sprites("Team-Mod.pkg"), read_sprites("Team-Again.pkg")
    for name in ("GUI\\a", "b"):
        one, two = before[f"Team-Mod\\{name}"], after[f"Team-Again\\{name}"]
        assert one.image.tobytes() == two.image.tobytes()
        assert (one.topLeft, one.originalSize, one.hull) == (two.topLeft, two.originalSize, two.hull)


@pytest.mark.xfail(
    raises=(AssertionError, FileNotFoundError),
    reason="Using the same source and target folder deletes the source images",
)
def test_source_images_survive_when_target_is_the_same_folder(workdir, run_cli):
    write_image(workdir / "Team-Mod" / "a.png")

    try:
        run_cli("hpk", "-s", "Team-Mod", "-t", "Team-Mod")
    except (SystemExit, ValueError):
        pass

    assert (workdir / "Team-Mod" / "a.png").exists()


@pytest.mark.xfail(
    raises=KeyError,
    reason="A file named like a temporary sheet in the current folder is read as one",
)
def test_unrelated_file_in_current_folder_is_ignored(workdir, run_cli):
    write_image(workdir / "src" / "a.png")
    unrelated = workdir / "Team-Mod1.json"
    unrelated.write_text('{"mine": 1}')

    run_cli("hpk", "-s", "src", "-t", "Team-Mod")

    assert unrelated.read_text() == '{"mine": 1}'
    assert list(read_sprites("Team-Mod.pkg")) == ["Team-Mod\\a"]


@pytest.mark.skipif(sys.platform != "win32", reason="texconv.exe needs Windows")
def test_bc7_codec_compresses_the_sheet(workdir, run_cli):
    write_image(workdir / "src" / "a.png", RED, (64, 64))

    run_cli("hpk", "-s", "src", "-t", "Team-Mod", "-c", "BC7")

    with sggpio.open_package("Team-Mod.pkg", "r") as package:
        (entry,) = package
    assert int.from_bytes(entry.data[10:14], "little") == 28
    width = int.from_bytes(entry.data[14:18], "little")
    height = int.from_bytes(entry.data[18:22], "little")
    assert len(entry.data) == 30 + width * height

    entry.export_file(str(workdir / "sheet.png"))
    pixel = Image.open(workdir / "sheet.png").getpixel((32, 32))
    assert pixel == pytest.approx(RED, abs=4)


@pytest.mark.xfail(
    raises=pytest.fail.Exception,
    reason="When texconv fails, the package is written without BC7 and without an error",
)
def test_bc7_failure_is_reported(workdir, run_cli, monkeypatch):
    monkeypatch.setattr(deppth2, "get_texconv_path", lambda: sys.executable)
    write_image(workdir / "src" / "a.png")

    with pytest.raises(Exception):
        run_cli("hpk", "-s", "src", "-t", "Team-Mod", "-c", "BC7")
