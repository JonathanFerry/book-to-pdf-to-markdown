"""library/settings.py: defaults without a library.toml, and values read from one. Invented paths only."""
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load(home):
    os.environ["BOOKCAP_HOME"] = str(home)
    sys.path.insert(0, str(REPO / "library"))
    sys.modules.pop("settings", None)
    return importlib.import_module("settings")


class Settings(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("BOOKCAP_HOME", None)
        sys.modules.pop("settings", None)

    def test_defaults_without_file(self):
        with tempfile.TemporaryDirectory() as d:
            s = load(d)
            self.assertEqual(s.NOTES, Path(d) / "notes")
            self.assertEqual(s.BOOKS, Path(d) / "books")
            self.assertEqual(s.EXCLUDE, {})
            self.assertEqual(s.OWNER, "the reader")

    def test_values_from_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "library.toml").write_text(
                'owner = "Alex"\nnotes_root = "/x/notes"\n[exclude]\n"book-1" = "duplicate"\n'
                '[sheet_title]\n"book-2" = "Book 2 by A. Author"\n', encoding="utf-8")
            s = load(d)
            self.assertEqual((s.OWNER, s.NOTES), ("Alex", Path("/x/notes")))
            self.assertEqual(s.HIGHLIGHT_NOTES, Path("/x/notes/highlight-notes"))
            self.assertEqual(s.EXCLUDE, {"book-1": "duplicate"})
            self.assertEqual(s.SHEET_TITLE["book-2"], "Book 2 by A. Author")
