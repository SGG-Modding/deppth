import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from deppth2 import deppth2 as d2
from deppth2.entries import (
    TextureEntry,
    _build_xnb_v6,
    build_dds_header,
    parse_dds_header,
)
from deppth2.sggpio import PackageReader
from deppth2.utils import BytesIO as ExtBytesIO

CAT_FAMILIAR_PKG = Path(r"H:\SteamLibrary\steamapps\common\Hades II\Content\Packages\1080p\CatFamiliar.pkg")


def _make_xnb_texture2d(fmt, width, height, mip_count, payload):
    inner = ExtBytesIO()
    inner.write_int(fmt, 'little')
    inner.write_int(width, 'little')
    inner.write_int(height, 'little')
    inner.write_int(mip_count, 'little')
    inner.write_int(len(payload), 'little')
    inner.write(payload)
    return _build_xnb_v6(inner.getvalue())


class TestDX10DDSRoundtrip(unittest.TestCase):
    def test_legacy_and_dx10_roundtrip(self):
        cases = [
            (28, 64, 32, 6, 148),  # BC7 DX10
            (6, 64, 32, 5, 128),   # BC3/DXT5 legacy
            (0, 16, 16, 1, 128),   # BGRA legacy
            (12, 8, 8, 1, 128),    # A8 legacy
            (27, 8, 8, 2, 128),    # LA legacy
        ]
        for fmt, w, h, mips, expected_hdr_len in cases:
            hdr = build_dds_header(fmt, w, h, mips)
            self.assertEqual(len(hdr), expected_hdr_len)
            parsed_fmt, pw, ph, pmips, hdr_size = parse_dds_header(hdr)
            self.assertEqual((parsed_fmt, pw, ph, pmips, hdr_size), (fmt, w, h, mips, expected_hdr_len))

    def test_invalid_dds_rejected(self):
        with self.assertRaises(ValueError):
            parse_dds_header(b"NOT_DDS")

        # Truncated header
        with self.assertRaises(ValueError):
            parse_dds_header(b"DDS " + b"\x00" * 10)

        # Wrong dwSize
        bad_size = bytearray(build_dds_header(0, 4, 4, 1))
        struct.pack_into("<I", bad_size, 4, 100)
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(bad_size))

        # Wrong pfSize
        bad_pf = bytearray(build_dds_header(0, 4, 4, 1))
        struct.pack_into("<I", bad_pf, 76, 16)
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(bad_pf))

        # Truncated DX10 extension
        dx10_trunc = build_dds_header(28, 4, 4, 1)[:136]
        with self.assertRaises(ValueError):
            parse_dds_header(dx10_trunc)

        # Unsupported DXGI format
        bad_dxgi = bytearray(build_dds_header(28, 4, 4, 1))
        struct.pack_into("<I", bad_dxgi, 128, 999)
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(bad_dxgi))

        # Unsupported FourCC
        bad_fcc = bytearray(build_dds_header(6, 4, 4, 1))
        bad_fcc[84:88] = b"DXT1"
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(bad_fcc))

    def test_xnb_dds_export_import_roundtrip(self):
        cases = [
            (28, 8, 8, 3, b"\x11" * 16),
            (6, 8, 8, 2, b"\x22" * 16),
            (0, 4, 4, 1, bytes([10, 20, 30, 255] * 16)),
            (12, 4, 4, 1, bytes(range(16))),
            (27, 4, 4, 1, bytes(range(32))),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for fmt, w, h, mips, payload in cases:
                orig = TextureEntry()
                orig.name = f"GR2/Test_{fmt}"
                orig.data = _make_xnb_texture2d(fmt, w, h, mips, payload)
                orig.size = len(orig.data)

                dds_path = os.path.join(tmp, f"tex_{fmt}.dds")
                orig.export_file(dds_path)

                reimp = TextureEntry()
                reimp.name = orig.name
                reimp.import_file(dds_path)
                self.assertEqual(reimp.data, orig.data)

    @unittest.skipUnless(CAT_FAMILIAR_PKG.exists(), "Hades II CatFamiliar.pkg not found")
    def test_catfamiliar_extract_dds_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg_copy = os.path.join(tmp, "CatFamiliar.pkg")
            shutil.copy2(CAT_FAMILIAR_PKG, pkg_copy)

            ex_dir = os.path.join(tmp, "extracted")
            d2.extract(pkg_copy, ex_dir, export_dds=True)
            gr2_dir = Path(ex_dir) / "textures" / "3d" / "GR2"
            self.assertTrue(gr2_dir.is_dir())
            dds_files = sorted(gr2_dir.glob("*.dds"))
            self.assertGreater(len(dds_files), 0)

            with PackageReader(pkg_copy) as reader:
                orig_entries = {e.name: e for e in reader}

            self.assertEqual(len(dds_files), len(orig_entries))
            for name, orig in orig_entries.items():
                dds_path = Path(ex_dir) / "textures" / "3d" / Path(name.replace("\\", "/") + ".dds")
                self.assertTrue(dds_path.exists(), f"Missing extracted DDS: {dds_path}")
                _, _, _, orig_mips, _ = orig._parse_xnb_texture2d()
                self.assertGreater(orig_mips, 1)

                reimported = TextureEntry()
                reimported.name = orig.name
                reimported.import_file(str(dds_path))
                self.assertEqual(reimported.data, orig.data, f"XNB mismatch for {name}")


if __name__ == "__main__":
    unittest.main()
