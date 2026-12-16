"""The mark before a closing quote is read from the ink: OCR drops it inside a garbled run ('."' -> '"'),
misreads '.’' as "?'" or adds a '?' ('.?\''). Fixtures are drawn at run time with invented words."""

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


SIZE, BASE, X = 40, 100, 60


def _render(printed: str):
    """One line of type; returns (gray array, word box of the whole string, baseline, x-height)."""
    font = _font(SIZE)
    im = Image.new("L", (900, 160), 255)
    ImageDraw.Draw(im).text((X, BASE), printed, fill=0, font=font, anchor="ls")
    ln, t, r, b = font.getbbox(printed, anchor="ls")
    xh = -font.getbbox("x", anchor="ls")[1]
    return np.asarray(im), [X + ln, BASE + t, r - ln, b - t], BASE, xh


def _tail(printed: str):
    g, box, base, xh = _render(printed)
    x, y, w, h = box
    y0 = int(base - 1.9 * xh)
    crop = g[y0 : int(base + 0.8 * xh), int(x + w - 4 * xh) : int(x + w + 0.8 * xh)]
    return ocrfix.quote_tail_from_ink(crop, base - y0, xh)


def _page(d, printed: str, ocr_word: str, raw: str | None = None, repairs=None):
    g, box, base, xh = _render(printed)
    f = Path(d, "p.png")
    Image.fromarray(g).save(f)
    line = {"text": ocr_word, "words": [{"text": ocr_word, "box": box}], "baseline": base, "x_height": xh, "box": box}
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
            ocr, f = _page(
                d, "cancel.”", "cancel", raw="cancelẠạ", repairs=[{"kind": "garbled_quote", "from": "Ạạ", "to": ""}]
            )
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
            ocr, f = _page(d, "cancel.”", "cancel")  # OCR's reading had no garbage: not ours to add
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
            line["x_height"] = good * 0.55  # mismeasured on a lone word
            others = [{"text": "a b c", "words": [{"text": "a"}, {"text": "b"}, {"text": "c"}], "x_height": good}] * 3
            ocr["lines"] = others + [line]
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 1)
            self.assertEqual(line["text"], "apostle.'")

    def test_mark_ocr_read_right_is_kept_with_what_precedes_it(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "Rover!,\u201d", 'Rover!,"')
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)
            ocr, f = _page(
                d,
                "hollow,",
                "hollow,",
                raw="hollow,\u1ea0",
                repairs=[{"kind": "garbled_quote", "from": "\u1ea0", "to": ""}],
            )
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)

    def test_footnote_number_after_the_quote_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(
                d,
                "harbour.\u201d1",
                'harbour."1',
                raw='harbour."1',
                repairs=[{"kind": "garbled_quote", "from": "\u1ea0", "to": '"'}],
            )
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)


class PrecisionTest(unittest.TestCase):
    """Patterns an earlier version changed wrongly, which must be left alone."""

    def test_opening_quote_of_the_next_word_is_not_a_closing_quote(self):
        # P1: "Lincoln, “he": a garbled run stood for the opening quote; no closing quote to add
        with tempfile.TemporaryDirectory() as d:
            printed = "Lincoln, \u201che"
            g, _, base, xh = _render(printed)
            font = _font(SIZE)
            w1 = font.getbbox("Lincoln", anchor="ls")
            w2x = X + font.getlength("Lincoln, \u201c")  # OCR's next word starts after the quote
            w2 = font.getbbox("he", anchor="ls")
            f = Path(d, "p.png")
            Image.fromarray(g).save(f)
            words = [
                {"text": "Lincoln", "box": [X + w1[0], BASE + w1[1], w1[2] - w1[0], w1[3] - w1[1]]},
                {"text": "he", "box": [w2x + w2[0], BASE + w2[1], w2[2] - w2[0], w2[3] - w2[1]]},
            ]
            line = {
                "text": "Lincoln he",
                "text_raw": "Lincoln\u1ea0\u1ea1 he",
                "words": words,
                "baseline": base,
                "x_height": xh,
                "box": words[0]["box"],
                "repairs": [{"kind": "garbled_quote", "from": "\u1ea0\u1ea1", "to": ""}],
            }
            ocr = {"width": g.shape[1], "height": g.shape[0], "lines": [line]}
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)
            self.assertEqual(ocr["lines"][0]["text"], "Lincoln he")

    def test_question_mark_before_a_comma_is_kept(self):
        # P2: "You?,”" (an endnote title): the ink's last mark is the comma; OCR's ? stays
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "You?,\u201d", 'You?"')
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)
            self.assertEqual(ocr["lines"][0]["text"], 'You?"')

    def test_period_is_never_made_a_question_mark(self):
        # P3: OCR's "." is kept even where the ink reading says "?"
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "pebble?\u201d", 'pebble."')
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 0)
            self.assertEqual(ocr["lines"][0]["text"], 'pebble."')

    def test_quote_read_as_question_mark_after_a_comma(self):
        # "that,?" where the ? was the closing quote: the comma stays, the quote comes back
        with tempfile.TemporaryDirectory() as d:
            ocr, f = _page(d, "lantern,\u201d", "lantern,?")
            self.assertEqual(ocrfix.restore_quote_punctuation(ocr, f), 1)
            self.assertEqual(ocr["lines"][0]["text"], 'lantern,"')


if __name__ == "__main__":
    unittest.main()
