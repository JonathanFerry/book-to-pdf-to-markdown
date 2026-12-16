import unittest

import numpy as np

from bookcap import imaging
from bookcap.capture.macos import portrait_rect

SCREENS = [
    {"id": 1, "frame": [0, 0, 1512, 982], "visible": [0, 0, 1512, 949], "scale": 2},
    {"id": 25, "frame": [1512, -11, 1324, 993], "visible": [1512, -11, 1324, 963], "scale": 2},
]


class PortraitRect(unittest.TestCase):
    def test_uses_display_holding_window(self):
        (x, y, w, h), disp = portrait_rect((1662, 79, 1024, 768), SCREENS, 0.69)
        self.assertEqual(disp["id"], 25)
        self.assertTrue(x >= 1512 and x + w <= 1512 + 1324)
        self.assertEqual(y, 34)  # visible top = 982-(-11+963)=30, plus margin
        self.assertEqual(h, 963 - 8)
        self.assertAlmostEqual(w / h, 0.69, places=2)

    def test_primary_display(self):
        (x, y, w, h), disp = portrait_rect((100, 100, 800, 600), SCREENS, 0.69)
        self.assertEqual(disp["id"], 1)
        self.assertEqual(y, 982 - 949 + 4)
        self.assertLess(w, h)


def page(two: bool) -> np.ndarray:
    a = np.full((1000, 1400), 255, np.uint8)
    for r in range(100, 900, 30):
        if two:
            a[r : r + 12, 100:600] = 0
            a[r : r + 12, 800:1300] = 0
        else:
            a[r : r + 12, 200:1200] = 0
    return a


class Spread(unittest.TestCase):
    def test_two_pages(self):
        self.assertTrue(imaging.spread_evidence(page(True))["two_pages"])

    def test_one_page(self):
        self.assertFalse(imaging.spread_evidence(page(False))["two_pages"])

    def test_centred_verse_is_one_page(self):
        a = np.full((1000, 700), 255, np.uint8)
        for i, r in enumerate(range(100, 500, 40)):
            a[r : r + 14, 250 - i * 5 : 450 + i * 5] = 0
        self.assertFalse(imaging.spread_evidence(a)["two_pages"])

    def test_blank_keeps_size(self):
        import pathlib
        import tempfile

        from PIL import Image

        with tempfile.TemporaryDirectory() as d:
            src, dst = pathlib.Path(d, "s.png"), pathlib.Path(d, "p.png")
            Image.new("RGB", (100, 200), (0, 0, 0)).save(src)
            imaging.save_page_from_capture(src, dst, (0.0, 0.1, 1.0, 1.0))
            im = Image.open(dst)
            self.assertEqual(im.size, (100, 200))
            self.assertEqual(im.getpixel((50, 5)), (255, 255, 255))
            self.assertEqual(im.getpixel((50, 100)), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()


class MaskCut(unittest.TestCase):
    def test_detects_straddling_line(self):
        import pathlib
        import tempfile

        from PIL import Image

        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d, "s.png")
            a = np.full((1000, 600), 255, np.uint8)
            a[40:60, 100:500] = 0  # running title
            a[110:140, 100:500] = 0  # first text line
            Image.fromarray(a).save(f)
            self.assertTrue(imaging.mask_cuts_text(f, (0, 0.134, 1, 1)))  # 7% of a tall window
            self.assertFalse(imaging.mask_cuts_text(f, (0, 0.088, 1, 1)))  # fixed 44 pt at 2x


class ChromePoints(unittest.TestCase):
    def test_top_crop_from_points(self):
        from bookcap.capture.macos import PROFILES, MacReaderDriver

        d = MacReaderDriver(PROFILES["books"])
        d._win = {"bounds": [0, 0, 664, 963]}
        self.assertAlmostEqual(d.content_crop[1], 44 / 963)
        d._win = {"bounds": [0, 0, 1024, 768]}
        self.assertAlmostEqual(d.content_crop[1], 44 / 768)
