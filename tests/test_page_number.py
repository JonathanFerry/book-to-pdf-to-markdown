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


class PalettePages(unittest.TestCase):
    def test_text_page_with_blue_links_is_small_and_accurate(self):
        import pikepdf
        from PIL import ImageDraw
        from bookcap.pdfbuild import _palette_text_page
        im = Image.new("RGB", (600, 800), "white")
        d = ImageDraw.Draw(im)
        for y in range(40, 760, 30):
            d.text((20, y), "Some black text and", fill=(0, 0, 0))
            d.text((200, y), "a blue link", fill=(0, 0, 228))
        pdf = pikepdf.new()
        st = _palette_text_page(pdf, im)
        self.assertIsNotNone(st)
        self.assertEqual(int(st.BitsPerComponent), 4)
        pal = bytes(st.ColorSpace[3])
        entries = [tuple(pal[i:i + 3]) for i in range(0, len(pal), 3)]
        self.assertTrue(any(abs(r) + abs(g) + abs(b - 228) <= 40 for r, g, b in entries))   # the link blue is kept

    def test_photo_stays_jpeg(self):
        import pikepdf
        from bookcap.pdfbuild import _palette_text_page
        rng = np.random.default_rng(0)
        im = Image.fromarray(rng.integers(0, 255, (300, 300, 3), dtype=np.uint8))
        self.assertIsNone(_palette_text_page(pikepdf.new(), im))
