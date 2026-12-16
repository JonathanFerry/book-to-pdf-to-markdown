"""12-02 night: table and sidebar text the reader's own text has stays searchable however OCR ordered it,
and a line OCR never read is set in the gap the page leaves for it."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import ocrfix


def line(text, y, x=100, w=600):
    words = [{"text": t, "box": [x + 70 * k, y, 60, 30]} for k, t in enumerate(text.split())]
    return {"text": text, "box": [x, y, w, 30], "words": words}


class TableTextByWords(unittest.TestCase):
    def test_line_whose_words_sit_close_together_in_the_reader_text_stays(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "p.png")
            Image.new("RGB", (1000, 600), "white").save(f)
            ocr = {
                "width": 1000,
                "height": 600,
                "lines": [line("Weary Hopeful Restless", 100), line("Zebra Quantum Lantern", 200)],
            }
            reader = ["No Plan Plan Weary Restless Hopeful Resting Drifting Waiting and more text here"]
            with mock.patch.object(ocrfix.lines, "ink_softness", lambda *a: 99):
                moved = ocrfix.separate_figure_text(ocr, reader, f)
        self.assertEqual(moved, 1)
        self.assertEqual([ln["text"] for ln in ocr["lines"]], ["Weary Hopeful Restless"])


class GapLines(unittest.TestCase):
    def _page(self, d, ink_at):
        im = Image.new("L", (1000, 800), 255)
        dr = ImageDraw.Draw(im)
        for y in ink_at:
            dr.rectangle([100, y + 8, 650, y + 22], fill=0)
        f = Path(d, "g.png")
        im.save(f)
        return f

    def _ocr(self):
        texts = [
            "one two three four five six",
            "seven eight nine ten eleven twelve",
            "thirteen fourteen fifteen sixteen seventeen",
            "twenty twentyone twentytwo twentythree",
            "twentyfour twentyfive twentysix",
        ]
        ys = [100, 150, 200, 300, 350]  # the line at 250 was never read
        return {"width": 1000, "height": 800, "lines": [line(t, y) for t, y in zip(texts, ys, strict=False)]}

    READER = [
        "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen and a missing line twenty twentyone twentytwo twentythree "
        "twentyfour twentyfive twentysix"
    ]

    def test_missing_line_is_set_in_its_gap(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = self._ocr()
            n = ocrfix.fill_gap_lines(ocr, self.READER, self._page(d, [100, 150, 200, 250, 300, 350]))
        self.assertEqual(n, 1)
        added = [ln for ln in ocr["lines"] if ln.get("from_reader_text")]
        self.assertEqual(added[0]["text"], "eighteen nineteen and a missing line")
        self.assertEqual(added[0]["box"][1], 250)
        # its words laid out across the line, left to right, none of them empty (not every word
        # of a filled line drawn on top of the others)
        xs = [w["box"][0] for w in added[0]["words"]]
        self.assertEqual(xs, sorted(xs))
        self.assertTrue(all(w["box"][2] > 5 for w in added[0]["words"]))
        self.assertGreater(xs[-1] - xs[0], 0.5 * added[0]["box"][2])

    def test_no_ink_no_line(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = self._ocr()
            self.assertEqual(ocrfix.fill_gap_lines(ocr, self.READER, self._page(d, [100, 150, 200, 300, 350])), 0)

    def test_line_above_ends_in_a_broken_word(self):
        # the line above ends "star-" (the reader's "staring"); the missing line starts "ing at me"
        texts = [
            "one two three four five six",
            "seven eight nine ten eleven twelve",
            "thirteen fourteen fifteen sixteen star-",
            "twenty twentyone twentytwo twentythree",
            "twentyfour twentyfive twentysix",
        ]
        ocr = {
            "width": 1000,
            "height": 800,
            "lines": [line(t, y) for t, y in zip(texts, [100, 150, 200, 300, 350], strict=False)],
        }
        reader = [
            "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
            "sixteen staring at me and a missing line twenty twentyone twentytwo twentythree "
            "twentyfour twentyfive twentysix"
        ]
        with tempfile.TemporaryDirectory() as d:
            n = ocrfix.fill_gap_lines(ocr, reader, self._page(d, [100, 150, 200, 250, 300, 350]))
        self.assertEqual(n, 1)
        self.assertEqual(
            [ln for ln in ocr["lines"] if ln.get("from_reader_text")][0]["text"], "ing at me and a missing line"
        )


if __name__ == "__main__":
    unittest.main()
