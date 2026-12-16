"""Leak guard: reading-list titles are caught in any spelling a commit is likely to use.
Invented titles only."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "guard", Path(__file__).resolve().parent.parent / "tools" / "check_no_content.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

TITLES = sorted({guard.norm(t).strip() for t in ["The Orchard Ledger", "Salt and Lanterns"]}, key=len, reverse=True)


class TitleMatching(unittest.TestCase):
    def test_plain_case_and_line_break(self):
        self.assertTrue(guard.title_hits("Rebuilt the orchard\n    # ledger index", TITLES))
        self.assertTrue(guard.title_hits("Fixed SALT AND LANTERNS p. 12", TITLES))

    def test_slug_and_underscore(self):
        self.assertTrue(guard.title_hits("redo the-orchard-ledger --stage ocr", TITLES))
        self.assertTrue(guard.title_hits("def test_salt_and_lanterns_links():", TITLES))

    def test_no_partial_word_match(self):
        self.assertEqual(guard.title_hits("the orchard ledgers were saltier", TITLES), [])
        self.assertEqual(guard.title_hits("Book 12 p. 40", TITLES), [])


class FingerprintRoots(unittest.TestCase):
    """--build-fingerprints with no folders: <workspace>/books, plus library.toml notes_root if set."""

    def roots(self, toml=None):
        with tempfile.TemporaryDirectory() as d:
            if toml is not None:
                Path(d, "library.toml").write_text(toml, encoding="utf-8")
            old, guard.GUARD_DIR = guard.GUARD_DIR, Path(d) / "leakguard"
            try:
                return [str(r).replace(d, "<w>") for r in guard.default_roots()]
            finally:
                guard.GUARD_DIR = old

    def test_workspace_books_only(self):
        self.assertEqual(self.roots(), ["<w>/books"])

    def test_notes_root_from_library_toml(self):
        self.assertEqual(self.roots('notes_root = "/n/notes"\n'), ["<w>/books", "/n/notes"])


class GeneratedBoilerplate(unittest.TestCase):
    def test_drafts_under_either_tool_name_keep_only_the_book_text(self):
        for name in ("book-to-pdf-to-markdown", "personal-book-capture"):
            draft = f'---\nmethod: "{name} 1.1.0, pdf"\n---\nThe body text.\n## Transcription notes\nboilerplate\n'
            self.assertEqual(guard.strip_generated(draft).strip(), "The body text.", name)
        self.assertEqual(guard.strip_generated("plain text"), "plain text")
