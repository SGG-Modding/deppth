import io
import os
import sys
import tempfile
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

from deppth2 import cli
from deppth2 import deppth2 as d2
from deppth2 import sggpio


class TestDeprecatePatch(unittest.TestCase):
    def test_deppth2_patch_emits_deprecation_warning(self):
        with mock.patch("deppth2.deppth2.os.replace") as mock_replace:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                with self.assertRaises(FileNotFoundError):
                    d2.patch("dummy.pkg")
        mock_replace.assert_not_called()
        self.assertTrue(any(issubclass(w.category, DeprecationWarning) for w in caught))
        self.assertIn("deprecated", str(caught[0].message).lower())

    def test_sggpio_patch_emits_deprecation_warning(self):
        with mock.patch("deppth2.sggpio.os.replace") as mock_replace:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                with self.assertRaises(FileNotFoundError):
                    sggpio.patch("dummy.pkg")
        mock_replace.assert_not_called()
        self.assertTrue(any(issubclass(w.category, DeprecationWarning) for w in caught))
        self.assertIn("deprecated", str(caught[0].message).lower())

    def test_cli_patch_prints_deprecation_notice(self):
        stderr = io.StringIO()
        args = SimpleNamespace(package="dummy.pkg", patches=[])
        with mock.patch("deppth2.cli.patch") as mock_patch, redirect_stderr(stderr):
            cli.cli_patch(args)
        mock_patch.assert_called_once()
        self.assertIn("deprecated", stderr.getvalue().lower())

    def test_cli_help_marks_patch_deprecated(self):
        stdout = io.StringIO()
        with mock.patch.object(sys, "argv", ["deppth2", "--help"]), redirect_stdout(stdout):
            with self.assertRaises(SystemExit) as ctx:
                cli.main()
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("DEPRECATED", stdout.getvalue())

    def test_cli_patch_subcommand_help_marks_deprecated(self):
        for cmd in (["deppth2", "patch", "--help"], ["deppth2", "pt", "--help"]):
            with self.subTest(cmd=cmd):
                stdout = io.StringIO()
                with mock.patch.object(sys, "argv", cmd), redirect_stdout(stdout):
                    with self.assertRaises(SystemExit) as ctx:
                        cli.main()
                self.assertEqual(ctx.exception.code, 0)
                self.assertIn("[DEPRECATED]", stdout.getvalue())

    def test_manifestless_patch_leaves_pkg_intact(self):
        for patch_fn in (d2.patch, sggpio.patch):
            for manifest_is_dir in (False, True):
                with self.subTest(patch_fn=patch_fn.__module__, manifest_is_dir=manifest_is_dir):
                    with tempfile.TemporaryDirectory() as tmpdir:
                        pkg_path = os.path.join(tmpdir, "sample.pkg")
                        with open(pkg_path, "wb") as f:
                            f.write(b"original")
                        if manifest_is_dir:
                            os.mkdir(f"{pkg_path}_manifest")
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore", DeprecationWarning)
                            with self.assertRaises(FileNotFoundError):
                                patch_fn(pkg_path)
                        self.assertTrue(os.path.exists(pkg_path))
                        self.assertFalse(os.path.exists(f"{pkg_path}.old"))
                        with open(pkg_path, "rb") as f:
                            self.assertEqual(f.read(), b"original")


if __name__ == "__main__":
    unittest.main()
