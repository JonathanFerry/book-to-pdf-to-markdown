"""12-03: a line the reader's own text has stays in the text layer however the page lays it out: a sidebar
box or table that the analysis stage finds inside a figure or a captioned table, or on a page with no
running text, is the book's text when Apple Books' page text has it. A picture's own labels still leave."""

import unittest

from PIL import Image

from bookcap import ocrfix
from tests.test_review_fixes import BODY, L, run


class ReaderTextKeepsBoxText(unittest.TestCase):
    def test_captioned_table_keeps_cells_the_reader_has(self):
        lines = [
            L(BODY, 100, 40, 1000),
            L("TABLE 6.2. Companies.", 100, 560, 400),
            L("Harlow could become the finest", 150, 620, 400),
            L("Path Taken", 600, 620, 200),
            L(BODY, 100, 760, 1000),
            L(BODY, 100, 800, 1000),
        ]
        ocr = {"width": 1200, "height": 1000, "lines": lines}
        reader = [BODY, "TABLE 6.2. Companies.", "Harlow: Could become the finest at making garden tools", BODY]
        n = run(lambda o, p: ocrfix.figure_text_out(o, [], p, 1000, reader), Image.new("L", (1200, 1000), 255), ocr)
        kept = [ln["text"] for ln in ocr["lines"]]
        self.assertEqual(n, 0)  # a captioned table's cells all stay (2026-12-06)
        self.assertIn("Harlow could become the finest", kept)
        self.assertIn("Path Taken", kept)

    def test_page_without_running_text_keeps_reader_lines(self):
        lines = [
            L("at making sturdy garden", 200, 100, 400),
            L("tools for weekend growers", 200, 140, 400),
            L("Generation 0", 300, 300, 150),
        ]
        ocr = {
            "width": 1200,
            "height": 1000,
            "lines": lines,
            "figure_lines": [L("x", 1, 1, 1), L("y", 1, 1, 1), L("z", 1, 1, 1)],
        }
        reader = ["Harlow could become the finest at making sturdy garden tools for weekend growers."]
        run(lambda o, p: ocrfix.figure_text_out(o, [], p, 1000, reader), Image.new("L", (1200, 1000), 255), ocr)
        self.assertEqual([ln["text"] for ln in ocr["lines"]], ["at making sturdy garden", "tools for weekend growers"])

    def test_facing_page_keeps_reader_lines(self):
        words = ["A", "SHORT", "GUIDE", "TO", "GARDEN", "TOOLS"]
        left = {
            "width": 1200,
            "height": 1000,
            "lines": [L(t, 450, 100 + 60 * i, 300) for i, t in enumerate(words)]
            + [L("an effort to describe the method", 100, 600, 600)],
        }
        right = {
            "width": 1200,
            "height": 1000,
            "lines": [L("FIGURE 8.1. An old page.", 200, 700, 800), L(BODY, 100, 760, 1000)],
            "figure_lines": [L("old type", 450, 100, 300)],
            "picture_page": True,
        }
        n = ocrfix.facing_figure_out(
            left, right, 1000, ["Pemberton wrote an effort to describe the method of planting."]
        )
        self.assertEqual(n, 6)
        self.assertEqual([ln["text"] for ln in left["lines"]], ["an effort to describe the method"])


if __name__ == "__main__":
    unittest.main()
