"""Leak guard: reading-list titles are caught in any spelling a commit is likely to use.
Invented titles only."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "guard", Path(__file__).resolve().parent.parent / "tools" / "check_no_content.py")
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
