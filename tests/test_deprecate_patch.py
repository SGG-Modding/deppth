import io
import sys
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
        with mock.patch("deppth2.deppth2.os.replace", side_effect=FileNotFoundError):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                with self.assertRaises(FileNotFoundError):
                    d2.patch("dummy.pkg")
        self.assertTrue(any(issubclass(w.category, DeprecationWarning) for w in caught))
        self.assertIn("deprecated", str(caught[0].message).lower())

    def test_sggpio_patch_emits_deprecation_warning(self):
        with mock.patch("deppth2.sggpio.os.replace", side_effect=FileNotFoundError):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                with self.assertRaises(FileNotFoundError):
                    sggpio.patch("dummy.pkg")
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


if __name__ == "__main__":
    unittest.main()
