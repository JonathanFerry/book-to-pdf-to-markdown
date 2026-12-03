"""12-03 (Jonathan): scanned books should come out like born-digital PDFs: white paper, straight and
unwarped lines, the text block centred on pages of one size, nothing of the scanner's edge."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from bookcap import scanclean


def text_page(w=800, h=1100, bow=0.0, tilt=0.0, x0=120, edge=False, grey=False):
    """Rows of word-like dashes; bow: px a line drops at the page's sides; tilt: degrees."""
    im = Image.new("L", (w, h), 215 if grey else 255)
    d = ImageDraw.Draw(im)
    for r in range(25):
        y = 80 + r * 36
        x = x0
        while x < x0 + 520:
            ln = 20 + (x * 7 + r * 13) % 40
            for xx in range(x, x + ln, 4):
                dy = bow * ((xx - w / 2) / (w / 2)) ** 2
                d.rectangle([xx, y + dy, xx + 4, y + 12 + dy], fill=20)
            x += ln + 12
    if tilt:
        im = im.rotate(tilt, resample=Image.BICUBIC, fillcolor=215 if grey else 255)
    a = np.asarray(im).copy()
    if edge:
        a[:, -30:] = 10
    return a


def first_line_rows(a, strips=(0.17, 0.5, 0.78)):
    rows = []
    for f in strips:
        c = a[:, int(a.shape[1] * f) - 10:int(a.shape[1] * f) + 10] < 140
        rows.append(int(np.argmax(c.any(1))))
    return rows


