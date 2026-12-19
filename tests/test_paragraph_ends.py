"""A paragraph's short last line ("do.”", an italic "upon." read in Cyrillic look-alikes) is recovered
when OCR skipped it; a short mark elsewhere is not. Also: "wp-" + "content" keeps its hyphen."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import ocrfix
from bookcap.pdfbuild import join_address
from tests.helpers import needs_word_list


def _page(d, short_at):
    im = Image.new("L", (1000, 1000), 255)
    dr = ImageDraw.Draw(im)
    for i in range(4):
        dr.rectangle([100, 100 + 50 * i, 900, 125 + 50 * i], fill=0)
    x, y = short_at
    dr.rectangle([x, y, x + 60, y + 25], fill=0)
    f = Path(d, "p.png")
    im.save(f)
    return f


def _ocr():
    return {
        "width": 1000,
        "height": 1000,
        "lines": [
            {"text": f"a full line of the paragraph number {i}", "box": [100, 100 + 50 * i, 800, 25]} for i in range(4)
        ],
    }


def _reads(text):
    def fake(band, td, tag):
        h, w = band.shape
        return [(text, [0, 0, w, h], [{"text": text, "box": [0, 0, w, h]}])]

    return fake


class ParagraphEnds(unittest.TestCase):
    @needs_word_list
    def test_short_last_line_under_a_full_line_is_recovered(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", _reads("do.”")):
            o = _ocr()
            added, _ = ocrfix.recover_missed_lines(o, _page(d, (100, 300)), None)
            self.assertEqual(added, 1)
            self.assertIn("do.”", [ln["text"] for ln in o["lines"]])

    @needs_word_list
    def test_italic_word_read_as_cyrillic_is_mapped_back(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", _reads("ироп.")):
            o = _ocr()
            ocrfix.recover_missed_lines(o, _page(d, (100, 300)), None)
            self.assertIn("upon.", [ln["text"] for ln in o["lines"]])

    def test_short_mark_away_from_the_left_edge_is_not_a_paragraph_end(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", _reads("do.")):
            o = _ocr()
            added, _ = ocrfix.recover_missed_lines(o, _page(d, (500, 300)), None)
            self.assertEqual(added, 0)

    def test_non_words_are_not_added(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", _reads("xqzt vlrm")):
            o = _ocr()
            added, _ = ocrfix.recover_missed_lines(o, _page(d, (100, 300)), None)
            self.assertEqual(added, 0)


class AddressPrefix(unittest.TestCase):
    @needs_word_list
    def test_short_prefix_keeps_its_hyphen(self):
        self.assertEqual(
            join_address("http://www.example.com/wp-", "content/uploads"), "http://www.example.com/wp-content/uploads"
        )
        self.assertEqual(join_address("https://x.com/pro-", "gram"), "https://x.com/program")


if __name__ == "__main__":
    unittest.main()


class RealWords(unittest.TestCase):
    @needs_word_list
    def test_single_letters_other_than_i_and_a_are_not_words(self):
        self.assertFalse(ocrfix._real_words("V V"))
        self.assertTrue(ocrfix._real_words("I"))
        self.assertTrue(ocrfix._real_words("upon."))
