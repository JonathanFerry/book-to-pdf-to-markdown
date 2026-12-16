"""12-06: the outer quote of a nested close that the reader's text leaves out ('dusk.’' where the page prints
'dusk.’ ”') is read from the ink: two comma-like marks of the single quote's size, at the top of the
letters, right after it, with nothing after them on the line. Fixtures are drawn at run time with
invented words."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bookcap import ocrfix


def _font(size):
    for p in (
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
    ):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    raise unittest.SkipTest("no TrueType font")


SIZE, BASE, X = 36, 100, 40
LEAD = "we crossed the moor at"


def _page(d, layer_last: str, printed_tail: str, sup: str = "", measured=True):
    """A line 'we crossed the moor at <layer_last>' whose page prints `printed_tail` after the lead words
    (and `sup`, a raised small footnote number, after that). The text layer holds `layer_last`."""
    font, small = _font(SIZE), _font(int(SIZE * 0.6))
    im = Image.new("L", (1100, 170), 255)
    dr = ImageDraw.Draw(im)
    printed = LEAD + " " + printed_tail
    dr.text((X, BASE), printed, fill=0, font=font, anchor="ls")
    if sup:
        dr.text((X + font.getlength(printed) + 1, BASE - int(0.55 * SIZE)), sup, fill=0, font=small, anchor="ls")
    xh = -font.getbbox("x", anchor="ls")[1]
    top = BASE + font.getbbox("Hy", anchor="ls")[1]
    hgt = font.getbbox("Hy", anchor="ls")[3] - font.getbbox("Hy", anchor="ls")[1]
    words, cur = [], X
    toks = LEAD.split() + layer_last.split()
    for _i, t in enumerate(toks):
        w = font.getlength(t)
        words.append({"text": t, "box": [cur, top, w, hgt]})
        cur += w + font.getlength(" ")
    f = Path(d, "p.png")
    Image.fromarray(np.asarray(im)).save(f)
    line = {"text": " ".join(toks), "words": words, "box": [X, top, cur - X, hgt]}
    if measured:
        line.update({"baseline": BASE, "x_height": xh})
    filler = [
        {
            "text": "orsolya walked home along the quay",
            "box": [X, 10, 500, hgt],
            "words": [{"text": "orsolya", "box": [X, 10, 100, hgt]}],
        }
    ]
    return {"width": im.width, "height": im.height, "lines": filler + [line]}, f


def _run(layer_last, printed_tail, reader_tail, sup="", measured=True):
    with tempfile.TemporaryDirectory() as d:
        ocr, f = _page(d, layer_last, printed_tail, sup, measured)
        n = ocrfix.outer_quote_from_ink(
            ocr, ["orsolya walked home along the quay " + LEAD + " " + reader_tail + " Then the bells rang"], f
        )
        return n, ocr["lines"][-1]["text"]


class OuterQuoteFromInk(unittest.TestCase):
    def test_printed_nested_close_gets_outer_quote(self):
        n, t = _run("dusk.’", "dusk.’ ”", "dusk.’")
        self.assertEqual(n, 1)
        self.assertTrue(t.endswith("dusk.’ ”"), t)

    def test_unmeasured_line(self):
        n, t = _run("dusk!’", "dusk!’ ”", "dusk!’", measured=False)
        self.assertEqual(n, 1, t)

    def test_single_quote_alone(self):
        self.assertEqual(_run("dusk.’", "dusk.’", "dusk.’")[0], 0)

    def test_single_quote_then_footnote_number(self):
        self.assertEqual(_run("dusk.’", "dusk.’", "dusk.’", sup="11")[0], 0)
        self.assertEqual(_run("dusk.’", "dusk.’", "dusk.’", sup="7")[0], 0)

    def test_nested_close_then_footnote_number(self):
        # (something after the pair on the line: left alone)
        self.assertEqual(_run("dusk.\u2019", "dusk.\u2019 \u201d", "dusk.\u2019", sup="12")[0], 0)

    def test_plural_possessive_at_line_end(self):
        self.assertEqual(_run("players’", "players’ ”", "players’")[0], 0)

    def test_single_quote_then_dash(self):
        self.assertEqual(_run("dusk.’", "dusk.’—", "dusk.’")[0], 0)

    def test_single_quote_then_ellipsis(self):
        self.assertEqual(_run("dusk.’", "dusk.’ . . .", "dusk.’")[0], 0)

    def test_straight_double_in_layer_not_doubled(self):
        n, t = _run('dusk.’ "', "dusk.’ ”", "dusk.’")
        self.assertEqual(n, 0)
        self.assertEqual(t.count("”") + t.count('"'), 1)

    def test_reader_with_outer_quote_left_to_reconcile(self):
        self.assertEqual(_run("dusk.’", "dusk.’ ”", "dusk.’ ”")[0], 0)

    def test_word_reader_lacks(self):
        self.assertEqual(_run("dusk.’", "dusk.’ ”", "night.’")[0], 0)


class AfterReaderDashes(unittest.TestCase):
    """12-06: the ink's quote added before reader_typography made the line's words no longer match the
    reader's one for one, so its dashes stayed hyphens ("said\u2014very" read "said-very")."""

    def test_dash_kept_when_run_after_reader_typography(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "moor-dusk.\u2019", "moor\u2014dusk.\u2019 \u201d")
            reader = ["orsolya walked home along the quay " + LEAD + " moor\u2014dusk.\u2019 Then the bells rang"]
            ocrfix.reader_typography(ocr, reader)
            self.assertEqual(ocrfix.outer_quote_from_ink(ocr, reader, f), 1)
            self.assertTrue(ocr["lines"][-1]["text"].endswith("moor\u2014dusk.\u2019 \u201d"), ocr["lines"][-1]["text"])

    def test_pipeline_runs_it_after_reader_typography(self):
        src = (Path(ocrfix.__file__).parent.parent / "pipeline.py").read_text()
        self.assertLess(src.index("ocrfix.reader_typography("), src.index("ocrfix.outer_quote_from_ink("))


if __name__ == "__main__":
    unittest.main()
