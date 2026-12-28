import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deppth2 import deppth2 as d2
from deppth2.entries import (
    TextureEntry,
    _build_xnb_v6,
    _parse_xnb_v6_or_v5_header,
    _safe_rel_path,
    build_dds_header,
    parse_dds_header,
)
from deppth2.sggpio import PackageReader, PackageWriter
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
            (28, 8, 8, 3, b"\x11" * 96),  # 64 + 16 + 16
            (6, 8, 8, 2, b"\x22" * 80),   # 64 + 16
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

    def test_dds_payload_length_validation(self):
        cases = [
            (28, 8, 8, 3, 96),   # BC7: 64 + 16 + 16
            (6, 8, 8, 2, 80),    # BC3: 64 + 16
            (0, 4, 4, 2, 80),    # BGRA: 64 + 16
            (27, 4, 4, 2, 40),   # LA: 32 + 8
            (12, 4, 4, 2, 20),   # A8: 16 + 4
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for fmt, w, h, mips, expected_len in cases:
                hdr = build_dds_header(fmt, w, h, mips)
                for bad_len in (0, expected_len - 1):
                    dds_path = os.path.join(tmp, f"bad_{fmt}_{bad_len}.dds")
                    with open(dds_path, "wb") as f:
                        f.write(hdr + b"\x00" * bad_len)
                    entry = TextureEntry()
                    with self.assertRaises(ValueError):
                        entry.import_file(dds_path)

    def test_parse_dds_header_strict_validation(self):
        # 0 / huge dimensions
        for w, h in ((0, 4), (4, 0), (0x80000000, 4), (4, 0x80000000)):
            hdr = bytearray(build_dds_header(0, 4, 4, 1))
            struct.pack_into("<II", hdr, 12, h, w)
            with self.assertRaises(ValueError):
                parse_dds_header(bytes(hdr))

        # Bad mip counts (with _DDSD_MIPMAPCOUNT set)
        for bad_mips in (0, 5):  # max(8, 8).bit_length() == 4
            hdr = bytearray(build_dds_header(0, 8, 8, 2))
            struct.pack_into("<I", hdr, 28, bad_mips)
            with self.assertRaises(ValueError):
                parse_dds_header(bytes(hdr))

        # DX10 non-2D resource_dimension
        hdr = bytearray(build_dds_header(28, 4, 4, 1))
        struct.pack_into("<I", hdr, 132, 2)  # TEXTURE1D
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(hdr))

        # DX10 array_size != 1
        hdr = bytearray(build_dds_header(28, 4, 4, 1))
        struct.pack_into("<I", hdr, 140, 2)
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(hdr))

        # DX10 cubemap misc_flag (0x4)
        hdr = bytearray(build_dds_header(28, 4, 4, 1))
        struct.pack_into("<I", hdr, 136, 0x4)
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(hdr))

        # Invalid LA masks
        hdr = bytearray(build_dds_header(27, 4, 4, 1))
        struct.pack_into("<I", hdr, 92, 0x000F)  # wrong r_mask
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(hdr))

        hdr = bytearray(build_dds_header(27, 4, 4, 1))
        struct.pack_into("<I", hdr, 104, 0x0F00)  # wrong a_mask
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(hdr))

        # Invalid A8 mask
        hdr = bytearray(build_dds_header(12, 4, 4, 1))
        struct.pack_into("<I", hdr, 104, 0x00)
        with self.assertRaises(ValueError):
            parse_dds_header(bytes(hdr))

    def test_build_dds_header_strict_validation(self):
        with self.assertRaises(ValueError):
            build_dds_header(0, 0, 4, 1)
        with self.assertRaises(ValueError):
            build_dds_header(0, 4, 0, 1)
        with self.assertRaises(ValueError):
            build_dds_header(0, 4, 4, 0)
        with self.assertRaises(ValueError):
            build_dds_header(0, 0x40000000, 1, 1)  # pitch = 0x100000000 > uint32
        with self.assertRaises(ValueError):
            build_dds_header(0, 0x80000000, 4, 1)
        with self.assertRaises(ValueError):
            build_dds_header(0, 4, 0x80000000, 1)
        with self.assertRaises(ValueError):
            build_dds_header(0, 0x100000000, 4, 1)
        with self.assertRaises(ValueError):
            build_dds_header(0, 8, 8, 99)

    def test_xnb_header_and_payload_validation(self):
        # Short header
        with self.assertRaises(ValueError):
            _parse_xnb_v6_or_v5_header(b"XNBw\x06")

        # Bad magic
        with self.assertRaises(ValueError):
            _parse_xnb_v6_or_v5_header(b"XXXX\x06\x00\x00\x00\x00\x00")

        # Truncated v5 header
        with self.assertRaises(ValueError):
            _parse_xnb_v6_or_v5_header(b"XNBw\x05\x00\x0a\x00\x00\x00")

        # Excessive v5 type reader count
        with self.assertRaises(ValueError):
            _parse_xnb_v6_or_v5_header(b"XNBw\x05\x00\x0b\x00\x00\x00\x10")

        # Truncated v5 7-bit varint (continuation bit set, EOF)
        for bad_v5 in (
            b"XNBw\x05\x00\x0b\x00\x00\x00\x80",                 # num varint truncated
            b"XNBw\x05\x00\x0c\x00\x00\x00\x01\x80",             # reader name_len varint truncated
            b"XNBw\x05\x00\x0c\x00\x00\x00\x01\x10ab",           # reader name_len exceeds remaining
            b"XNBw\x05\x00\x11\x00\x00\x00\x01\x01a\x00\x00\x00\x00\x80",  # shared resource varint truncated
            b"XNBw\x05\x00\x12\x00\x00\x00\x01\x01a\x00\x00\x00\x00\x00\x80",  # asset type index varint truncated
        ):
            with self.assertRaises(ValueError):
                _parse_xnb_v6_or_v5_header(bad_v5)

        # Negative numbytes
        inner = ExtBytesIO()
        inner.write_int(0, 'little')
        inner.write_int(4, 'little')
        inner.write_int(4, 'little')
        inner.write_int(1, 'little')
        inner.write_int(-1, 'little')
        entry = TextureEntry()
        entry.data = _build_xnb_v6(inner.getvalue())
        with self.assertRaises(ValueError):
            entry._parse_xnb_texture2d()

        # Truncated payload (declared 64, only 10 present)
        inner = ExtBytesIO()
        inner.write_int(0, 'little')
        inner.write_int(4, 'little')
        inner.write_int(4, 'little')
        inner.write_int(1, 'little')
        inner.write_int(64, 'little')
        inner.write(b"\x00" * 10)
        entry.data = _build_xnb_v6(inner.getvalue())
        with self.assertRaises(ValueError):
            entry._parse_xnb_texture2d()

    def test_safe_rel_path_and_atlases_prefix(self):
        self.assertEqual(_safe_rel_path(r"..\GR2\foo.tex"), os.path.join("GR2", "foo.tex"))
        self.assertEqual(_safe_rel_path("C:/Windows/foo"), os.path.join("Windows", "foo"))
        for bad in ("", "/", "\\", "..", "../..", "C:/"):
            with self.assertRaises(ValueError):
                _safe_rel_path(bad)

        with tempfile.TemporaryDirectory() as tmp:
            # 'atlases_other' must NOT match 'temp/win/atlases'
            e_other = TextureEntry()
            e_other.name = r"temp\win\atlases_other\foo"
            self.assertEqual(
                e_other._extraction_path(tmp),
                os.path.join(tmp, "textures", "3d", "temp", "win", "atlases_other", "foo"),
            )

            # 'temp/win/atlases/foo' SHOULD match atlas directory
            e_atlas = TextureEntry()
            e_atlas.name = r"temp\win\atlases\foo"
            self.assertEqual(
                e_atlas._extraction_path(tmp),
                os.path.join(tmp, "textures", "atlases", "foo"),
            )

            # Traversal segments under temp\win\atlases\ must not escape textures\atlases\
            atlases_dir = os.path.normpath(os.path.join(tmp, "textures", "atlases"))
            for bad_name in (r"temp\win\atlases\..", r"temp\win\atlases\."):
                e_trav = TextureEntry()
                e_trav.name = bad_name
                resolved = os.path.normpath(e_trav._extraction_path(tmp))
                self.assertEqual(os.path.dirname(resolved), atlases_dir)
                self.assertNotIn(os.path.basename(resolved), ("", ".", ".."))

    def test_dds_export_import_without_pillow(self):
        payload = bytes([10, 20, 30, 255] * 16)
        orig = TextureEntry()
        orig.name = "GR2/NoPillow"
        orig.data = _make_xnb_texture2d(0, 4, 4, 1, payload)
        orig.size = len(orig.data)

        with tempfile.TemporaryDirectory() as tmp:
            dds_path = os.path.join(tmp, "no_pillow.dds")
            png_path = os.path.join(tmp, "no_pillow.png")
            with mock.patch.dict(sys.modules):
                sys.modules.pop("PIL.Image", None)
                orig.export_file(dds_path)
                reimp = TextureEntry()
                reimp.import_file(dds_path)
                self.assertEqual(reimp.data, orig.data)

                with self.assertRaises(ImportError):
                    orig.export_file(png_path)
                with self.assertRaises(ImportError):
                    reimp.import_file(png_path)

                # None sentinel in sys.modules must also raise ImportError
                sys.modules["PIL.Image"] = None
                with self.assertRaises(ImportError):
                    orig.export_file(png_path)
                with self.assertRaises(ImportError):
                    reimp.import_file(png_path)

    def test_extract_subtextures_dds_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg_path = os.path.join(tmp, "empty.pkg")
            with PackageWriter(pkg_path):
                pass
            logs = []
            d2.extract(pkg_path, os.path.join(tmp, "out"), subtextures=True, export_dds=True, logger=logs.append)
            self.assertTrue(any("--subtextures flag ignored" in msg for msg in logs))
            self.assertFalse(any("--dds is ignored when extracting subtextures" in msg for msg in logs))


if __name__ == "__main__":
    unittest.main()
