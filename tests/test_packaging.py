"""The package is the converter only, and a copy without the checkout says so instead of failing obscurely."""

import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from bookcap import native
from bookcap.util import BookcapError

ROOT = Path(__file__).resolve().parent.parent


class Packaging(unittest.TestCase):
    def test_contrib_is_not_packaged(self):
        cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        find = cfg["tool"]["setuptools"]["packages"]["find"]
        self.assertEqual(find["include"], ["bookcap*"])
        self.assertNotIn("contrib", find["where"])
        self.assertEqual(set(cfg["project"]["scripts"]), {"bookcap"})

    def test_missing_native_source_is_explained(self):
        missing = ROOT / "no-such-dir" / "BookcapNative.swift"
        with (
            mock.patch.object(native, "SRC", missing),
            mock.patch.object(native, "BIN", missing.with_name("bookcap-native")),
            self.assertRaises(BookcapError) as cm,
        ):
            native.ensure_built()
        self.assertIn("checkout", str(cm.exception))


class StartupChecks(unittest.TestCase):
    """Problems that stop a command before it reads or writes anything, with one clear message."""

    def main(self, *argv):
        import contextlib
        import io

        from bookcap import cli

        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(list(argv))
        return code, err.getvalue()

    def test_install_without_checkout_is_refused(self):
        with mock.patch.object(native, "SRC", ROOT / "no-such-dir" / "BookcapNative.swift"):
            code, err = self.main("status")
        self.assertEqual(code, 2)
        self.assertIn("pip install -e", err)

    def test_capture_commands_need_macos(self):
        with mock.patch.object(native, "is_macos", return_value=False):
            code, err = self.main("add-books", "--title", "The Glass Orchard", "--authorized", "my own copy")
            self.assertEqual(code, 2)
            self.assertIn("Apple Books capture requires macOS", err)
            from bookcap import cli

            self.assertIsNone(cli.startup_problem("status"))
            self.assertIsNone(cli.startup_problem("show"))
            self.assertIsNone(cli.startup_problem("batch", "list"))

    def test_converting_needs_macos_and_registers_nothing(self):
        """A PDF, EPUB or photo book can't be converted off macOS (Vision, PDFKit, textutil): refused before it
        is registered, not registered and then FAILED at `run`."""
        from bookcap import library
        from bookcap.config import load_config

        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"BOOKCAP_HOME": home}))
        src = Path(home) / "photos"
        src.mkdir()
        with mock.patch.object(native, "is_macos", return_value=False):
            for argv in (
                ("add-pdf", str(src / "a.pdf"), "--title", "The Glass Orchard"),
                ("add-epub", str(src / "a.epub"), "--title", "The Glass Orchard"),
                ("add-photos", str(src), "--title", "The Glass Orchard"),
                ("run", "glass"),
                ("redo", "glass", "--stage", "ocr"),
                ("batch", "add", str(src / "batch.toml")),
            ):
                code, err = self.main(*argv)
                self.assertEqual(code, 2, argv)
                self.assertIn("converting books requires macOS", err)
                self.assertIn(f"`{argv[0] if argv[0] != 'batch' else 'batch add'}` can't run here", err)
            self.assertEqual(list(library.all_books(load_config())), [])


if __name__ == "__main__":
    unittest.main()
