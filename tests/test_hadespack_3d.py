import struct
import subprocess
import sys
import tempfile

import pytest
from builders import read_package, write_image
from PIL import Image

RED = (200, 0, 0, 255)
GREEN = (0, 200, 0, 255)

needs_texconv = pytest.mark.skipif(sys.platform != "win32", reason="texconv.exe needs Windows")
needs_python_312 = pytest.mark.xfail(
    sys.version_info < (3, 12),
    raises=TypeError,
    reason="hadespack-3d needs Python 3.12, but the package installs on older versions",
)


def bc7_size(width, height, mip_count):
    total = 0
    for _ in range(mip_count):
        total += ((width + 3) // 4) * ((height + 3) // 4) * 16
        width, height = max(width // 2, 1), max(height // 2, 1)
    return total


def header(entry):
    return struct.unpack_from("<5i", entry.data, 10)


@needs_texconv
@needs_python_312
def test_every_image_becomes_a_bc7_texture_with_mips(workdir, run_cli):
    write_image(workdir / "src/body.png", RED, (64, 32))
    write_image(workdir / "src/Weapons/axe.png", GREEN, (32, 32))

    run_cli("hadespack-3d", "-s", "src", "-t", "Team-Mod")

    entries = {entry.name: entry for entry in read_package("Team-Mod.pkg")}
    assert set(entries) == {"Team-Mod\\body", "Team-Mod\\Weapons\\axe"}
    assert header(entries["Team-Mod\\body"]) == (28, 64, 32, 6, bc7_size(64, 32, 6))
    assert header(entries["Team-Mod\\Weapons\\axe"]) == (28, 32, 32, 6, bc7_size(32, 32, 6))
    for entry in entries.values():
        assert len(entry.data) == 30 + header(entry)[4]


@needs_texconv
@needs_python_312
def test_texture_keeps_its_picture(workdir, run_cli):
    image = Image.new("RGBA", (64, 64), RED)
    image.paste(GREEN, (0, 32, 64, 64))
    (workdir / "src").mkdir()
    image.save("src/body.png")

    run_cli("hadespack-3d", "-s", "src", "-t", "Team-Mod")
    run_cli("extract", "Team-Mod.pkg", "-t", "out")

    (extracted,) = (workdir / "out").rglob("body.png")
    with Image.open(extracted) as result:
        assert result.size == (64, 64)
        assert result.getpixel((10, 10)) == pytest.approx(RED, abs=4)
        assert result.getpixel((10, 50)) == pytest.approx(GREEN, abs=4)


@needs_texconv
@needs_python_312
def test_mip_count_option_sets_the_number_of_mips(workdir, run_cli):
    write_image(workdir / "src/a.png", RED, (16, 16))

    run_cli("hadespack-3d", "-s", "src", "-t", "Team-Mod", "--mip-count", "2")

    (entry,) = read_package("Team-Mod.pkg")
    assert header(entry) == (28, 16, 16, 2, bc7_size(16, 16, 2))


@needs_texconv
@needs_python_312
def test_writes_one_lz4_package_and_keeps_the_source(workdir, run_cli):
    source = workdir / "src/a.png"
    write_image(source, RED, (32, 32))
    before = source.read_bytes()

    run_cli("hadespack-3d", "-s", "src", "-t", "Named.PKG")

    assert sorted(path.name for path in workdir.iterdir()) == ["Named.PKG", "src"]
    assert [path.name for path in (workdir / "src").iterdir()] == ["a.png"]
    assert source.read_bytes() == before
    assert (workdir / "Named.PKG").read_bytes()[:4] == b"\x20\x00\x00\x07"
    assert [entry.name for entry in read_package("Named.PKG")] == ["Named\\a"]


@needs_texconv
@pytest.mark.parametrize("problem", ["no images", "not an image", "too small for the mips"])
def test_conversion_failure_is_reported(workdir, run_cli, problem):
    source = workdir / "src"
    source.mkdir()
    if problem == "not an image":
        (source / "a.png").write_text("text")
    elif problem == "too small for the mips":
        write_image(source / "a.png", RED, (16, 16))

    with pytest.raises(subprocess.CalledProcessError):
        run_cli("hadespack-3d", "-s", "src", "-t", "Team-Mod")

    assert not (workdir / "Team-Mod.pkg").exists()


@pytest.mark.parametrize("mip_count", ["0", "-1"])
def test_mip_count_must_be_positive(workdir, run_cli, mip_count):
    write_image(workdir / "src/a.png")

    with pytest.raises(ValueError, match="mip-count"):
        run_cli("hadespack-3d", "-s", "src", "-t", "Team-Mod", "--mip-count", mip_count)

    assert not (workdir / "Team-Mod.pkg").exists()


@needs_texconv
@pytest.mark.parametrize(
    "size",
    [
        pytest.param((32, 32), marks=needs_python_312, id="success"),
        pytest.param((16, 16), id="failure"),
    ],
)
def test_temporary_files_are_removed(workdir, run_cli, monkeypatch, size):
    temporary = workdir / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    write_image(workdir / "src/a.png", RED, size)

    try:
        run_cli("hadespack-3d", "-s", "src", "-t", "Team-Mod")
    except subprocess.CalledProcessError:
        assert size == (16, 16)
    else:
        assert size == (32, 32)

    assert list(temporary.iterdir()) == []
