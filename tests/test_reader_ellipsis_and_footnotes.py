"""12-06 r14 (the gaps left after r13, page by page): OCR ran a spaced ellipsis into the word after it
("...1" for ". . . I"), and the rule that keeps a table's numbers
when they meet the reader's out of step took "...1" for a number, so the reader's ". . . I" was refused. And a footnote alone on a page read as one garbled line was not
cut when its second line is short: that row's ink only shows at a lower level."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import ocrfix
from bookcap.ocrfix import reconcile_lines


def L(t, x=0, y=0, w=1200, h=30):
    ws, at = [], x
    for word in t.split():
        ws.append({"text": word, "box": [at, y, 10 * len(word), h]})
        at += 10 * len(word) + 8
    return {"text": t, "box": [x, y, w, h], "words": ws}


class EllipsisBeforeI(unittest.TestCase):
    def test_reader_ellipsis_and_i_taken(self):
        o = {
            "lines": [
                L("late enough ... I", y=0),
                L("should check the boiler every month or I'm not being a careful tenant/owner ...1 should", y=40),
                L("lock the shed the way my aunt does", y=80),
            ]
        }
        reconcile_lines(
            o,
            [
                "late enough . . . I should check the boiler every month or I’m not being a careful "
                "tenant/owner . . . I should lock the shed the way my aunt does"
            ],
        )
        self.assertNotIn("...1", o["lines"][1]["text"])
        self.assertIn("I should", o["lines"][1]["text"])

    def test_table_numbers_out_of_step_still_kept(self):
        o = {"lines": [L("28 80.4 Germany", y=0), L("29 Ezra Holden 79.3", y=40)]}
        reconcile_lines(o, ["29 80.4 Germany 30 Ezra Holden 79.3"])
        self.assertEqual(o["lines"][0]["words"][0]["text"], "28")


class ShortSecondLineOfAFootnote(unittest.TestCase):
    def page(self, d):
        # a full first row of small type, then a short second row: under half the first row's ink
        im = Image.new("L", (1000, 1000), 255)
        dr = ImageDraw.Draw(im)
        dr.rectangle([100, 420, 900, 430], fill=0)
        dr.rectangle([100, 447, 400, 457], fill=0)
        f = Path(d, "p.png")
        im.save(f)
        return f

    def test_split(self):
        def fake(band, td, tag):
            h, w = band.shape
            return [
                (
                    "Tom had coached the club to its first trophy"
                    if tag.endswith("t")
                    else "later, he joined the town planning council",
                    [0, 1, w, h - 2],
                    [],
                )
            ]

        o = {
            "width": 1000,
            "height": 1000,
            "lines": [{"text": "By later, healed the bary etrue dile, in dile", "box": [100, 410, 800, 60]}],
        }
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", fake):
            self.assertEqual(ocrfix.split_merged_lines(o, self.page(d), book_h=34), 1)
        self.assertEqual(len(o["lines"]), 2)


if __name__ == "__main__":
    unittest.main()
