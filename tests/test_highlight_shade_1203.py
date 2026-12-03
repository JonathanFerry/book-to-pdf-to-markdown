"""12-03: highlights the cleaner used to leave (Book 05's shaded boxes, Book 15's overlapping
highlights), and the guard that keeps a publisher's own yellow figure (invented images only)."""

import unittest

import numpy as np
from PIL import Image, ImageDraw

from bookcap import imaging

YELLOW = (249, 221, 74)


def page(fill, under=255, box=True, text=True):
    """A white page; a grey shaded box (`under`) holding a highlighted band (`fill`) with black text."""
    im = Image.new("RGB", (600, 400), (255, 255, 255))
    d = ImageDraw.Draw(im)
    if box:
        d.rectangle([40, 40, 560, 360], fill=(under,) * 3)
    d.rectangle([60, 150, 540, 190], fill=fill)
    if text:
        for x in range(70, 400, 18):
            d.rectangle([x, 158, x + 9, 182], fill=(0, 0, 0))
        for x in range(410, 520, 12):                    # a blue link inside the highlight
            d.rectangle([x, 160, x + 5, 180], fill=(0, 0, 228))
    return im


class HighlightOnShade(unittest.TestCase):
    def test_highlight_over_a_grey_box_cleans_back_to_the_grey(self):
        tinted = tuple(round(c * 235 / 255) for c in YELLOW)          # (229, 204, 68)
        im = page(tinted, under=235)
        out, st = imaging.remove_highlight_tint(im)
        self.assertEqual(st["left"], [])
        a = np.asarray(out).astype(int)
        self.assertLessEqual(abs(int(a[170, 68].mean()) - 235), 3)    # the fill is the box's grey again
        self.assertLess(int(np.ptp(a[150:190, 60:400], axis=-1).max()), 25)  # no yellow left (the link stays blue)
        self.assertTrue(imaging.ink_kept(im, out))

    def test_a_yellow_figure_of_that_colour_stays(self):
        tinted = tuple(round(c * 235 / 255) for c in YELLOW)
        im = Image.new("RGB", (600, 400), tinted)        # a yellow infographic (Book 05 p. 181): white boxes
        d = ImageDraw.Draw(im)                            # with labels on it, no grey box
        for y in range(90, 380, 70):                     # and blue labels between them
            d.rectangle([340, y, 520, y + 6], fill=(0, 0, 228))
        for y in range(60, 340, 70):
            d.rectangle([60, y, 300, y + 40], fill=(255, 255, 255), outline=(0, 0, 0), width=2)
            d.rectangle([80, y + 15, 200, y + 25], fill=(0, 0, 0))
        out, st = imaging.remove_highlight_tint(im)
        self.assertEqual(st["bands"], 0)
        self.assertEqual(np.asarray(out).tolist(), np.asarray(im).tolist())

    def test_two_highlights_over_each_other(self):
        twice = tuple(round(c * c / 255) for c in YELLOW)              # (243, 192, 21)
        im = page(twice, box=False)
        out, st = imaging.remove_highlight_tint(im)
        self.assertEqual(st["left"], [])
        self.assertGreater(int(np.asarray(out)[170, 64].min()), 245)

    def test_ink_kept_ignores_yellow_tinted_letter_edges(self):
        before = Image.new("RGB", (40, 40), (255, 255, 255))
        ImageDraw.Draw(before).rectangle([10, 10, 30, 30], fill=(141, 125, 42))   # grey 144 under yellow
        after = Image.new("RGB", (40, 40), (255, 255, 255))
        ImageDraw.Draw(after).rectangle([10, 10, 30, 30], fill=(144, 144, 144))
        self.assertTrue(imaging.ink_kept(before, after))
        lost = Image.new("RGB", (40, 40), (255, 255, 255))
        ImageDraw.Draw(before).rectangle([10, 10, 30, 30], fill=(20, 20, 20))
        self.assertFalse(imaging.ink_kept(before, lost))


if __name__ == "__main__":
    unittest.main()
