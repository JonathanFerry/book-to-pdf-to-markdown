import tempfile
import unittest
from pathlib import Path

import pikepdf
from PIL import Image, ImageDraw

from bookcap.pdfbuild import _blank_cuts, _image_stream


class Strips(unittest.TestCase):
    def _page(self):
        im = Image.new("L", (400, 300), 255)
        d = ImageDraw.Draw(im)
        for y in (40, 80, 120):                 # three "lines of text"
            d.rectangle((20, y, 200, y + 20), fill=0)
        d.rectangle((20, 180, 380, 280), fill=90)  # a figure
        return im

    def test_cuts_only_through_white_rows(self):
        im = self._page()
        cuts = _blank_cuts(im)
        self.assertEqual(len(cuts), 3)          # between the lines and above the figure
        px = im.load()
        for c in cuts:
            self.assertTrue(all(px[x, c] == 255 for x in range(im.width)))
        self.assertFalse(any(180 <= c <= 280 for c in cuts))   # the figure is never split

    def test_strips_cover_the_page(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            self._page().save(p)
            pdf = pikepdf.new()
            parts, w, h = _image_stream(pdf, p, 0.8, strips=True)
            self.assertEqual(sum(hh for _, _, hh in parts), h)
            self.assertEqual([t for _, t, _ in parts][0], 0)
            whole, _, _ = _image_stream(pdf, p, 0.8)
            self.assertEqual(len(whole), 1)


if __name__ == "__main__":
    unittest.main()
