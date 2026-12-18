"""Text-layer scorecard: a finished PDF's text, as Preview copies it, against the reader's own page
text. Each difference falls in one class; the reader's own quirks (a paragraph repeated, a screen page
running past the printed one, a carried-over paragraph's dropped stop) are not counted as losses."""

import json
import tempfile
import unittest
from pathlib import Path

from bookcap import scorecard as sc


class ScorePage(unittest.TestCase):
    def test_identical_page_clean(self):
        c, _ = sc.score_page("The cat sat. It was “fine.”", 'The cat sat. It was "fine."', set())
        self.assertEqual(c["words"], 6)
        for k in ("missing", "moved", "letters", "spacing", "end_punct", "punct", "extra"):
            self.assertEqual(c[k], 0, k)

    def test_classes(self):
        c, ex = sc.score_page(
            "Old roads are a puzzle. With luck we drive home", "Old roads are a puzzle With lnck we drive", set()
        )
        self.assertEqual(c["end_punct"], 1)
        self.assertEqual(c["letters"], 1)
        self.assertEqual(c["missing"], 1)
        self.assertEqual(ex["missing"], ["home"])

    def test_spacing_and_moved(self):
        c, _ = sc.score_page(
            "none the less it rained on the hills today", "nonetheless it rained today on the hills", set()
        )
        self.assertEqual(c["spacing"], 3)
        self.assertGreaterEqual(c["moved"], 1)
        self.assertEqual(c["missing"], 0)

    def test_figure_words_allowed(self):
        c, _ = sc.score_page("Stem Petal The flower is open", "The flower is open", {"stem", "petal"})
        self.assertEqual(c["figure"], 2)
        self.assertEqual(c["missing"], 0)

    def test_reader_repeat_not_missing(self):
        para = "I once spent nearly three months painting a shed by the river"
        c, _ = sc.score_page(
            "5. A woman read contracts. " + para + "\n" + para, "5. A woman read contracts. " + para, set()
        )
        self.assertEqual(c["missing"], 0)
        self.assertEqual(c["reader_dup"], 12)

    def test_screen_page_spill_not_missing(self):
        near = " second and this is vital keep notes "
        c, _ = sc.score_page(
            "the right tools on each bench. Second, and this is vital, keep notes",
            "the right tools on each bench.",
            set(),
            near,
        )
        self.assertEqual(c["missing"], 0)
        self.assertEqual(c["page_spill"], 7)

    def test_carried_over_stop_not_a_defect(self):
        c, _ = sc.score_page("and so the story ends", "and so the story ends.", set())
        self.assertEqual(c["end_punct"], 0)
        self.assertEqual(c["punct_extra"], 1)

    def test_note_markers_ignored(self):
        c, _ = sc.score_page("people sleep.12 Then", "people sleep. Then", set())
        self.assertEqual(c["missing"] + c["letters"] + c["punct"], 0)


class Report(unittest.TestCase):
    def test_rates_and_report(self):
        r = sc.rates({"words": 10000, "missing": 5, "moved": 0, "letters": 1, "spacing": 0, "end_punct": 2, "punct": 3})
        self.assertAlmostEqual(r["coverage"], 0.9995)
        with tempfile.TemporaryDirectory() as d:
            sc.report(d, {"a": {"totals": {}}, "b": {"skipped": "no reader text"}}, [("a", r)])
            md = (Path(d) / "SCORECARD.md").read_text()
        self.assertIn("**0 of 1 scored books pass.**", md)
        self.assertIn("b (no reader text)", md)

    def test_no_book_scored_says_so(self):
        """A PDF, scan or EPUB book has no reader text: the report said "0 of 0 scored books pass"."""
        with tempfile.TemporaryDirectory() as d:
            sc.report(d, {"b": {"skipped": "no reader text"}}, [])
            md = (Path(d) / "SCORECARD.md").read_text()
        self.assertNotIn("0 of 0", md)
        self.assertIn(f"**{sc.NONE_SCORED}.** Only an Apple Books capture", md)
        self.assertIn("b (no reader text)", md)

    def test_book_without_reader_text_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / "x"
            b.mkdir()
            (b / "pages.json").write_text(json.dumps({"pages": [{"index": 1}, {"index": 2}]}))
            self.assertEqual(sc.book(str(b)), ("x", {"skipped": "no output PDF"}))


if __name__ == "__main__":
    unittest.main()
