"""The package is the converter only, and a copy without the checkout says so instead of failing obscurely."""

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


if __name__ == "__main__":
    unittest.main()
