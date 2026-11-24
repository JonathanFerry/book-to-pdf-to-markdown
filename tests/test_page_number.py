import unittest

import numpy as np
from PIL import Image

from bookcap.pdfbuild import draw_page_number


class PageNumber(unittest.TestCase):
    def test_drawn_centred_in_the_footer_only(self):
        im = Image.new("L", (1488, 1926), 255)
        out = draw_page_number(im, "40–41")
        a = np.asarray(out)
        ys, xs = np.where(a < 200)
        self.assertTrue(len(ys))
        self.assertGreater(ys.min(), 1926 - 140)            # bottom margin only
        self.assertLess(abs((xs.min() + xs.max()) / 2 - 744), 4)   # centred
        self.assertEqual(int(a[a < 200].min()), 128)       # Books' grey
        self.assertTrue((np.asarray(im) == 255).all())     # the original image is untouched

    def test_scales_with_the_page(self):
        a = np.asarray(draw_page_number(Image.new("L", (744, 963), 255), "22"))
        ys, _ = np.where(a < 200)
        self.assertLessEqual(ys.max() - ys.min() + 1, 9)   # half size: ~8 px digits


if __name__ == "__main__":
    unittest.main()
