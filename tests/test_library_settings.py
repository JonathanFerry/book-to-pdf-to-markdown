"""contrib/library/settings.py: defaults without a library.toml, and values read from one. Invented paths only."""

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load(home):
    os.environ["BOOKCAP_HOME"] = str(home)
    sys.path.insert(0, str(REPO / "contrib" / "library"))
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
            self.assertEqual((s.MASTER_NAME, s.NOTES_SKIP_DIRS), ("Markdown: Book Summaries", []))
            self.assertEqual(s.TEXT_FILE.name, "library-text.example.toml")
            self.assertIn("the reader's highlights (2)", s.text("highlights_intro", count=2))

    def test_cache_lives_in_the_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load(d).CACHE, Path(d) / "library-cache")  # a second workspace never shares it
            (Path(d) / "library.toml").write_text('cache = "/x/cache"\n', encoding="utf-8")
            self.assertEqual(load(d).CACHE, Path("/x/cache"))

    def test_values_from_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "library.toml").write_text(
                'owner = "Alex"\nnotes_root = "/x/notes"\n[exclude]\n"book-1" = "duplicate"\n'
                '[sheet_title]\n"book-2" = "Book 2 by A. Author"\n',
                encoding="utf-8",
            )
            s = load(d)
            self.assertEqual((s.OWNER, s.NOTES), ("Alex", Path("/x/notes")))
            self.assertEqual(s.HIGHLIGHT_NOTES, Path("/x/notes/highlight-notes"))
            self.assertEqual(s.EXCLUDE, {"book-1": "duplicate"})
            self.assertEqual(s.SHEET_TITLE["book-2"], "Book 2 by A. Author")

    def test_structure_ok(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load(d).STRUCTURE_OK, {})
            (Path(d) / "library.toml").write_text(
                '[structure_ok]\n"book-1: no back matter after p. 30" = "the text ends there"\n', encoding="utf-8"
            )
            self.assertEqual(load(d).STRUCTURE_OK, {"book-1: no back matter after p. 30": "the text ends there"})


class AcceptedChecks(unittest.TestCase):
    """build_library.split_accepted: exact-match acceptance, and stale entries reported."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        (Path(self.tmp.name) / "library.toml").write_text(f'cache = "{self.tmp.name}/cache"\n', encoding="utf-8")
        load(self.tmp.name)  # so build_library's import writes only inside the temp folder
        sys.modules.pop("build_library", None)
        self.split = importlib.import_module("build_library").split_accepted

    def tearDown(self):
        os.environ.pop("BOOKCAP_HOME", None)
        for m in ("settings", "build_library"):
            sys.modules.pop(m, None)
        self.tmp.cleanup()

    def test_split(self):
        checks = [
            "book-1: 'Chapter 3' spans 60 pages (pp. 41-100); chapters missing?",
            "book-2: no back matter after p. 30",
        ]
        ok = {
            checks[1]: "the text ends there",
            "book-1: 'Chapter 3' spans 48 pages (pp. 41-88); chapters missing?": "old wording",
        }
        shown, accepted, stale = self.split(checks, ok)
        self.assertEqual(shown, [checks[0]])  # a changed span is not accepted by an old entry
        self.assertEqual(accepted, [checks[1]])
        self.assertEqual(stale, ["book-1: 'Chapter 3' spans 48 pages (pp. 41-88); chapters missing?"])

    def test_nothing_accepted(self):
        self.assertEqual(self.split(["x"], {}), (["x"], [], []))