class Clean(unittest.TestCase):
    def test_tilt_found(self):
        self.assertAlmostEqual(scanclean.skew_angle(text_page(tilt=1.2)), -1.2, delta=0.25)

    def test_edge_band_cleared_text_kept(self):
        a = scanclean.clear_edges(text_page(edge=True, x0=40))
        self.assertTrue((a[:, -25:] == 255).all())
        self.assertTrue((a[:, 40:60] < 140).any())

    def test_rule_near_top_kept(self):
        # a masthead: words, then a thick rule, inside the top 6% of the page
        a = text_page()
        a = a.copy()
        a[20:32, 100:400] = 20          # masthead words
        a[40:52, 30:770] = 20           # a thick rule across the page
        out = scanclean.clear_edges(a)
        self.assertTrue((out[20:32, 100:400] < 140).any())
        self.assertTrue((out[40:52, 30:770] < 140).any())

    def test_grey_paper_whitened(self):
        a = scanclean.whiten(text_page(grey=True))
        self.assertGreater(np.median(a), 250)
        self.assertLess(a.min(), 60)

    def test_bowed_lines_set_straight(self):
        a = text_page(bow=30)
        before = first_line_rows(a)
        self.assertGreater(max(before) - min(before), 6)
        out, px = scanclean.dewarp(a)
        after = first_line_rows(out)
        self.assertGreater(px, 5)
        self.assertLessEqual(max(after) - min(after), 3, (before, after))

    def test_flat_page_left_alone(self):
        a = text_page()
        out, px = scanclean.dewarp(a)
        self.assertEqual(px, 0.0)
        self.assertTrue((out == a).all())

    def test_columns_at_own_heights_left_alone(self):
        im = Image.new("L", (900, 1100), 255)
        d = ImageDraw.Draw(im)
        for c, off in enumerate((0, 13, 25)):
            for r in range(24):
                y = 80 + off + r * 38
                for x in range(60 + c * 280, 60 + c * 280 + 240, 30):
                    d.rectangle([x, y, x + 22, y + 12], fill=20)
        a = np.asarray(im)
        out, px = scanclean.dewarp(a)
        self.assertEqual(px, 0.0)

    def test_book_laid_out_centred_one_size(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            srcs = []
            for i, (x0, tilt) in enumerate([(60, 0), (180, 0.8), (120, -0.6)]):
                p = d / f"s{i}.png"
                Image.fromarray(text_page(x0=x0, tilt=tilt)).save(p)
                srcs.append(p)
            dsts = [d / "out" / p.name for p in srcs]
            rep = scanclean.clean_book(srcs, dsts)
            self.assertEqual(rep["straightened"], 2)
            boxes = []
            for p in dsts:
                a = np.asarray(Image.open(p))
                self.assertEqual(a.shape, (1100, 800))
                boxes.append(scanclean.content_box(a))
            for x0, y0, x1, y1 in boxes:
                self.assertLessEqual(abs((x0 + x1) / 2 - 400), 3)
            self.assertLessEqual(max(b[1] for b in boxes) - min(b[1] for b in boxes), 3)


    def test_bitonal_book_stays_black_and_white(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = d / "s.png"
            Image.fromarray(text_page(tilt=0.7)).save(src)
            dst = d / "out" / "s.png"
            rep = scanclean.clean_book([src], [dst], bitonal=True)
            self.assertTrue(rep["bitonal"])
            with Image.open(dst) as im:
                self.assertEqual(im.mode, "1")

    def test_short_page_keeps_its_place(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            srcs = []
            for i in range(3):
                p = d / f"s{i}.png"
                Image.fromarray(text_page()).save(p)
                srcs.append(p)
            # a portrait page: one small block low on the page
            a = np.full((1100, 800), 255, np.uint8)
            a[600:760, 300:500] = 30
            p = d / "short.png"
            Image.fromarray(a).save(p)
            srcs.append(p)
            dsts = [d / "out" / q.name for q in srcs]
            scanclean.clean_book(srcs, dsts)
            box = scanclean.content_box(np.asarray(Image.open(dsts[-1])))
            self.assertAlmostEqual(box[1], 600, delta=4)


    def test_colour_cover_kept_as_scanned(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cover = Image.new("RGB", (800, 1100), (205, 225, 220))      # a pale teal cover
            ImageDraw.Draw(cover).rectangle([100, 300, 700, 900], fill=(40, 110, 100))
            c, t = d / "c.png", d / "t.png"
            cover.save(c)
            Image.fromarray(text_page()).save(t)
            dsts = [d / "out" / "c.png", d / "out" / "t.png"]
            rep = scanclean.clean_book([c, t], dsts)
            self.assertEqual(rep["colour_kept"], 1)
            with Image.open(dsts[0]) as im:
                self.assertEqual(im.convert("RGB").getpixel((400, 600)), (40, 110, 100))


    def test_hairline_cleared_heading_at_edge_kept(self):
        a = np.full((1100, 800), 255, np.uint8)
        a[2, :] = 0                       # the glass's hairline along the top
        for x in range(300, 500, 14):     # a running head touching the top: letters, not a bar
            a[4:20, x:x + 9] = 20
        out = scanclean.clear_hairlines(a)
        self.assertTrue((out[2] == 255).all())
        self.assertTrue((out[4:11, 300:500] < 140).any())


    def test_crooked_box_set_square(self):
        # a dashed box whose bottom border sinks 8 px across and whose left side leans 6 px
        a = np.full((1100, 900), 255, np.uint8)
        for x in range(100, 700, 6):
            a[150:152, x:x + 4] = 0                                   # top: level
            y = 900 + int(8 * (x - 100) / 600)
            a[y:y + 2, x:x + 4] = 0                                   # bottom: sinks to the right
        for y in range(150, 900, 6):
            x = 100 - int(6 * (y - 150) / 750)
            a[y:y + 4, x:x + 2] = 0                                   # left: leans
            a[y:y + 4, 700:702] = 0                                   # right: upright
        for r in range(12):                                           # text inside the box
            for x in range(140, 640, 30):
                a[200 + r * 50:212 + r * 50, x:x + 20] = 30
        out, moved = scanclean.straighten_rules(a)
        self.assertGreater(moved, 2)
        m = out < 140
        for tr in scanclean.rule_tracks(m) + scanclean.rule_tracks(m.T):
            ys = [p[1] for p in tr]
            self.assertLessEqual(max(ys) - min(ys), 3, tr[:3])

    def test_plain_text_page_untouched(self):
        a = text_page()
        out, moved = scanclean.straighten_rules(a)
        self.assertEqual(moved, 0.0)
        self.assertTrue((out == a).all())


    def test_slanting_edge_line_cleared_page_number_kept(self):
        a = text_page()
        a = a.copy()
        for x in range(30, 770):                    # a scanner's slanting edge line along the bottom
            y = 1085 + int(10 * x / 770)
            a[min(y, 1099), x] = 0
        a[1050:1062, 390:410] = 20                  # a page number above it, cut off by blank rows
        out = scanclean.clear_edge_strays(a)
        self.assertTrue((out[1084:1100] == 255).all())
        self.assertTrue((out[1050:1062, 390:410] < 140).any())


if __name__ == "__main__":
    unittest.main()
