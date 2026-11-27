import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from bookcap import imaging, ocrfix


def _page(draw_fn):
    im = Image.new("L", (600, 400), 255)
    draw_fn(ImageDraw.Draw(im))
    return im


class LineStarts(unittest.TestCase):
    def run_on(self, im, lines):
        ocr = {"width": im.width, "height": im.height, "lines": lines}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            im.save(p)
            n = ocrfix.attach_line_starts(ocr, p)
        return n, ocr

    def line(self, text, x, y, w=300, h=30):
        return {"text": text, "box": [x, y, w, h], "words": [{"text": t, "box": [x + 40 * i, y, 35, h]}
                                                              for i, t in enumerate(text.split())]}

    def test_bullets_boxes_blanks_and_marker_lines(self):
        def draw(d):
            d.rectangle((60, 40, 68, 48), fill=0)                    # solid bullet, mid-line
            d.rectangle((58, 98, 74, 114), outline=0, width=2)       # hollow check box
            d.rectangle((30, 177, 90, 179), fill=0)                  # a blank on the baseline
            for y in (40, 100, 150, 210, 260):
                d.rectangle((100, y, 380, y + 18), fill=0)           # the text lines
        im = _page(draw)
        lines = [self.line("first item", 100, 30), self.line("second item", 100, 92),
                 self.line("happened if", 100, 150), self.line("2.", 40, 205, 25, 30),
                 self.line("next point", 100, 205), self.line("plain line", 100, 255)]
        n, ocr = self.run_on(im, lines)
        texts = [l["text"] for l in ocr["lines"]]
        self.assertIn("• first item", texts)
        self.assertIn("□ second item", texts)
        self.assertTrue(any(t.startswith("__") and t.endswith("happened if") for t in texts))
        self.assertIn("2. next point", texts)                       # the marker line joined its text
        self.assertNotIn("2.", texts)
        self.assertIn("plain line", texts)

    def test_a_dash_is_not_a_blank(self):
        def draw(d):
            d.rectangle((40, 54, 90, 57), fill=0)                    # a dash at mid-height
            d.rectangle((100, 45, 380, 65), fill=0)
            for y in (120, 180):
                d.rectangle((100, y, 380, y + 18), fill=0)
        im = _page(draw)
        lines = [self.line("CHOICE", 100, 40), self.line("a", 100, 115), self.line("b", 100, 175)]
        _, ocr = self.run_on(im, lines)
        self.assertEqual(ocr["lines"][0]["text"], "CHOICE")


class HighlightOverPicture(unittest.TestCase):
    def test_multiplied_greys_come_back(self):
        hl = np.array(imaging.BOOKS_HIGHLIGHTS[next(iter(imaging.BOOKS_HIGHLIGHTS))], dtype=float)
        grey = np.full((200, 300), 255.0)
        grey[40:160, 30:270] = 210                                   # a grey form box
        grey[60:70, 50:250] = 20                                     # text in it
        rgb = (grey[..., None] * hl / 255.0).round().astype(np.uint8)
        out, st = imaging.remove_highlight_tint(Image.fromarray(rgb))
        a = np.asarray(out.convert("RGB")).astype(int)
        self.assertGreaterEqual(st["bands"], 1)
        self.assertLess(abs(a[100, 150] - 210).max(), 4)
        self.assertLess(abs(a[10, 10] - 255).max(), 4)


if __name__ == "__main__":
    unittest.main()


class Baselines(unittest.TestCase):
    def test_baseline_from_ink_not_box(self):
        im = Image.new("L", (600, 200), 255)
        d = ImageDraw.Draw(im)
        d.rectangle((20, 60, 400, 80), fill=0)            # small letters: x-height 20, baseline at 80
        for x in range(30, 390, 40):
            d.rectangle((x, 45, x + 3, 60), fill=0)       # ascenders
        d.rectangle((200, 80, 204, 90), fill=0)           # one descender
        ocr = {"width": 600, "height": 200, "lines": [{"text": "x", "box": [20, 40, 380, 70]}]}   # a box too tall
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            im.save(p)
            self.assertEqual(ocrfix.measure_baselines(ocr, p), 1)
        self.assertAlmostEqual(ocr["lines"][0]["baseline"], 81, delta=1.5)
        self.assertAlmostEqual(ocr["lines"][0]["x_height"], 21, delta=2)
