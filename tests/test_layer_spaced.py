"""A text layer that stores letter-spaced type one letter at a time (a cover's tracked capitals, a byline in
spaced small caps) is compared with OCR with its letters put back into words by the layer's own spacing.
Before 1.3.6 a correct cover compared single letters against OCR's words and read 54% precision, and one
such page rebuilt a whole book from OCR. Every text here is invented."""

from __future__ import annotations

import unittest

from bookcap import pdfverify
from bookcap.routes import pdf_source
from tests.test_layer_check import BANK, PX, body, column, reading


def spaced(words: list[str], x: float, y: float, letter_gap: float = 1.0, word_gap: float = 6.0, h: float = 11) -> dict:
    """A layer line of letter-spaced capitals: one piece per letter, `letter_gap` points between letters and
    `word_gap` between words."""
    ws, cx = [], x
    for w in words:
        for c in w:
            ws.append({"text": c, "box": [cx, y - 9, 5, h]})
            cx += 5 + letter_gap
        cx += word_gap - letter_gap
    return {"text": " ".join(wd["text"] for wd in ws), "confidence": 1.0, "box": [x, y - 9, cx - x, h], "words": ws}


def cover(spaced_words: list[list[str]], plain: list[str]) -> dict:
    page = reading(column(plain, 40))
    for k, ws in enumerate(spaced_words):
        page["lines"].append(spaced(ws, 40, 400 + 20 * k))
    return page


TITLE = [["THE", "COPPER", "SHORE"], ["A", "MILLER", "COUNTS", "HERONS"], ["LANTERN", "PRESS", "EDITION"]]


def ocr_of(spaced_words: list[list[str]], plain: list[str]) -> dict:
    lines = column(plain, 40) + [(" ".join(ws), 40, 400 + 20 * k) for k, ws in enumerate(spaced_words)]
    return reading(lines, PX)


class JoinSpacedLetters(unittest.TestCase):
    def test_runs_become_words_by_their_gaps(self):
        layer, n = pdfverify.join_spaced_letters(cover(TITLE, body(2)))
        texts = [ln["text"] for ln in layer["lines"][-3:]]
        self.assertEqual(texts, ["THE COPPER SHORE", "A MILLER COUNTS HERONS", "LANTERN PRESS EDITION"])
        self.assertEqual(n, sum(len("".join(ws)) - len(ws) for ws in TITLE))

    def test_running_text_is_left_alone(self):
        page = reading(column(body(10), 40))
        self.assertIs(pdfverify.join_spaced_letters(page)[0], page)

    def test_single_letters_with_ordinary_word_spaces_are_left_alone(self):
        # a list of options or initials set with ordinary spaces: each letter is a word
        page = {"width": 420, "height": 595, "lines": [spaced(["A", "B", "C", "D", "E"], 40, 100, letter_gap=3)]}
        layer, n = pdfverify.join_spaced_letters(page)
        self.assertEqual(n, 0)
        self.assertEqual(layer["lines"][0]["text"], "A B C D E")

    def test_short_words_are_not_spaced_letters(self):
        """Mostly two-letter words, even set tight: not single letters that make a word."""
        ws, x = [], 40.0
        for w in ("it", "is", "as", "he", "a", "on"):
            ws.append({"text": w, "box": [x, 91, 10, 11]})
            x += 10.9
        line = {"text": "it is as he a on", "confidence": 1.0, "box": [40, 91, x - 40, 11], "words": ws}
        self.assertEqual(pdfverify.join_spaced_letters({"width": 420, "height": 595, "lines": [line]})[1], 0)

    def test_the_widest_gap_that_still_joins(self):
        for gap, joined in ((1.0, True), (1.5, False)):  # 0.09 and 0.14 of the line's height
            with self.subTest(gap):
                page = {"width": 420, "height": 595, "lines": [spaced(["CONTENTS"], 40, 100, letter_gap=gap)]}
                self.assertEqual(pdfverify.join_spaced_letters(page)[1] > 0, joined)

    def test_one_tracked_word_without_breaks(self):
        page = {"width": 420, "height": 595, "lines": [spaced(["CONTENTS"], 40, 100)]}
        self.assertEqual(pdfverify.join_spaced_letters(page)[0]["lines"][0]["text"], "CONTENTS")


class Checks(unittest.TestCase):
    def test_a_correct_letter_spaced_cover_agrees(self):
        plain = [" ".join(BANK[:6]), " ".join(BANK[6:12])]
        layer, ocr = cover(TITLE, plain), ocr_of(TITLE, plain)
        self.assertFalse(pdfverify.layer_check(layer, ocr)["agrees"])  # letters against words, as before 1.3.6
        c = pdf_source.text_layer_checks([layer], {1: ocr})[1]
        self.assertTrue(c["agrees"], c)
        self.assertGreater(c["spaced_letters"], 0)

    def test_a_wrong_letter_spaced_layer_still_disagrees(self):
        plain = [" ".join(BANK[:6]), " ".join(BANK[6:12])]
        wrong = [["QUARTZ", "VIOLET", "EMBER"], ["SADDLE", "HARBOR", "PEBBLE"], ["MARBLE", "THISTLE", "CANYON"]]
        c = pdf_source.text_layer_checks([cover(wrong, plain)], {1: ocr_of(TITLE, plain)})[1]
        self.assertFalse(c["agrees"], c)

    def test_a_page_without_spaced_type_reports_nothing_joined(self):
        lines = column(body(20), 40)
        c = pdf_source.text_layer_checks([reading(lines)], {1: reading(lines, PX)})[1]
        self.assertTrue(c["agrees"])
        self.assertNotIn("spaced_letters", c)


if __name__ == "__main__":
    unittest.main()
