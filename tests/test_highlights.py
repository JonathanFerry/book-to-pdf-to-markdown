"""Highlight removal: only the reader's own highlight colour behind text is cleaned; anything it can't
be sure of is left in place and reported."""

import unittest

import numpy as np
from PIL import Image

from bookcap import imaging

YELLOW = (249, 221, 74)


def page():
    a = np.full((400, 900, 3), 255, np.uint8)
    return a


def text_line(a, y, x0=60, x1=840, colour=(0, 0, 0)):
    for x in range(x0, x1, 18):           # letter-like strokes
        a[y + 6:y + 26, x:x + 4] = colour
        a[y + 6:y + 9, x:x + 12] = colour


def fill(a, y, x0, x1, colour):
    a[y:y + 32, x0:x1] = colour


class Highlights(unittest.TestCase):
    def clean(self, a):
        out, st = imaging.remove_highlight_tint(Image.fromarray(a))
        return np.asarray(out.convert("RGB")).astype(int), st

    def test_yellow_highlight_removed_text_kept(self):
        a = page(); fill(a, 100, 60, 600, YELLOW); text_line(a, 100, 60, 600)
        out, st = self.clean(a)
        self.assertEqual(st["bands"], 1)
        self.assertTrue((out[100:132, 300:303] >= 0).all())
        self.assertGreater(out[101, 63].min(), 240)            # background between strokes is white now
        self.assertLess(out[110, 61].max(), 40)                  # the stroke stays black

    def test_blue_link_inside_highlight_stays_blue(self):
        a = page(); fill(a, 100, 60, 600, YELLOW); text_line(a, 100, 60, 300); text_line(a, 100, 320, 600, (0, 0, 238))
        out, st = self.clean(a)
        self.assertEqual(st["bands"], 1)
        self.assertEqual(tuple(out[110, 321]), (0, 0, 238))     # link colour untouched

    def test_publishers_own_yellow_box_left_alone(self):
        a = page(); fill(a, 100, 60, 600, (255, 236, 140)); text_line(a, 100, 60, 600)
        out, st = self.clean(a)
        self.assertEqual(st["bands"], 0)
        self.assertEqual(st["left"][0]["reason"], "not a known highlight colour")
        self.assertTrue((out == a).all())

    def test_highlight_over_image_left_alone(self):
        rng = np.random.default_rng(1)
        a = page(); fill(a, 100, 60, 600, YELLOW)
        a[100:132, 300:600] = rng.integers(0, 255, (32, 300, 3))      # a photo inside the band
        out, st = self.clean(a)
        self.assertEqual(st["bands"], 0)
        self.assertIn("other colours", st["left"][0]["reason"])
        self.assertTrue((out == a).all())

    def test_grey_shading_under_highlight_comes_back_grey(self):
        # a grey-shaded table cell under the highlight is the grey times the highlight colour: it is
        # divided back out, and the shading returns as an even grey (not white, not left yellow)
        a = page(); fill(a, 100, 60, 600, YELLOW); fill(a, 100, 300, 600, (200, 180, 60))   # shading x highlight
        text_line(a, 100, 60, 600)
        out, st = self.clean(a)
        self.assertEqual(st["bands"], 1)
        cell = out[110, 400].astype(int)
        self.assertLess(cell.max() - cell.min(), 6)
        self.assertTrue(195 < cell.mean() < 215)

    def test_blue_heading_is_not_a_highlight(self):
        a = page(); text_line(a, 40, 200, 700, (30, 60, 240))
        out, st = self.clean(a)
        self.assertEqual((st["bands"], st["left"]), (0, []))
        self.assertTrue((out == a).all())


if __name__ == "__main__":
    unittest.main()


class PicturePages(unittest.TestCase):
    def test_picture_vs_unreadable_text(self):
        from bookcap.analysis import _looks_like_picture
        text = np.full((1900, 1400), 255, np.uint8)
        for y in range(150, 1750, 50):
            text[y:y + 30, 120:1280] = 0                     # lines of type
        drawing = np.full((1900, 1400), 255, np.uint8)
        drawing[300:950, 400:1000] = 40                      # one tall block
        drawing[250:260, 500:700] = 0                        # a wisp of cloud
        both = text.copy()
        both[200:800, 300:1100] = 40                         # text that OCR missed beside a picture
        self.assertFalse(_looks_like_picture(text))
        self.assertTrue(_looks_like_picture(drawing))
        self.assertFalse(_looks_like_picture(both))
