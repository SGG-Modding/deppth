import struct

import lz4.block
import pytest
from builders import (
    atlas,
    include,
    read_package,
    spine,
    sub_atlas,
    texture,
    texture3d,
    texture_of_entry_size,
    write_package,
    xnb_bytes,
)

from deppth2 import compression, sggpio
from deppth2.entries import AtlasEntry, BinkEntry

COMPRESSORS = ["uncompressed", "lz4"]

ATLAS_FIELDS = (
    b"\x7f\xb1\x77\x6b"
    + struct.pack(">ii", 4, 1)
    + b"\x0bPack\\sprite"
    + struct.pack(">8i", 1, 2, 30, 40, 5, 6, 70, 80)
    + struct.pack(">2f", 1.5, 0.5)
    + b"\x05"
    + struct.pack(">i4i", 2, -15, 20, 15, -20)
    + b"\xdd\x02T0"
)


@pytest.mark.parametrize("compressor", COMPRESSORS)
def test_every_writable_entry_type_survives(tmp_path, small_chunks, compressor):
    path = tmp_path / "a.pkg"
    write_package(
        path,
        [texture("T0"), texture3d("Lut"), include("Other"), spine("Hero"), atlas("T1")],
        compressor,
    )

    tex, lut, inc, hero, atl = read_package(path)

    assert (tex.name, tex.data) == ("T0", xnb_bytes())
    assert (lut.name, lut.data) == ("Lut", b"voxels")
    assert inc.name == "Other"
    assert (hero.name, hero.version) == ("Hero", 1)
    assert (hero.spineAtlas, hero.spineData) == ("atlas text", "spine text")
    assert (atl.name, atl.subAtlases) == ("T1", [sub_atlas()])


@pytest.mark.parametrize(
    "compressor",
    [
        "lz4",
        pytest.param(
            "uncompressed",
            marks=pytest.mark.xfail(
                raises=KeyError,
                reason="Uncompressed packages with several chunks cannot be read",
            ),
        ),
    ],
)
def test_entries_in_several_chunks_keep_order_and_data(tmp_path, small_chunks, compressor):
    path = tmp_path / "a.pkg"
    expected = [(f"T{i}", bytes([i]) * 900) for i in range(20)]
    write_package(path, [texture(name, data) for name, data in expected], compressor)

    assert [(e.name, e.data) for e in read_package(path)] == expected


def test_full_size_chunks_are_readable(tmp_path):
    path = tmp_path / "a.pkg"
    expected = [(f"T{i}", bytes([i]) * 0x1800000) for i in range(2)]
    write_package(path, [texture(name, data) for name, data in expected])

    assert [(e.name, e.data) for e in read_package(path)] == expected


@pytest.mark.parametrize(
    "bytes_below_limit",
    [
        13,
        12,
        5,
        4,
        3,
        2,
        1,
        pytest.param(
            0,
            marks=pytest.mark.xfail(
                raises=lz4.block.LZ4BlockError,
                reason="An entry of exactly one chunk is written but cannot be read",
            ),
        ),
    ],
)
def test_entry_near_chunk_limit_is_readable(tmp_path, small_chunks, bytes_below_limit):
    path = tmp_path / "a.pkg"
    big = texture_of_entry_size("Big", small_chunks - bytes_below_limit)
    write_package(path, [include("before"), big, include("after")])

    result = read_package(path)

    assert [e.name for e in result] == ["before", "Big", "after"]
    assert result[1].data == big.data


def test_entry_spanning_several_chunks_is_readable(tmp_path, small_chunks):
    path = tmp_path / "a.pkg"
    data = bytes(range(256)) * 50
    path.write_bytes(
        b"\x00\x00\x00\x07"
        + b"\xad\x02T0"
        + struct.pack(">i", len(data))
        + data
        + b"\xcc\x05after"
        + b"\xff"
    )

    big, after = read_package(path)

    assert (big.name, big.data, after.name) == ("T0", data, "after")


