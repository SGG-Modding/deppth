import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import PIL.Image

from deppth2 import deppth2 as d2
from deppth2.compression import _Lz4ChunkProcessor
from deppth2.entries import AtlasEntry, Texture3DEntry, TextureEntry
from deppth2.sggpio import PackageReader
from deppth2.texpacking import build_atlases_hades
from deppth2.utils import BytesIO as ExtBytesIO

PONYMENU_PKG = Path(r"G:\Documents\Git\PonyMenu\packages\PonyWarrior-PonyMenu.pkg")


def _make_bc7_dx10_dds(width, height, payload):
    """Build a minimal 148-byte DX10 BC7 DDS for independent unit testing."""
    dw_flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000
    pitch = max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * 16
    header = struct.pack('<7I', 124, dw_flags, height, width, pitch, 0, 1)
    pf = struct.pack('<II4s5I', 32, 0x4, b'DX10', 0, 0, 0, 0, 0)
    caps = struct.pack('<5I', 0x1000, 0, 0, 0, 0)
    dx10 = struct.pack('<5I', 98, 3, 0, 1, 0)
    return b'DDS ' + header + (b'\x00' * 44) + pf + caps + dx10 + payload


class TestBugfixesAndTexconvHardening(unittest.TestCase):
    def test_compression_uncompressed_chunk_flag(self):
        proc = _Lz4ChunkProcessor()
        payload = b"hello world!"
        stream = ExtBytesIO(b"\x00" + payload)
        self.assertEqual(proc.read_chunk(stream, len(payload)), payload)

        skip_stream = ExtBytesIO(b"\x00" + payload + b"END")
        proc.skip_chunk(skip_stream, len(payload))
        self.assertEqual(skip_stream.read(3), b"END")

    def test_entry_type_returns_registered_name(self):
        self.assertEqual(TextureEntry().entry_type(), "texture")
        self.assertEqual(Texture3DEntry().entry_type(), "texture3d")
        self.assertEqual(AtlasEntry().entry_type(), "atlas")

    def test_find_atlas_image_case_insensitive_dds(self):
        with tempfile.TemporaryDirectory() as tmp:
            png_path = os.path.join(tmp, "Atlas0.png")
            dds_path = os.path.join(tmp, "Atlas0.dds")
            Path(png_path).write_bytes(b"png")
            Path(dds_path).write_bytes(b"dds")
            self.assertEqual(d2._find_atlas_image(tmp, "Atlas0"), dds_path)
            self.assertEqual(d2._find_atlas_image(tmp, "atlas0"), dds_path)

    def test_find_atlas_image_falls_back_to_png_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(d2._find_atlas_image(tmp, "Missing"))
            self.assertIsNone(d2._find_atlas_image(os.path.join(tmp, "no_such_dir"), "Missing"))
            png_path = os.path.join(tmp, "OnlyPng.PNG")
            Path(png_path).write_bytes(b"png")
            self.assertEqual(d2._find_atlas_image(tmp, "onlypng"), png_path)

    def test_pack_case_insensitive_dds_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            atlases_dir = os.path.join(tmp, "src", "textures", "atlases")
            manifest_dir = os.path.join(tmp, "src", "manifest")
            os.makedirs(atlases_dir)
            os.makedirs(manifest_dir)

            dds_payload = b"\xAA" * 16
            dds_path = os.path.join(atlases_dir, "TestAtlas.dds")
            Path(dds_path).write_bytes(_make_bc7_dx10_dds(4, 4, dds_payload))

            atlas = AtlasEntry()
            atlas.name = "bin/Win/Atlases/TestAtlas"
            atlas.version = 4
            atlas.isReference = True
            atlas.referencedTextureName = atlas.name
            atlas.subAtlases = []
            atlas.export_file(os.path.join(manifest_dir, "TestAtlas.atlas.json"))

            out_pkg = os.path.join(tmp, "out.pkg")
            with mock.patch("PIL.Image.open") as mock_open:
                mock_open.return_value.size = (4, 4)
                d2.pack(os.path.join(tmp, "src"), out_pkg)

            with PackageReader(out_pkg) as r:
                entries = list(r)
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0].entry_type(), "texture")
                # XNB v6 header (10) + fmt(4) + w(4) + h(4) + mips(4) + numbytes(4) + payload(16)
                self.assertEqual(len(entries[0].data), 30 + len(dds_payload))
                self.assertEqual(entries[0].data[30:], dds_payload)

    def test_do_texconv_uses_check_true(self):
        with mock.patch("deppth2.deppth2.subprocess.run") as mock_run:
            d2.do_texconv("src_dir", "BC7_UNORM", target_dir="out_dir", is3D=False, mip_count=1)
            self.assertTrue(mock_run.call_args.kwargs.get("check"))

    def test_hpk_relaxes_guid_and_isolates_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "images")
            out_dir = os.path.join(tmp, "PlainPackageName")
            cwd_dir = os.path.join(tmp, "cwd")
            os.makedirs(src_dir)
            os.makedirs(cwd_dir)

            img = PIL.Image.new("RGBA", (16, 16), (255, 0, 128, 255))
            img.save(os.path.join(src_dir, "icon.png"))

            prev_cwd = os.getcwd()
            os.chdir(cwd_dir)
            try:
                build_atlases_hades(src_dir, out_dir, deppth2_pack=True, include_hulls=False, codec="RGBA")
            finally:
                os.chdir(prev_cwd)

            self.assertEqual(os.listdir(cwd_dir), [])
            self.assertTrue(os.path.exists(f"{out_dir}.pkg"))
            self.assertTrue(os.path.exists(f"{out_dir}.pkg_manifest"))

    @unittest.skipUnless(PONYMENU_PKG.exists(), "PonyWarrior-PonyMenu.pkg not found")
    def test_ponymenu_ls_and_extract_subtextures_compat(self):
        lines = []
        d2.list_contents(str(PONYMENU_PKG), logger=lines.append)
        self.assertGreater(len(lines), 0)

        with tempfile.TemporaryDirectory() as tmp:
            ex_dir = os.path.join(tmp, "ponymenu")
            d2.extract(str(PONYMENU_PKG), ex_dir, subtextures=True)
            pngs = list((Path(ex_dir) / "textures").rglob("*.png"))
            self.assertGreater(len(pngs), 0)


if __name__ == "__main__":
    unittest.main()
