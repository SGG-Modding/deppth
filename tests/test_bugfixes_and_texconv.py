import json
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

TEST_PKG_ENV = os.environ.get("DEPPTH2_TEST_PKG")
TEST_PKG = Path(TEST_PKG_ENV) if TEST_PKG_ENV else None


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
            os.mkdir(os.path.join(tmp, "DirOnly.dds"))
            self.assertIsNone(d2._find_atlas_image(tmp, "DirOnly"))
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
                mock_open.return_value.__enter__.return_value.size = (4, 4)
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

    def test_do_texconv_missing_executable_raises_file_not_found_and_cli_exits_cleanly(self):
        import io
        from contextlib import redirect_stderr
        from deppth2 import cli

        with mock.patch("deppth2.deppth2.subprocess.run", side_effect=FileNotFoundError(2, "No such file")):
            with self.assertRaises(FileNotFoundError) as ctx:
                d2.do_texconv("src_dir", "BC7_UNORM", target_dir="out_dir")
        self.assertIn("texconv", str(ctx.exception).lower())

        with tempfile.TemporaryDirectory() as tmp:
            out_pkg = os.path.join(tmp, "out.pkg")
            stderr_buf = io.StringIO()
            with mock.patch("sys.argv", ["deppth2", "pack", "-s", tmp, "-t", out_pkg, "-c", "BC7"]), \
                 mock.patch("deppth2.deppth2.subprocess.run", side_effect=FileNotFoundError(2, "No such file")), \
                 redirect_stderr(stderr_buf):
                with self.assertRaises(SystemExit) as exit_ctx:
                    cli.main()
        self.assertEqual(exit_ctx.exception.code, 1)
        output = stderr_buf.getvalue()
        self.assertIn("texconv", output.lower())
        self.assertNotIn("Traceback", output)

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

    def test_compression_truncated_chunk_flag_raises_eof(self):
        proc = _Lz4ChunkProcessor()
        with self.assertRaises(EOFError):
            proc.read_chunk(ExtBytesIO(b""), 4)
        with self.assertRaises(EOFError):
            proc.skip_chunk(ExtBytesIO(b""), 4)

    def test_compression_truncated_size_and_payload_raise_eof(self):
        proc = _Lz4ChunkProcessor()
        for raw in (b"\x01", b"\x01\x02\x03"):
            with self.assertRaises(EOFError):
                proc.read_chunk(ExtBytesIO(raw), 4)
            with self.assertRaises(EOFError):
                proc.skip_chunk(ExtBytesIO(raw), 4)
        with self.assertRaises(EOFError):
            proc.read_chunk(ExtBytesIO(b"\x00ab"), 4)
        with self.assertRaises(EOFError):
            proc.read_chunk(ExtBytesIO(b"\x01" + struct.pack(">i", 10) + b"ab"), 4)
        with self.assertRaises(ValueError):
            proc.read_chunk(ExtBytesIO(b"\x01" + struct.pack(">i", -1)), 4)
        with self.assertRaises(ValueError):
            proc.skip_chunk(ExtBytesIO(b"\x01" + struct.pack(">i", -1)), 4)

    def test_pack_subtextures_relative_dirs_and_include_hulls(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "src_rel"))
            PIL.Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(
                os.path.join(tmp, "src_rel", "sprite.png")
            )

            prev_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                d2.pack_subtextures("src_rel", "out_rel", "TestAtlas", width=64, height=64)
                atlas_path = os.path.join("out_rel", "manifest", "TestAtlas0.atlas.json")
                with open(atlas_path, "r", encoding="utf-8") as f:
                    atlas = json.load(f)
                self.assertEqual(atlas["subAtlases"][0]["name"], os.path.join("TestAtlas", "sprite"))

                d2.pack_subtextures(
                    "src_rel", "out_hulls", "TestAtlas", width=64, height=64, include_hulls=True
                )
                hull_atlas_path = os.path.join("out_hulls", "manifest", "TestAtlas0.atlas.json")
                with open(hull_atlas_path, "r", encoding="utf-8") as f:
                    hull_atlas = json.load(f)
                self.assertEqual(hull_atlas["subAtlases"][0]["name"], os.path.join("TestAtlas", "sprite"))
            finally:
                os.chdir(prev_cwd)

    def test_find_atlas_image_missing_and_skips_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(d2._find_atlas_image(tmp, "Missing"))
            self.assertIsNone(d2._find_atlas_image(os.path.join(tmp, "no_such_dir"), "Missing"))
            os.mkdir(os.path.join(tmp, "Atlas0.dds"))
            png_path = os.path.join(tmp, "Atlas0.png")
            Path(png_path).write_bytes(b"png")
            self.assertEqual(d2._find_atlas_image(tmp, "Atlas0"), png_path)

    def test_pack_subtextures_signature_and_restores_cwd_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "textures")
            target_dir = os.path.join(tmp, "out")
            os.makedirs(src_dir)
            PIL.Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(os.path.join(src_dir, "sprite.png"))

            prev_cwd = os.getcwd()
            try:
                d2.pack_subtextures(src_dir, target_dir, "TestAtlas", width=64, height=64)
                self.assertEqual(os.getcwd(), prev_cwd)
                self.assertTrue(os.path.exists(os.path.join(target_dir, "manifest", "TestAtlas0.atlas.json")))

                with mock.patch("deppth2.texpacking.transform_atlas", side_effect=RuntimeError("boom")):
                    with self.assertRaises(RuntimeError):
                        d2.pack_subtextures(src_dir, target_dir, "TestAtlas", width=64, height=64)
                self.assertEqual(os.getcwd(), prev_cwd)
            finally:
                os.chdir(prev_cwd)

    def test_hpk_trailing_separator_on_target_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "images")
            out_dir = os.path.join(tmp, "TrailingSepPkg")
            os.makedirs(src_dir)
            PIL.Image.new("RGBA", (8, 8), (0, 255, 0, 255)).save(os.path.join(src_dir, "icon.png"))

            build_atlases_hades(src_dir, out_dir + os.sep, deppth2_pack=True, include_hulls=False, codec="RGBA")
            self.assertTrue(os.path.exists(f"{out_dir}.pkg"))
            self.assertTrue(os.path.exists(f"{out_dir}.pkg_manifest"))

    def test_dds_import_validates_header_and_uses_context_manager(self):
        with tempfile.TemporaryDirectory() as tmp:
            short_dds = os.path.join(tmp, "short.dds")
            Path(short_dds).write_bytes(b"DDS " + b"\x00" * 10)
            bad_magic_dds = os.path.join(tmp, "bad_magic.dds")
            Path(bad_magic_dds).write_bytes(b"NOT!" + b"\x00" * 144)

            entry = TextureEntry()
            for bad_path in (short_dds, bad_magic_dds):
                with mock.patch("PIL.Image.open") as mock_open:
                    mock_open.return_value.__enter__.return_value.size = (4, 4)
                    with self.assertRaises(ValueError):
                        entry._create_inner_xnb_dds(bad_path)
                    mock_open.return_value.__exit__.assert_called_once()

    def test_entry_export_writes_subclass_type_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            atlas = AtlasEntry()
            atlas.name = "bin/Win/Atlases/TestAtlas"
            atlas.version = 4
            atlas.isReference = True
            atlas.referencedTextureName = atlas.name
            atlas.subAtlases = []

            entry_path = os.path.join(tmp, "test.entry")
            atlas.export_file(entry_path)
            self.assertEqual(Path(entry_path).read_bytes()[:1], AtlasEntry.typeCode)

    def test_synthetic_pkg_ls_and_extract_subtextures(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "images")
            out_dir = os.path.join(tmp, "SynthMod-Pack")
            os.makedirs(src_dir)
            PIL.Image.new("RGBA", (16, 16), (0, 128, 255, 255)).save(os.path.join(src_dir, "hero.png"))

            build_atlases_hades(src_dir, out_dir, deppth2_pack=True, include_hulls=False, codec="RGBA")
            pkg_path = f"{out_dir}.pkg"

            lines = []
            d2.list_contents(pkg_path, logger=lines.append)
            self.assertTrue(any("hero" in line for line in lines))

            ex_dir = os.path.join(tmp, "extracted")
            d2.extract(pkg_path, ex_dir, subtextures=True)
            pngs = list((Path(ex_dir) / "textures").rglob("*.png"))
            self.assertEqual(len(pngs), 1)

    @unittest.skipUnless(TEST_PKG and TEST_PKG.exists(), "DEPPTH2_TEST_PKG not set or missing")
    def test_env_pkg_ls_and_extract_subtextures_compat(self):
        lines = []
        d2.list_contents(str(TEST_PKG), logger=lines.append)
        self.assertGreater(len(lines), 0)

        with tempfile.TemporaryDirectory() as tmp:
            ex_dir = os.path.join(tmp, "envpkg")
            d2.extract(str(TEST_PKG), ex_dir, subtextures=True)
            pngs = list((Path(ex_dir) / "textures").rglob("*.png"))
            self.assertGreater(len(pngs), 0)


if __name__ == "__main__":
    unittest.main()
