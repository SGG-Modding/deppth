import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

import PIL.Image

from deppth2.entries import Texture3DEntry, import_entry, _build_xnb_v6
from deppth2.sggpio import PackageReader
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


if __name__ == "__main__":
    unittest.main()
