import os
import tempfile
import unittest
from pathlib import Path

import PIL.Image

from deppth2.entries import Texture3DEntry
from deppth2.sggpio import PackageReader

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
