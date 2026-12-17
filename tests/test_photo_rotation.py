"""A page photographed sideways and stored without the EXIF orientation that would turn it. The blank
line between two of its paragraphs, turned on its side, is an upright band of white down the middle of
the photo, which was taken for a two-page spread's gutter: the page was cut in two and each half read
sideways. Now a photo whose lines of type run up or down is not split; the page is turned upright by its
text angle after OCR, as a tilted photo is. Every image is generated here."""

from __future__ import annotations

import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from bookcap import imaging
from bookcap.routes import photos
from tests.helpers import PARAGRAPHS, TempWorkspace, text_page, wrap


def page(k: int) -> Image.Image:
    """A page with a paragraph break across its middle (the band that looks like a gutter on its side)."""
    body = wrap(" ".join(PARAGRAPHS[k:] + PARAGRAPHS[:k] + PARAGRAPHS))
    return text_page(body[:13] + ["", "", ""] + body[13:27], number=str(k + 1))


def small(im: Image.Image) -> np.ndarray:
    return np.asarray(im.resize((im.width // 4, im.height // 4)))


class LineDirection(unittest.TestCase):
    def test_sideways_text_is_told_from_upright_text(self):
        up = page(0)
        self.assertFalse(imaging.lines_run_vertically(small(up)))
        for turn in (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_270):
            self.assertTrue(imaging.lines_run_vertically(small(up.transpose(turn))), turn)
        spread = Image.new("L", (2480, 1754), 252)
        spread.paste(page(0), (0, 0))
        spread.paste(page(2), (1240, 0))
        self.assertFalse(imaging.lines_run_vertically(small(spread)))

    def test_a_blank_photo_says_nothing(self):
        self.assertFalse(imaging.lines_run_vertically(np.full((400, 300), 250, np.uint8)))


class SpreadSplit(TempWorkspace):
    def candidates(self, im: Image.Image, name: str) -> list[dict]:
        p = self.tmp / f"{name}.png"
        im.save(p)
        return photos.split_spreads([{"normalized": str(p), "sha256": name * 16}], self.tmp)

    def test_a_sideways_page_is_one_page_and_a_spread_is_two(self):
        sideways = self.candidates(page(0).transpose(Image.Transpose.ROTATE_90), "a")
        self.assertEqual([c["spread"] for c in sideways], [False])
        spread = Image.new("L", (2480, 1754), 252)
        spread.paste(page(0), (0, 0))
        spread.paste(page(2), (1240, 0))
        self.assertEqual([c["half"] for c in self.candidates(spread, "b")], ["left", "right"])
        self.assertTrue(all(Path(c["image"]).exists() for c in self.candidates(spread, "b")))


if __name__ == "__main__":
    unittest.main()
