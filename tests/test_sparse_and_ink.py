"""A page OCR read nothing on (a short footnote in small type) has its lines re-read; a line mixing black
type with blue link type (an index entry) is crisp, not a picture's text."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bookcap import ocrfix


def _font(size):
    for p in ("/System/Library/Fonts/Supplemental/Georgia.ttf", "/System/Library/Fonts/Supplemental/Times New Roman.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def _footnote_page(d, photo=False):
    im = Image.new("L", (1000, 1300), 255)
    dr = ImageDraw.Draw(im)
    font = _font(16)
    for k in range(3):                                   # three lines of small type
        dr.text((80, 80 + 24 * k), "* A footnote set in small type runs across the page here, " * 2, fill=0, font=font)
    if photo:
        dr.rectangle([100, 400, 900, 1000], fill=40)
    f = Path(d, "p.png")
    im.save(f)
    return f


def _fake_band(band, td, tag):
    h, w = band.shape
    return [("A footnote in small type reads here", [0, 2, w, h - 4], [])]


class SparsePage(unittest.TestCase):
    def test_footnote_page_is_read_with_the_books_line_size(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix, "_read_band", _fake_band):
            ocr = {"width": 1000, "height": 1300, "lines": []}
            self.assertEqual(ocrfix.recover_missed_lines(ocr, _footnote_page(d)), (0, 0))   # no size to go by
            added, _ = ocrfix.recover_missed_lines(ocr, _footnote_page(d), book_line=(28, 800))
            self.assertGreaterEqual(added, 1)
            self.assertTrue(all(l.get("recovered_missed_line") for l in ocr["lines"]))

    def test_a_photograph_is_not_read_as_lines(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix, "_read_band", _fake_band):
            ocr = {"width": 1000, "height": 1300, "lines": []}
            ocrfix.recover_missed_lines(ocr, _footnote_page(d, photo=True), book_line=(28, 800))
            self.assertTrue(all(l["box"][1] < 300 for l in ocr["lines"]))   # only the footnote's band


def _line(blur=0.0):
    font = _font(40)
    im = Image.new("RGB", (900, 70), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    dr.text((10, 10), "Zajonc, Robert,", fill=(0, 0, 0), font=font)
    dr.text((330, 10), "77, 159, 186, 203", fill=(91, 127, 176), font=font)
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    return np.asarray(im).astype(np.int32)


class InkSoftness(unittest.TestCase):
    def test_black_and_blue_index_line_is_crisp(self):
        rgb = _line()
        self.assertLess(ocrfix.ink_softness(rgb, [0, 0, 900, 70]), ocrfix.SOFT_EDGES)

    def test_blurred_line_stays_soft(self):
        rgb = _line(blur=2.0)
        self.assertGreaterEqual(ocrfix.ink_softness(rgb, [0, 0, 900, 70]), ocrfix.SOFT_EDGES)

    def test_one_ink_measures_as_before(self):
        rgb = _line()
        rgb[:, 320:] = 255                                # black only
        gray = np.asarray(Image.fromarray(rgb.astype(np.uint8)).convert("L")).astype(np.int32)
        self.assertAlmostEqual(ocrfix.ink_softness(rgb, [0, 0, 900, 70]), ocrfix.edge_softness(gray, [0, 0, 900, 70]))


if __name__ == "__main__":
    unittest.main()
