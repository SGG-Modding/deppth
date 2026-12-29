import json
import struct
from types import SimpleNamespace

from PIL import Image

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


def write_image(path, color=(200, 0, 0, 255), size=(16, 12), margin=(0, 0, 0, 0), mode="RGBA"):
    left, top, right, bottom = margin
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste(color, (left, top, size[0] - right, size[1] - bottom))
    image = image.convert(mode)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return image


def write_image_details(image_path, **details):
    image_path.with_suffix(".json").write_text(json.dumps(details))


def decode_bgra_texture(entry):
    image_format, width, height, _, length = struct.unpack_from("<5i", entry.data, 10)
    assert image_format == 0
    return Image.frombytes("RGBA", (width, height), entry.data[30 : 30 + length], "raw", "BGRA")


def read_sprites(path):
    sprites = {}
    with sggpio.open_package(str(path), "rm") as package:
        for entry in package:
            sheet = decode_bgra_texture(entry)
            for details in entry.manifest_entry.subAtlases:
                rect = details["rect"]
                box = (
                    rect["x"],
                    rect["y"],
                    rect["x"] + rect["width"],
                    rect["y"] + rect["height"],
                )
                name = details["name"].replace("/", "\\")
                assert name not in sprites
                sprites[name] = SimpleNamespace(
                    sheet=entry.name, box=box, image=sheet.crop(box), **details
                )
    return sprites