def test_entry_over_chunk_limit_is_refused_with_advice(tmp_path, small_chunks):
    big = texture_of_entry_size("Big", small_chunks + 1)

    with pytest.raises(OSError, match="BC7"):
        write_package(tmp_path / "a.pkg", [big])


@pytest.mark.parametrize("version", [5, 7], ids="version {}".format)
@pytest.mark.parametrize("compressor, code", [("uncompressed", 0x00), ("lz4", 0x20)], ids=["uncompressed", "lz4"])
def test_header_has_the_compression_code_and_version(tmp_path, small_chunks, compressor, code, version):
    path = tmp_path / "a.pkg"
    with sggpio.open_package(str(path), "w", compressor=compressor, version=version):
        pass

    assert path.read_bytes()[:4] == bytes([code, 0, 0, version])
    with sggpio.open_package(str(path), "r") as package:
        assert package.version == version
        assert list(package) == []


def test_textures_and_includes_have_the_expected_bytes(tmp_path, small_chunks):
    path = tmp_path / "a.pkg"
    write_package(path, [texture("T0", b"abc"), include("Other")], "uncompressed")

    assert path.read_bytes() == (
        b"\x00\x00\x00\x07"
        b"\xad\x02T0\x00\x00\x00\x03abc"
        b"\xcc\x05Other"
        b"\xff"
    )


def test_written_atlas_has_the_expected_bytes(tmp_path, small_chunks):
    path = tmp_path / "a.pkg_manifest"
    write_package(path, [atlas("T0")], "uncompressed")

    written = path.read_bytes()

    assert written[:5] == b"\x00\x00\x00\x07\xde"
    assert written[9:] == ATLAS_FIELDS + b"\xff"


def test_atlas_is_readable_from_known_bytes(tmp_path):
    path = tmp_path / "a.pkg_manifest"
    path.write_bytes(b"\x00\x00\x00\x07\xde\x00\x00\x00\x00" + ATLAS_FIELDS + b"\xff")

    entry = sggpio.load_package(str(path))["T0"]

    assert entry.version == 4
    assert entry.isReference
    assert entry.subAtlases == [sub_atlas()]


@pytest.mark.parametrize(
    "version, lost",
    [
        (0, {"isMulti": False, "isAlpha8": False, "hull": []}),
        (1, {"isMulti": False, "isAlpha8": False, "hull": []}),
        (2, {"isAlpha8": False, "hull": []}),
        (3, {"isAlpha8": False}),
        (4, {}),
    ],
    ids=[f"version {version}" for version in range(5)],
)
def test_older_atlas_versions_drop_only_newer_fields(tmp_path, small_chunks, version, lost):
    path = tmp_path / "a.pkg"
    write_package(path, [atlas("T0", version=version)])

    (entry,) = read_package(path)

    assert entry.version == version
    assert entry.subAtlases == [sub_atlas(**lost)]


def test_atlas_keeps_its_included_texture(tmp_path, small_chunks):
    path = tmp_path / "a.pkg"
    entry = AtlasEntry()
    entry.version = 4
    entry.subAtlases = [sub_atlas()]
    entry.isReference = False
    entry.includedTexture = texture("Inside")
    write_package(path, [entry, include("after")])

    result, after = read_package(path)

    assert not result.isReference
    assert (result.name, result.includedTexture.data) == ("Inside", xnb_bytes())
    assert after.name == "after"


def test_manifest_is_copied_with_package(tmp_path, small_chunks):
    first, second = str(tmp_path / "a.pkg"), str(tmp_path / "b.pkg")
    with sggpio.open_package(first, "wm") as package:
        for name in ("T0", "T1"):
            entry = texture(name)
            entry.manifest_entry = atlas(name, [sub_atlas(f"Pack\\{name}")])
            package.write_entry_with_manifest(entry)

    with sggpio.open_package(first, "rm") as source, sggpio.open_package(second, "wm") as target:
        for entry in source:
            target.write_entry_with_manifest(entry)

    with sggpio.open_package(second, "rm") as package:
        names = [(e.name, e.manifest_entry.subAtlases[0]["name"]) for e in package]
    assert names == [("T0", "Pack\\T0"), ("T1", "Pack\\T1")]


