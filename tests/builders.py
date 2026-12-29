import struct

from deppth2 import sggpio
from deppth2.entries import (
    AtlasEntry,
    IncludePackageEntry,
    SpineEntry,
    Texture3DEntry,
    TextureEntry,
)


def xnb_bytes(width=2, height=2, bgra=b"\x1e\x14\x0a\xff"):
    pixels = bgra * (width * height)
    inner = struct.pack("<5i", 0, width, height, 1, len(pixels)) + pixels
    return b"XNBw\x06\x00" + struct.pack("<i", len(inner) + 10) + inner


def texture(name, data=None, cls=TextureEntry):
    entry = cls()
    entry.name = name
    entry.data = xnb_bytes() if data is None else data
    entry.size = len(entry.data)
    return entry


def texture_of_entry_size(name, entry_size):
    overhead = 1 + 1 + len(name) + 4
    return texture(name, b"z" * (entry_size - overhead))


def texture3d(name, data=b"voxels"):
    return texture(name, data, Texture3DEntry)


def include(name):
    entry = IncludePackageEntry()
    entry.name = name
    return entry


def spine(name, atlas="atlas text", data="spine text"):
    entry = SpineEntry()
    entry.version = 1
    entry.name = name
    entry.spineAtlas = atlas
    entry.spineData = data
    return entry


def sub_atlas(name="Pack\\sprite", **changes):
    result = {
        "name": name,
        "rect": {"x": 1, "y": 2, "width": 30, "height": 40},
        "topLeft": {"x": 5, "y": 6},
        "originalSize": {"x": 70, "y": 80},
        "scaleRatio": {"x": 1.5, "y": 0.5},
        "isMulti": True,
        "isMip": False,
        "isAlpha8": True,
        "hull": [{"x": -15, "y": 20}, {"x": 15, "y": -20}],
    }
    result.update(changes)
    return result


def atlas(name, sub_atlases=None, version=4):
    entry = AtlasEntry()
    entry.name = name
    entry.referencedTextureName = name
    entry.version = version
    entry.isReference = True
    entry.subAtlases = [sub_atlas()] if sub_atlases is None else sub_atlases
    return entry


def write_package(path, entries, compressor="lz4"):
    with sggpio.open_package(str(path), "w", compressor=compressor) as package:
        for entry in entries:
            package.write_entry(entry)


def read_package(path):
    with sggpio.open_package(str(path), "r") as package:
        return list(package)
