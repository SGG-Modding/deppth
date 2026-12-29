import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import PIL.Image

from deppth2.deppth2 import pack
from deppth2.entries import AtlasEntry, Texture3DEntry, import_entry, _build_xnb_v6
from deppth2.sggpio import PackageReader, PackageWithManifestReader
from deppth2.texpacking import build_atlases_hades
from deppth2.utils import BytesIO as _BytesIO

FX_PKG = Path(r"H:\SteamLibrary\steamapps\common\Hades II\Content\Packages\1080p\Fx.pkg")


def _make_synthetic_lut(size=4):
    voxels = bytearray()
    for z in range(size):
        for y in range(size):
            for x in range(size):
                b = (z * 60) % 256
                g = (y * 60) % 256
                r = (x * 60) % 256
                voxels.extend((b, g, r, 255))
    entry = Texture3DEntry()
    entry.name = "TestLUT"
    entry._build_texture3d_xnb(size, size, size, bytes(voxels))
    return entry


class TestTexture3DLUTSupport(unittest.TestCase):
    def test_synthetic_lut_xnb_png_cube_roundtrip(self):
        orig = _make_synthetic_lut(4)
        with tempfile.TemporaryDirectory() as tmp:
            # .xnb round-trip
            xnb_path = os.path.join(tmp, "lut.xnb")
            orig.export_file(xnb_path)
            reimp_xnb = Texture3DEntry()
            reimp_xnb.import_file(xnb_path)
            self.assertEqual(reimp_xnb.data, orig.data)

            # .lut.png strip round-trip
            png_path = os.path.join(tmp, "lut.lut.png")
            orig.export_file(png_path)
            with PIL.Image.open(png_path) as im:
                self.assertEqual(im.size, (16, 4))
            reimp_png = Texture3DEntry()
            reimp_png.import_file(png_path)
            self.assertEqual(reimp_png.data, orig.data)

            # .cube round-trip
            cube_path = os.path.join(tmp, "lut.cube")
            orig.export_file(cube_path)
            reimp_cube = Texture3DEntry()
            reimp_cube.import_file(cube_path)
            self.assertEqual(reimp_cube.data, orig.data)

    def test_extract_default_lut_format_is_png(self):
        orig = _make_synthetic_lut(4)
        with tempfile.TemporaryDirectory() as tmp:
            orig.extract(tmp)
            default_png = Path(tmp) / "textures" / "3d" / "TestLUT.lut.png"
            self.assertTrue(default_png.exists(), "Expected default extract() to write .lut.png")
            reimp_png = Texture3DEntry()
            reimp_png.import_file(str(default_png))
            self.assertEqual(reimp_png.data, orig.data)

            cube_dir = os.path.join(tmp, "cube_out")
            orig.extract(cube_dir, lut_format="cube")
            cube_path = Path(cube_dir) / "textures" / "3d" / "TestLUT.cube"
            self.assertTrue(cube_path.exists(), "Expected extract(lut_format='cube') to write .cube")
            reimp_cube = Texture3DEntry()
            reimp_cube.import_file(str(cube_path))
            self.assertEqual(reimp_cube.data, orig.data)

            xnb_dir = os.path.join(tmp, "xnb_out")
            orig.extract(xnb_dir, lut_format="xnb")
            xnb_path = Path(xnb_dir) / "textures" / "3d" / "TestLUT.xnb"
            self.assertTrue(xnb_path.exists(), "Expected extract(lut_format='xnb') to write .xnb")
            reimp_xnb = Texture3DEntry()
            reimp_xnb.import_file(str(xnb_path))
            self.assertEqual(reimp_xnb.data, orig.data)

    def test_invalid_inputs_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Non-cubic .cube export
            non_cubic = Texture3DEntry()
            non_cubic.name = "RectLUT"
            non_cubic._build_texture3d_xnb(4, 4, 2, b"\x00\x00\x00\xff" * (4 * 4 * 2))
            with self.assertRaises(ValueError):
                non_cubic.export_file(os.path.join(tmp, "rect.cube"))

            # Missing LUT_3D_SIZE
            bad_cube = os.path.join(tmp, "missing_size.cube")
            Path(bad_cube).write_text("0.0 0.0 0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(bad_cube)

            # Wrong RGB triple count
            short_cube = os.path.join(tmp, "short.cube")
            Path(short_cube).write_text("LUT_3D_SIZE 2\n0.0 0.0 0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(short_cube)

            # Bad PNG strip width (not multiple of height)
            bad_png = os.path.join(tmp, "bad.lut.png")
            PIL.Image.new("RGBA", (10, 4)).save(bad_png)
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(bad_png)

    def test_extract_fallback_and_lut_format_validation(self):
        valid = _make_synthetic_lut(4)
        valid.name = "ValidLUT"

        bad_fmt = Texture3DEntry()
        bad_fmt.name = "NonBgraLUT"
        inner = _BytesIO()
        inner.write_int(6, 'little')  # non-BGRA
        inner.write_int(4, 'little')
        inner.write_int(4, 'little')
        inner.write_int(4, 'little')
        inner.write_int(16, 'little')
        inner.write(b'\x00' * 16)
        bad_fmt.data = _build_xnb_v6(inner.getvalue())
        bad_fmt.size = len(bad_fmt.data)

        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                bad_fmt.extract(tmp)
                valid.extract(tmp)
            self.assertTrue((Path(tmp) / "textures" / "3d" / "NonBgraLUT.xnb").exists())
            self.assertTrue((Path(tmp) / "textures" / "3d" / "ValidLUT.lut.png").exists())
            self.assertIn("falling back to .xnb", stderr.getvalue())

            # Explicit cube format must still raise on unsupported entry
            with self.assertRaises(NotImplementedError):
                bad_fmt.extract(tmp, lut_format="cube")

            # Invalid lut_format values
            for bad_val in (None, "invalid", 123):
                with self.assertRaises(ValueError):
                    valid.extract(tmp, lut_format=bad_val)

    def test_strict_xnb_header_and_payload_validation(self):
        for raw in (b"XNB", b"XNBw\x06", b"XXXX\x06\x00\x00\x00\x00\x00"):
            e = Texture3DEntry()
            e.data = raw
            with self.assertRaises(ValueError):
                e._parse_xnb_texture3d()

        # Zero and negative dimensions
        for dims in ((0, 4, 4), (4, -1, 4), (4, 4, 0)):
            inner = _BytesIO()
            inner.write_int(0, 'little')
            for d in dims:
                inner.write_int(d, 'little')
            inner.write_int(0, 'little')
            e = Texture3DEntry()
            e.data = _build_xnb_v6(inner.getvalue())
            with self.assertRaises(ValueError):
                e._parse_xnb_texture3d()

        # Negative and huge numbytes
        for numbytes in (-4, 99999999):
            inner = _BytesIO()
            inner.write_int(0, 'little')
            inner.write_int(2, 'little')
            inner.write_int(2, 'little')
            inner.write_int(2, 'little')
            inner.write_int(numbytes, 'little')
            e = Texture3DEntry()
            e.data = _build_xnb_v6(inner.getvalue())
            with self.assertRaises(ValueError):
                e._parse_xnb_texture3d()

    def test_strict_png_and_cube_import_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            png_path = os.path.join(tmp, "ok.lut.png")
            PIL.Image.new("RGBA", (16, 4)).save(png_path)
            for bad_w in (0, -1):
                with self.assertRaises(ValueError):
                    Texture3DEntry().import_file(png_path, width=bad_w)
            for bad_d in (0, -1):
                with self.assertRaises(ValueError):
                    Texture3DEntry().import_file(png_path, depth=bad_d)

            bare_size = os.path.join(tmp, "bare_size.cube")
            Path(bare_size).write_text("LUT_3D_SIZE\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(bare_size)

            dup_size = os.path.join(tmp, "dup_size.cube")
            Path(dup_size).write_text("LUT_3D_SIZE 1\nLUT_3D_SIZE 1\n0.0 0.0 0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(dup_size)

            for bad_val in ("nan", "inf", "-inf"):
                nf_cube = os.path.join(tmp, f"nonfinite_{bad_val}.cube")
                Path(nf_cube).write_text(f"LUT_3D_SIZE 1\n{bad_val} 0.0 0.0\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    Texture3DEntry().import_file(nf_cube)

    def test_uppercase_xnb_import_and_size(self):
        orig = _make_synthetic_lut(4)
        with tempfile.TemporaryDirectory() as tmp:
            xnb_path = os.path.join(tmp, "UPPER.XNB")
            orig.export_file(xnb_path)
            reimp = Texture3DEntry()
            reimp.import_file(xnb_path)
            self.assertEqual(reimp.data, orig.data)
            self.assertEqual(reimp.size, len(reimp.data))

    def test_duplicate_basename_extract_unique_lut_png(self):
        a = _make_synthetic_lut(4)
        b = _make_synthetic_lut(4)
        a.name = "dirA\\SameLUT"
        b.name = "dirB\\SameLUT"
        with tempfile.TemporaryDirectory() as tmp:
            a.extract(tmp)
            b.extract(tmp)
            out_dir = Path(tmp) / "textures" / "3d"
            files = sorted(p.name for p in out_dir.iterdir())
            self.assertEqual(len(files), 2)
            self.assertTrue(all(name.endswith(".lut.png") for name in files), files)

    def test_import_entry_dispatch_texture3d(self):
        orig = _make_synthetic_lut(4)
        with tempfile.TemporaryDirectory() as tmp:
            png_path = os.path.join(tmp, "SomeLUT.lut.png")
            cube_path = os.path.join(tmp, "SomeLUT.cube")
            orig.export_file(png_path)
            orig.export_file(cube_path)
            self.assertIsInstance(import_entry(png_path), Texture3DEntry)
            self.assertIsInstance(import_entry(cube_path), Texture3DEntry)

    def test_xnb_v5_truncated_fallback_and_huge_num(self):
        # Truncated XNB v5 header (no type reader count) should fall back to .xnb in extract()
        trunc_v5 = Texture3DEntry()
        trunc_v5.name = "TruncV5LUT"
        trunc_v5.data = b"XNBw\x05\x00\x0a\x00\x00\x00"
        trunc_v5.size = len(trunc_v5.data)
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                trunc_v5.extract(tmp)
            self.assertTrue((Path(tmp) / "textures" / "3d" / "TruncV5LUT.xnb").exists())
            self.assertIn("falling back to .xnb", stderr.getvalue())

        # Huge type reader count encoded as 7-bit int should fail fast with ValueError
        huge_io = _BytesIO()
        huge_io.write(b"XNBw\x05\x00\x0f\x00\x00\x00")
        huge_io.write_7bit_encoded_int(999999999)
        huge_v5 = Texture3DEntry()
        huge_v5.data = huge_io.getvalue()
        with self.assertRaises(ValueError):
            huge_v5._parse_xnb_texture3d()

    def test_round2_cube_strict_validation_and_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Extra token on LUT_3D_SIZE
            extra_tok = os.path.join(tmp, "extra_tok.cube")
            Path(extra_tok).write_text("LUT_3D_SIZE 1 garbage\n0.0 0.0 0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(extra_tok)

            # Unrecognized / garbage line
            garbage = os.path.join(tmp, "garbage.cube")
            Path(garbage).write_text("LUT_3D_SIZE 1\nGARBAGE LINE\n0.0 0.0 0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(garbage)

            # Non-default DOMAIN_MIN / DOMAIN_MAX
            bad_min = os.path.join(tmp, "bad_min.cube")
            Path(bad_min).write_text("LUT_3D_SIZE 1\nDOMAIN_MIN 0.1 0.0 0.0\n0.0 0.0 0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(bad_min)

            bad_max = os.path.join(tmp, "bad_max.cube")
            Path(bad_max).write_text("LUT_3D_SIZE 1\nDOMAIN_MAX 1.0 2.0 1.0\n0.0 0.0 0.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                Texture3DEntry().import_file(bad_max)

            # UTF-8 BOM valid file
            bom_cube = os.path.join(tmp, "bom.cube")
            Path(bom_cube).write_text(
                "TITLE \"BOM Test\"\nLUT_3D_SIZE 1\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n0.0 0.5 1.0\n",
                encoding="utf-8-sig",
            )
            e = Texture3DEntry()
            e.import_file(bom_cube)
            _, w, h, d, _ = e._parse_xnb_texture3d()
            self.assertEqual((w, h, d), (1, 1, 1))

    def test_round2_png_width_depth_type_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            png_path = os.path.join(tmp, "ok.lut.png")
            PIL.Image.new("RGBA", (16, 4)).save(png_path)
            for bad in (2.0, True, False):
                with self.assertRaises(ValueError):
                    Texture3DEntry().import_file(png_path, width=bad)
                with self.assertRaises(ValueError):
                    Texture3DEntry().import_file(png_path, depth=bad)

    def test_round2_dotfile_cube_and_bare_xnb_export(self):
        # import_entry('.cube') must dispatch to Texture3DEntry._import_cube, not raise NotImplementedError
        with self.assertRaises(FileNotFoundError):
            import_entry(".cube")

        # export_file('bare.xnb') must succeed when dirname is empty
        orig = _make_synthetic_lut(2)
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                orig.export_file("bare.xnb")
                self.assertTrue((Path(tmp) / "bare.xnb").exists())
                self.assertEqual((Path(tmp) / "bare.xnb").read_bytes(), orig.data)
            finally:
                os.chdir(old_cwd)

    def test_round3_xnb_v5_long_reader_name(self):
        # XNB v5 with 148-byte assembly-qualified reader name encoded with 7-bit length
        reader_name = "Microsoft.Xna.Framework.Content.Texture3DReader, " + ("A" * 99)
        self.assertEqual(len(reader_name), 148)
        v5_io = _BytesIO()
        v5_io.write(b"XNBw\x05\x00")
        v5_io.write_int(0, 'little')  # placeholder file length
        v5_io.write_7bit_encoded_int(1)  # 1 type reader
        v5_io.write_string_7b(reader_name)
        v5_io.write_int(0, 'little')  # reader version
        v5_io.write_7bit_encoded_int(0)  # shared resource count
        v5_io.write_7bit_encoded_int(1)  # primary asset reader index
        # Minimal 1x1x1 BGRA Texture3D payload
        v5_io.write_int(0, 'little')  # surface format BGRA
        v5_io.write_int(1, 'little')  # width
        v5_io.write_int(1, 'little')  # height
        v5_io.write_int(1, 'little')  # depth
        v5_io.write_int(4, 'little')  # numbytes
        v5_io.write(b"\x10\x20\x30\xff")
        e = Texture3DEntry()
        e.data = v5_io.getvalue()
        fmt, w, h, d, imgbytes = e._parse_xnb_texture3d()
        self.assertEqual((fmt, w, h, d), (0, 1, 1, 1))
        self.assertEqual(imgbytes, b"\x10\x20\x30\xff")

    def test_round3_dotfile_export_import(self):
        orig = _make_synthetic_lut(2)
        with tempfile.TemporaryDirectory() as tmp:
            for ext in (".xnb", ".cube", ".png"):
                path = os.path.join(tmp, ext)
                orig.export_file(path)
                self.assertTrue(os.path.exists(path), f"Expected dotfile {ext} export to exist")
                reimp = Texture3DEntry()
                reimp.import_file(path)
                self.assertEqual(reimp.data, orig.data, f"Dotfile {ext} round-trip mismatch")

    def test_round3_huge_varint_no_int_max_str_digits(self):
        # 5000-byte 0xff varint exceeds Python's int_max_str_digits if formatted into ValueError
        huge_io = _BytesIO()
        huge_io.write(b"XNBw\x05\x00\x00\x00\x00\x00")
        huge_io.write(b"\xff" * 5000)
        huge_io.write(b"\x01")
        e = Texture3DEntry()
        e.data = huge_io.getvalue()
        with self.assertRaises(ValueError) as ctx:
            e._parse_xnb_texture3d()
        self.assertEqual(str(ctx.exception), "Invalid XNB v5 type reader count")

    @unittest.skipUnless(FX_PKG.exists(), "Hades II Fx.pkg not found")
    def test_fx_texture3d_lut_roundtrip_png_and_cube(self):
        with PackageReader(str(FX_PKG)) as reader:
            lut_32 = None
            lut_16 = None
            for entry in reader:
                if entry.typeName != "texture3d":
                    continue
                _, w, h, d, _ = entry._parse_xnb_texture3d()
                if (w, h, d) == (32, 32, 32) and lut_32 is None:
                    lut_32 = entry
                elif (w, h, d) == (16, 16, 16) and lut_16 is None:
                    lut_16 = entry
                if lut_32 and lut_16:
                    break

        self.assertIsNotNone(lut_32, "Expected at least one 32x32x32 Texture3D LUT in Fx.pkg")
        self.assertIsNotNone(lut_16, "Expected at least one 16x16x16 Texture3D LUT in Fx.pkg")

        with tempfile.TemporaryDirectory() as tmp:
            for orig in (lut_32, lut_16):
                base = os.path.basename(orig.name)
                _, w, h, d, imgbytes = orig._parse_xnb_texture3d()

                # Horizontal strip RGBA PNG round-trip: byte-identical
                png_path = os.path.join(tmp, f"{base}.lut.png")
                orig.export_file(png_path)
                with PIL.Image.open(png_path) as im:
                    self.assertEqual(im.size, (w * d, h))

                reimp_png = Texture3DEntry()
                reimp_png.name = orig.name
                reimp_png.import_file(png_path)
                self.assertEqual(reimp_png.data, orig.data, f"PNG LUT round-trip mismatch for {base}")

                # .cube round-trip: RGB byte-identical; full XNB byte-identical if alpha is all 255
                cube_path = os.path.join(tmp, f"{base}.cube")
                orig.export_file(cube_path)
                reimp_cube = Texture3DEntry()
                reimp_cube.name = orig.name
                reimp_cube.import_file(cube_path)

                alpha_all_255 = all(imgbytes[i + 3] == 255 for i in range(0, len(imgbytes), 4))
                if alpha_all_255:
                    self.assertEqual(reimp_cube.data, orig.data, f".cube LUT round-trip mismatch for {base}")
                else:
                    _, rw, rh, rd, rbytes = reimp_cube._parse_xnb_texture3d()
                    self.assertEqual((rw, rh, rd), (w, h, d))
                    for i in range(0, len(imgbytes), 4):
                        self.assertEqual(rbytes[i:i + 3], imgbytes[i:i + 3])

    def test_pack_lut_only_and_bc7_skips_missing_atlases(self):
        lut_a = _make_synthetic_lut(4)
        lut_b = _make_synthetic_lut(4)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            lut_dir = src / "textures" / "3d"
            lut_dir.mkdir(parents=True)
            lut_a.export_file(str(lut_dir / "Alpha.lut.png"))
            lut_b.export_file(str(lut_dir / "Beta.cube"))
            lut_a.export_file(str(lut_dir / "Gamma.xnb"))
            out_pkg = str(Path(tmp) / "lut_only.pkg")

            # No manifest/ and no textures/atlases/; BC7 must skip texconv cleanly
            pack(str(src), out_pkg, codec="BC7")

            with PackageReader(out_pkg) as reader:
                entries = list(reader)
            self.assertEqual(len(entries), 3)
            self.assertTrue(all(isinstance(e, Texture3DEntry) for e in entries))
            self.assertEqual([e.name for e in entries], ["Alpha", "Beta", "Gamma"])
            self.assertTrue(all(e.typeCode == b"\xAA" for e in entries))
            self.assertEqual(entries[0].data, lut_a.data)
            self.assertEqual(entries[1].data, lut_b.data)
            self.assertEqual(entries[2].data, lut_a.data)

    def test_pack_mixed_atlas_and_lut_and_entries_filter(self):
        lut_keep = _make_synthetic_lut(4)
        lut_skip = _make_synthetic_lut(2)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            (src / "manifest").mkdir(parents=True)
            (src / "textures" / "atlases").mkdir(parents=True)
            (src / "textures" / "3d").mkdir(parents=True)

            # Minimal 2D atlas PNG + manifest JSON
            PIL.Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(src / "textures" / "atlases" / "Sheet0.png")
            atlas = AtlasEntry()
            atlas.version = 4
            atlas.name = "bin/Win/Atlases/Sheet0"
            atlas.referencedTextureName = atlas.name
            atlas.isReference = True
            atlas.subAtlases = [{
                "name": "TestMod\\sprite",
                "rect": {"x": 0, "y": 0, "width": 8, "height": 8},
                "topLeft": {"x": 0, "y": 0},
                "originalSize": {"x": 8, "y": 8},
                "scaleRatio": {"x": 1.0, "y": 1.0},
                "isMulti": False,
                "isMip": False,
                "isAlpha8": False,
                "hull": [],
            }]
            atlas.export_file(str(src / "manifest" / "Sheet0.atlas.json"))

            lut_keep.export_file(str(src / "textures" / "3d" / "KeepLUT.lut.png"))
            lut_skip.export_file(str(src / "textures" / "3d" / "SkipLUT.cube"))

            mixed_pkg = str(Path(tmp) / "mixed.pkg")
            pack(str(src), mixed_pkg)
            with PackageWithManifestReader(mixed_pkg) as reader:
                entries = list(reader)
            types = [e.typeName for e in entries]
            self.assertIn("texture", types)
            self.assertEqual(types.count("texture3d"), 2)
            lut_names = sorted(e.name for e in entries if e.typeName == "texture3d")
            self.assertEqual(lut_names, ["KeepLUT", "SkipLUT"])

            # Filter with *entries glob
            filtered_pkg = str(Path(tmp) / "filtered.pkg")
            pack(str(src), filtered_pkg, "Keep*")
            with PackageReader(filtered_pkg) as reader:
                filtered_entries = list(reader)
            self.assertEqual(len(filtered_entries), 1)
            self.assertEqual(filtered_entries[0].typeName, "texture3d")
            self.assertEqual(filtered_entries[0].name, "KeepLUT")

    def test_pack_duplicate_lut_stem_raises(self):
        lut = _make_synthetic_lut(2)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            lut_dir = src / "textures" / "3d"
            lut_dir.mkdir(parents=True)
            lut.export_file(str(lut_dir / "Foo.lut.png"))
            lut.export_file(str(lut_dir / "Foo.cube"))
            with self.assertRaises(ValueError):
                pack(str(src), str(Path(tmp) / "dup.pkg"))

            src_ci = Path(tmp) / "src_ci"
            lut_dir_ci = src_ci / "textures" / "3d"
            lut_dir_ci.mkdir(parents=True)
            lut.export_file(str(lut_dir_ci / "MyLut.lut.png"))
            lut.export_file(str(lut_dir_ci / "mylut.cube"))
            with self.assertRaises(ValueError):
                pack(str(src_ci), str(Path(tmp) / "dup_ci.pkg"))

    def test_pack_malformed_lut_fails_closed(self):
        good_lut = _make_synthetic_lut(2)
        with tempfile.TemporaryDirectory() as tmp:
            src_cube = Path(tmp) / "src_cube"
            (src_cube / "textures" / "3d").mkdir(parents=True)
            good_lut.export_file(str(src_cube / "textures" / "3d" / "AAA_Good.lut.png"))
            (src_cube / "textures" / "3d" / "ZZZ_Bad.cube").write_text("LUT_3D_SIZE 2\n0 0 0\n", encoding="utf-8")
            out_cube = Path(tmp) / "bad_cube.pkg"
            with self.assertRaises(ValueError):
                pack(str(src_cube), str(out_cube))
            self.assertFalse(out_cube.exists())
            self.assertFalse(Path(f"{out_cube}_manifest").exists())

            src_png = Path(tmp) / "src_png"
            (src_png / "textures" / "3d").mkdir(parents=True)
            good_lut.export_file(str(src_png / "textures" / "3d" / "AAA_Good.lut.png"))
            PIL.Image.new("RGBA", (10, 4)).save(src_png / "textures" / "3d" / "ZZZ_Bad.lut.png")
            out_png = Path(tmp) / "bad_png.pkg"
            with self.assertRaises(ValueError):
                pack(str(src_png), str(out_png))
            self.assertFalse(out_png.exists())
            self.assertFalse(Path(f"{out_png}_manifest").exists())

            src_xnb = Path(tmp) / "src_xnb"
            (src_xnb / "textures" / "3d").mkdir(parents=True)
            good_lut.export_file(str(src_xnb / "textures" / "3d" / "AAA_Good.lut.png"))
            (src_xnb / "textures" / "3d" / "ZZZ_Bad.xnb").write_bytes(b"NOT_AN_XNB_FILE")
            out_xnb = Path(tmp) / "bad_xnb.pkg"
            with self.assertRaises(ValueError):
                pack(str(src_xnb), str(out_xnb))
            self.assertFalse(out_xnb.exists())
            self.assertFalse(Path(f"{out_xnb}_manifest").exists())

    def test_pack_empty_lut_dir_without_manifest_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            (src / "textures" / "3d").mkdir(parents=True)
            out_pkg = Path(tmp) / "empty.pkg"
            with self.assertRaises(ValueError):
                pack(str(src), str(out_pkg))
            self.assertFalse(out_pkg.exists())
            self.assertFalse(Path(f"{out_pkg}_manifest").exists())

    def test_lut_symlinks_rejected(self):
        lut = _make_synthetic_lut(2)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            lut_dir = src / "textures" / "3d"
            lut_dir.mkdir(parents=True)
            lut.export_file(str(lut_dir / "Link.lut.png"))

            with patch("deppth2.deppth2.os.path.islink", return_value=True):
                with self.assertRaises(ValueError):
                    pack(str(src), str(Path(tmp) / "sym_pack.pkg"))

            with patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaises(ValueError):
                    build_atlases_hades(str(src), os.path.join(tmp, "TestAuthor-SymMod"), deppth2_pack=True)

    def test_hadespack_lut_only_and_mixed_lowres(self):
        lut_png = _make_synthetic_lut(4)
        lut_cube = _make_synthetic_lut(4)
        lut_xnb = _make_synthetic_lut(2)
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)

                # LUT-only source
                lut_only_src = Path(tmp) / "lut_only_src"
                (lut_only_src / "textures" / "3d").mkdir(parents=True)
                (lut_only_src / "3d").mkdir(parents=True)
                lut_png.export_file(str(lut_only_src / "OnlyPng.lut.png"))
                lut_cube.export_file(str(lut_only_src / "OnlyCube.cube"))
                lut_xnb.export_file(str(lut_only_src / "3d" / "OnlyXnb.xnb"))

                lut_only_target = os.path.join(tmp, "TestAuthor-LutOnly")
                build_atlases_hades(str(lut_only_src), lut_only_target, deppth2_pack=True)

                with PackageReader(lut_only_target + ".pkg") as reader:
                    entries = list(reader)
                self.assertEqual([e.name for e in entries], ["OnlyCube", "OnlyPng", "OnlyXnb"])
                self.assertTrue(all(e.typeCode == b"\xAA" for e in entries))

                # Mixed 2D sprite + LUTs with lowres=True
                mixed_src = Path(tmp) / "mixed_src"
                (mixed_src / "GUI").mkdir(parents=True)
                (mixed_src / "textures" / "3d").mkdir(parents=True)
                PIL.Image.new("RGBA", (30, 30), (0, 255, 0, 255)).save(mixed_src / "GUI" / "icon.png")
                lut_png.export_file(str(mixed_src / "MixedPng.lut.png"))
                lut_cube.export_file(str(mixed_src / "MixedCube.cube"))
                # Stray PNG under textures/3d/ must be excluded from 2D atlas packing
                PIL.Image.new("RGBA", (12, 12), (0, 0, 255, 255)).save(mixed_src / "textures" / "3d" / "ignore_me.png")

                mixed_target = os.path.join(tmp, "TestAuthor-MixedMod")
                build_atlases_hades(str(mixed_src), mixed_target, deppth2_pack=True, lowres=True)

                with PackageWithManifestReader(mixed_target + ".pkg") as reader:
                    entries = list(reader)
                    manifest_subnames = [
                        sub["name"]
                        for m in reader.manifest.values()
                        for sub in m.subAtlases
                    ]
                # Only the 2D GUI sprite should be in the manifest
                self.assertEqual(manifest_subnames, ["TestAuthor-MixedMod\\GUI\\icon"])
                lut_entries = [e for e in entries if e.typeName == "texture3d"]
                self.assertEqual([e.name for e in lut_entries], ["MixedCube", "MixedPng"])
                # Verify lowres=True did NOT downscale LUT dimensions
                for lut_entry in lut_entries:
                    _, w, h, d, _ = lut_entry._parse_xnb_texture3d()
                    self.assertEqual((w, h, d), (4, 4, 4))
                self.assertEqual(lut_entries[1].data, lut_png.data)

                # Duplicate LUT stems across folders must raise ValueError
                dup_src = Path(tmp) / "dup_src"
                (dup_src / "a").mkdir(parents=True)
                (dup_src / "b").mkdir(parents=True)
                lut_png.export_file(str(dup_src / "a" / "Same.lut.png"))
                lut_cube.export_file(str(dup_src / "b" / "Same.cube"))
                with self.assertRaises(ValueError):
                    build_atlases_hades(str(dup_src), os.path.join(tmp, "TestAuthor-DupMod"), deppth2_pack=True)

                # Case-insensitive duplicate LUT stems must raise and preserve pre-existing target_dir sentinel
                dup_ci_src = Path(tmp) / "dup_ci_src"
                (dup_ci_src / "a").mkdir(parents=True)
                (dup_ci_src / "b").mkdir(parents=True)
                lut_png.export_file(str(dup_ci_src / "a" / "MyLut.lut.png"))
                lut_png.export_file(str(dup_ci_src / "b" / "mylut.lut.png"))
                dup_ci_target = Path(tmp) / "TestAuthor-DupCiMod"
                dup_ci_target.mkdir()
                sentinel = dup_ci_target / "sentinel.txt"
                sentinel.write_text("keep me", encoding="utf-8")
                with self.assertRaises(ValueError):
                    build_atlases_hades(str(dup_ci_src), str(dup_ci_target), deppth2_pack=True)
                self.assertTrue(sentinel.exists())
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep me")

                # Empty source_dir must raise ValueError without wiping target_dir
                empty_src = Path(tmp) / "empty_src"
                empty_src.mkdir()
                with self.assertRaises(ValueError):
                    build_atlases_hades(str(empty_src), str(dup_ci_target), deppth2_pack=True)
                self.assertTrue(sentinel.exists())

                # Malformed LUT must raise ValueError without wiping pre-existing target_dir sentinel
                bad_hpk_src = Path(tmp) / "bad_hpk_src"
                (bad_hpk_src / "3d").mkdir(parents=True)
                (bad_hpk_src / "3d" / "Broken.cube").write_text("LUT_3D_SIZE 2\n0.0 0.0 0.0\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    build_atlases_hades(str(bad_hpk_src), str(dup_ci_target), deppth2_pack=True)
                self.assertTrue(sentinel.exists())
                self.assertFalse(Path(str(dup_ci_target) + ".pkg").exists())
            finally:
                os.chdir(old_cwd)

    def test_pack_symlink_dir_and_non_lut_symlink(self):
        lut = _make_synthetic_lut(2)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            lut_dir = src / "textures" / "3d"
            lut_dir.mkdir(parents=True)
            lut.export_file(str(lut_dir / "Valid.lut.png"))
            (lut_dir / "notes.txt").write_text("ignore", encoding="utf-8")

            # Symlinked textures/3d directory itself must raise ValueError
            real_islink = os.path.islink
            with unittest.mock.patch("deppth2.deppth2.os.path.islink", side_effect=lambda p: os.path.normpath(str(p)) == os.path.normpath(str(lut_dir)) or real_islink(p)):
                with self.assertRaises(ValueError):
                    pack(str(src), str(Path(tmp) / "symdir.pkg"))

            # Non-LUT symlink inside textures/3d/ is ignored (matches find_lut_files)
            notes_path = os.path.normpath(str(lut_dir / "notes.txt"))
            with unittest.mock.patch("deppth2.deppth2.os.path.islink", side_effect=lambda p: os.path.normpath(str(p)) == notes_path or real_islink(p)):
                out_pkg = Path(tmp) / "nonlut_sym.pkg"
                pack(str(src), str(out_pkg))
                with PackageReader(str(out_pkg)) as reader:
                    self.assertEqual([e.name for e in reader], ["Valid"])

    def test_export_cube_sanitizes_title(self):
        lut = _make_synthetic_lut(2)
        lut.name = 'Bad"\nLUT_3D_SIZE 99\n#'
        with tempfile.TemporaryDirectory() as tmp:
            cube_path = Path(tmp) / "sanitized.cube"
            lut.export_file(str(cube_path))
            reimp = Texture3DEntry()
            reimp.import_file(str(cube_path))
            self.assertEqual(reimp.data, lut.data)

    def test_hadespack_invalid_target_guid_exits_nonzero(self):
        from deppth2 import cli

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            target = Path(tmp) / "NoHyphenTarget"

            with self.assertRaises(ValueError) as ctx:
                build_atlases_hades(str(src), str(target), deppth2_pack=True)
            self.assertIn("ThunderstoreTeamName-Modname", str(ctx.exception))
            self.assertFalse(Path(f"{target}.pkg").exists())

            stderr_buf = io.StringIO()
            with patch("sys.argv", ["deppth2", "hpk", "-s", str(src), "-t", str(target)]), \
                 redirect_stderr(stderr_buf):
                with self.assertRaises(SystemExit) as exit_ctx:
                    cli.main()
            self.assertEqual(exit_ctx.exception.code, 1)
            output = stderr_buf.getvalue()
            self.assertIn("ThunderstoreTeamName-Modname", output)
            self.assertNotIn("Traceback", output)


if __name__ == "__main__":
    unittest.main()