def test_package_without_manifest_file_is_readable(tmp_path, small_chunks):
    path = tmp_path / "a.pkg"
    write_package(path, [texture("T0")])

    with sggpio.open_package(str(path), "rm") as package:
        assert package.manifest is None
        assert [(e.name, e.manifest_entry) for e in package] == [("T0", None)]


@pytest.mark.xfail(
    raises=AttributeError,
    reason="A texture with no atlas cannot be written with its manifest",
)
def test_texture_without_atlas_can_be_written(tmp_path, small_chunks):
    path = str(tmp_path / "a.pkg")
    with sggpio.open_package(path, "wm") as package:
        package.write_entry_with_manifest(texture("T0"))

    assert [e.name for e in read_package(path)] == ["T0"]


@pytest.mark.xfail(
    raises=lz4.block.LZ4BlockError,
    reason="A stored chunk in a compressed package is read as compressed",
)
def test_stored_chunk_in_compressed_package_is_readable(tmp_path, small_chunks):
    path = tmp_path / "a.pkg"
    chunk = b"\xcc\x05Other\xff".ljust(small_chunks - 4, b"\x00")
    path.write_bytes(b"\x20\x00\x00\x07" + b"\x00" + chunk)

    assert [e.name for e in read_package(path)] == ["Other"]


@pytest.mark.xfail(
    raises=KeyError,
    reason="Spine text length counts characters instead of bytes",
)
def test_spine_text_keeps_its_accents(tmp_path, small_chunks):
    path = tmp_path / "a.pkg"
    write_package(path, [spine("Hero", data="caf\u00e9 noir")])

    assert read_package(path)[0].spineData == "caf\u00e9 noir"


def test_bink_reference_is_readable(tmp_path):
    path = tmp_path / "a.pkg"
    path.write_bytes(b"\x00\x00\x00\x07" + b"\xbb\x01\x05Intro" + b"\xff")

    (entry,) = read_package(path)

    assert (entry.name, entry.isAlpha) == ("Intro", True)


@pytest.mark.xfail(
    raises=AssertionError,
    reason="Writing a Bink reference writes only its type code",
)
def test_bink_reference_survives(tmp_path, small_chunks):
    path = tmp_path / "a.pkg"
    entry = BinkEntry()
    entry.name = "Intro"
    entry.isAlpha = True
    entry.scaling = 1.0
    write_package(path, [entry, include("after")])

    assert [e.name for e in read_package(path)] == ["Intro", "after"]


@pytest.mark.xfail(
    raises=NameError,
    reason="A missing lzf module is reported as a NameError",
)
def test_missing_lzf_module_is_explained(tmp_path, small_chunks, monkeypatch):
    monkeypatch.delattr(compression, "lzf", raising=False)
    path = tmp_path / "a.pkg"
    path.write_bytes(b"\x40\x00\x00\x05" + b"\x01\x00\x00\x00\x01x")

    with pytest.raises(ImportError, match="lzf"):
        read_package(path)


def test_name_longer_than_255_characters_is_refused(tmp_path, small_chunks):
    with pytest.raises(Exception, match="String exceeds maximum length"):
        write_package(tmp_path / "a.pkg", [include("x" * 256)])


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"mode": "a"}, "Invalid mode"),
        ({"mode": "w", "compressor": "zip"}, "Invalid compressor"),
        ({"mode": "w", "version": 6}, "Invalid version"),
    ],
    ids=["mode", "compressor", "version"],
)
def test_open_package_refuses_bad_arguments(tmp_path, arguments, message):
    path = tmp_path / "a.pkg"

    with pytest.raises(ValueError, match=message):
        sggpio.open_package(str(path), **arguments)

    assert not path.exists()
