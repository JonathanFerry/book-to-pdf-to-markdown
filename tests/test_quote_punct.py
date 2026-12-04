"""The mark before a closing quote is read from the ink: OCR drops it inside a garbled run ('."' -> '"'),
misreads '.’' as "?'" or adds a '?' ('.?\''). Fixtures are drawn at run time with invented words."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bookcap import ocrfix


def _font(size):
    for p in ("/System/Library/Fonts/Supplemental/Georgia.ttf", "/System/Library/Fonts/Supplemental/Times New Roman.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    raise unittest.SkipTest("no TrueType font")


SIZE, BASE, X = 40, 100, 60


def _render(printed: str):
    """One line of type; returns (gray array, word box of the whole string, baseline, x-height)."""
    font = _font(SIZE)
    im = Image.new("L", (900, 160), 255)
    ImageDraw.Draw(im).text((X, BASE), printed, fill=0, font=font, anchor="ls")
    l, t, r, b = font.getbbox(printed, anchor="ls")
    xh = -font.getbbox("x", anchor="ls")[1]
    return np.asarray(im), [X + l, BASE + t, r - l, b - t], BASE, xh


def _tail(printed: str):
    g, box, base, xh = _render(printed)
    x, y, w, h = box
    y0 = int(base - 1.9 * xh)
    crop = g[y0:int(base + 0.8 * xh), int(x + w - 4 * xh):int(x + w + 0.8 * xh)]
    return ocrfix.quote_tail_from_ink(crop, base - y0, xh)


def _page(d, printed: str, ocr_word: str, raw: str | None = None, repairs=None):
    g, box, base, xh = _render(printed)
    f = Path(d, "p.png")
    Image.fromarray(g).save(f)
    line = {"text": ocr_word, "words": [{"text": ocr_word, "box": box}], "baseline": base, "x_height": xh,
            "box": box}
    if raw is not None:
        line["text_raw"] = raw
    if repairs:
        line["repairs"] = repairs
    return {"width": g.shape[1], "height": g.shape[0], "lines": [line]}, f


class QuoteTailTest(unittest.TestCase):
    def test_marks_read_from_ink(self):
        self.assertEqual(_tail("cancel.”"), (".", 2))
        self.assertEqual(_tail("dragon,”"), (",", 2))
        self.assertEqual(_tail("pebble?’"), ("?", 1))
        self.assertEqual(_tail("lantern!”"), ("!", 2))
        self.assertEqual(_tail("meadow”"), ("", 2))

    def test_no_closing_quote_no_answer(self):
        self.assertIsNone(_tail("cancel."))
        self.assertIsNone(_tail("lantern!"))


class RestoreTest(unittest.TestCase):
    def test_period_lost_in_a_garbled_run_comes_back(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "cancel.”", "cancel", raw="cancelẠạ",
                           repairs=[{"kind": "garbled_quote", "from": "Ạạ", "to": ""}])
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 1)
            self.assertEqual(ocr["lines"][0]["text"], 'cancel."')
            self.assertEqual(ocr["lines"][0]["words"][0]["text"], 'cancel."')

    def test_statement_misread_as_question(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "apostle.’", "apostle?'")
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 1)
            self.assertEqual(ocr["lines"][0]["text"], "apostle.'")

    def test_extra_question_mark_after_period(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "harbour.’", "harbour.?'")
            ocrfix.restore_quote_punctuation(ocr, f)
            self.assertEqual(ocr["lines"][0]["text"], "harbour.'")

    def test_correct_reading_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "pebble?”", 'pebble?"')
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)

    def test_no_quote_added_without_a_garbled_reading(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "cancel.”", "cancel")       # OCR's reading had no garbage: not ours to add
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)

    def test_punctuation_ocr_read_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "meadow”", 'meadow!"')
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)
            self.assertEqual(ocr["lines"][0]["text"], 'meadow!"')

    def test_one_word_line_uses_the_pages_x_height(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "apostle.\u2019", "apostle?'")
            line = ocr["lines"][0]
            good = line["x_height"]
            line["x_height"] = good * 0.55                      # mismeasured on a lone word
            others = [{"text": "a b c", "words": [{"text": "a"}, {"text": "b"}, {"text": "c"}], "x_height": good}] * 3
            ocr["lines"] = others + [line]
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 1)
            self.assertEqual(line["text"], "apostle.'")

    def test_mark_ocr_read_right_is_kept_with_what_precedes_it(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "Rover!,\u201d", 'Rover!,"')
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)
            ocr, f = _page(d, "hollow,", "hollow,", raw="hollow,\u1ea0",
                           repairs=[{"kind": "garbled_quote", "from": "\u1ea0", "to": ""}])
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)

    def test_footnote_number_after_the_quote_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "harbour.\u201d1", 'harbour."1', raw='harbour."1',
                           repairs=[{"kind": "garbled_quote", "from": "\u1ea0", "to": '"'}])
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)


if __name__ == "__main__":
    unittest.main()
