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
        return {
            "text": text,
            "box": [x, y, w, h],
            "words": [{"text": t, "box": [x + 40 * i, y, 35, h]} for i, t in enumerate(text.split())],
        }

    def test_bullets_boxes_blanks_and_marker_lines(self):
        def draw(d):
            d.rectangle((60, 40, 68, 48), fill=0)  # solid bullet, mid-line
            d.rectangle((58, 98, 74, 114), outline=0, width=2)  # hollow check box
            d.rectangle((30, 177, 90, 179), fill=0)  # a blank on the baseline
            for y in (40, 100, 150, 210, 260):
                d.rectangle((100, y, 380, y + 18), fill=0)  # the text lines

        im = _page(draw)
        lines = [
            self.line("first item", 100, 30),
            self.line("second item", 100, 92),
            self.line("happened if", 100, 150),
            self.line("2.", 40, 205, 25, 30),
            self.line("next point", 100, 205),
            self.line("plain line", 100, 255),
        ]
        n, ocr = self.run_on(im, lines)
        texts = [ln["text"] for ln in ocr["lines"]]
        self.assertIn("• first item", texts)
        self.assertIn("□ second item", texts)
        self.assertTrue(any(t.startswith("__") and t.endswith("happened if") for t in texts))
        self.assertIn("2. next point", texts)  # the marker line joined its text
        self.assertNotIn("2.", texts)
        self.assertIn("plain line", texts)

    def test_a_dash_is_not_a_blank(self):
        def draw(d):
            d.rectangle((40, 54, 90, 57), fill=0)  # a dash at mid-height
            d.rectangle((100, 45, 380, 65), fill=0)
            for y in (120, 180):
                d.rectangle((100, y, 380, y + 18), fill=0)

        im = _page(draw)
        lines = [self.line("CHOICE", 100, 40), self.line("a", 100, 115), self.line("b", 100, 175)]
        _, ocr = self.run_on(im, lines)
        self.assertEqual(ocr["lines"][0]["text"], "CHOICE")

    def test_nothing_from_over_a_column_gutter(self):
        """On a page in two columns, ink at the end of the left column (here a speck just outside its line's box) is
        not taken for the start of the right column's line beside it."""

        def draw(d):
            for y in (36, 96, 156):
                d.rectangle((40, y, 255, y + 18), fill=0)  # the left column's lines
                d.rectangle((300, y, 550, y + 18), fill=0)  # the right column's
            d.rectangle((262, 40, 268, 46), fill=0)  # the speck

        def lines():
            return [
                self.line(t, x, y, 215 if x == 40 else 250) for y in (30, 90, 150) for t, x in (("w", 40), ("e", 300))
            ]

        _, alone = self.run_on(_page(draw), lines())
        self.assertEqual(alone["lines"][1]["text"], "\u2022 e")  # without a gutter it reads as a bullet
        im = _page(draw)
        ocr = {"width": im.width, "height": im.height, "lines": lines(), "gutter": 280.0}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            im.save(p)
            self.assertEqual(ocrfix.attach_line_starts(ocr, p), 0)
        self.assertEqual([ln["text"] for ln in ocr["lines"]], ["w", "e"] * 3)
        self.assertEqual(ocr["lines"][1]["box"], [300, 30, 250, 30])


class HighlightOverPicture(unittest.TestCase):
    def test_multiplied_greys_come_back(self):
        hl = np.array(imaging.BOOKS_HIGHLIGHTS[next(iter(imaging.BOOKS_HIGHLIGHTS))], dtype=float)
        grey = np.full((200, 300), 255.0)
        grey[40:160, 30:270] = 210  # a grey form box
        grey[60:70, 50:250] = 20  # text in it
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
        for x in range(20, 400, 12):
            d.rectangle((x, 60, x + 5, 80), fill=0)  # small letters: x-height 20, baseline at 80
        for x in range(30, 390, 40):
            d.rectangle((x, 45, x + 3, 60), fill=0)  # ascenders
        d.rectangle((200, 80, 204, 90), fill=0)  # one descender
        ocr = {"width": 600, "height": 200, "lines": [{"text": "x", "box": [20, 40, 380, 70]}]}  # a box too tall
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            im.save(p)
            self.assertEqual(ocrfix.measure_baselines(ocr, p), 1)
        self.assertAlmostEqual(ocr["lines"][0]["baseline"], 81, delta=1.5)
        self.assertAlmostEqual(ocr["lines"][0]["x_height"], 21, delta=2)


class Blanks(unittest.TestCase):
    def test_blank_in_running_text_and_a_scale(self):
        im = Image.new("L", (800, 400), 255)
        d = ImageDraw.Draw(im)

        def word(x, y, w):
            for xx in range(x, x + w, 9):
                d.rectangle((xx, y, xx + 4, y + 20), fill=0)

        lines = []
        for i, y in enumerate((40, 100, 160)):
            ws = []
            for j, x in enumerate((40, 140, 240)):
                word(x, y, 80)
                ws.append({"text": f"w{i}{j}", "box": [x, y - 8, 80, 30]})
            lines.append(
                {
                    "text": " ".join(w["text"] for w in ws),
                    "box": [40, y - 8, 280, 30],
                    "words": ws,
                    "baseline": y + 21,
                    "x_height": 20,
                }
            )
        d.rectangle((330, 159 + 20, 480, 161 + 20), fill=0)  # a blank after the second row's words
        for _k, x in enumerate((60, 160, 260, 360)):  # a scale: four bars with ticks
            d.rectangle((x, 248, x + 90, 250), fill=0)
            d.line((x + 95, 250, x + 100, 238), fill=0, width=2)
        ocr = {
            "width": 800,
            "height": 400,
            "lines": lines
            + [
                {
                    "text": "a long line of running words here for context",
                    "box": [40, 292, 600, 30],
                    "words": [
                        {"text": t, "box": [40 + 70 * i, 292, 60, 30]}
                        for i, t in enumerate(["a", "long", "line", "of", "running", "words", "here"])
                    ],
                }
            ],
        }
        word(40, 300, 600)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            im.save(p)
            ocrfix.attach_blanks(ocr, p)
        texts = [ln["text"] for ln in ocr["lines"]]
        self.assertTrue(any(t.startswith("w20 w21 w22 __") for t in texts), texts)
        self.assertTrue(any(t.count("/") == 3 and set(t) <= {"_", "/"} for t in texts), texts)
