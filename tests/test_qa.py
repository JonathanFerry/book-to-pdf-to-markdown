import unittest

import numpy as np
from PIL import Image, ImageDraw

from bookcap import qa
from bookcap.ocrfix import _symbol_shape, book_labels


def page_with_lines(missed=False, offset=0):
    im = Image.new("L", (800, 600), 255)
    d = ImageDraw.Draw(im)
    sel = []
    for i, y in enumerate((100, 160, 220, 280)):
        for x in range(100, 700, 10):
            d.rectangle((x, y, x + 5, y + 20), fill=0)
        sel.append({"x": 90, "y": y - 8 + (offset if i == 1 else 0), "w": 620, "h": 36, "text": "one two three four five"})
    if missed:
        d.rectangle((40, 160, 60, 180), fill=0)                   # a list number left of a line, not selected
    return im, sel


class QAChecks(unittest.TestCase):
    def test_clean_page_has_no_problems(self):
        im, sel = page_with_lines()
        r = qa.check_page(im, sel, 1.0, {"width": 800}, [], set())
        self.assertEqual(r["problems"], [])

    def test_missed_ink_and_off_centre(self):
        im, sel = page_with_lines(missed=True, offset=10)
        kinds = {p["kind"] for p in qa.check_page(im, sel, 1.0, {"width": 800}, [], set())["problems"]}
        self.assertIn("missed ink", kinds)
        self.assertIn("off-centre", kinds)

    def test_garbled_and_figure_text(self):
        im, sel = page_with_lines()
        sel[0]["text"] = "the qzx wvrt plok and mrrp"
        r = qa.check_page(im, sel, 1.0, {"width": 800}, [[80, 270, 640, 60]], {"qzx", "wvrt", "plok", "mrrp"})
        kinds = [p["kind"] for p in r["problems"]]
        self.assertIn("garbled text", kinds)
        self.assertNotIn("text in picture", kinds)               # text on a flat background stays

    def test_accepted_problems_stay_out(self):
        acc = [{"page": 3, "kind": "missed ink", "box": [40, 160, 20, 20]}]
        self.assertTrue(qa._is_accepted(acc, 3, {"kind": "missed ink", "box": [41, 161, 19, 19]}))
        self.assertFalse(qa._is_accepted(acc, 4, {"kind": "missed ink", "box": [41, 161, 19, 19]}))


class Symbols(unittest.TestCase):
    def draw(self, slash):
        im = Image.new("L", (40, 40), 255)
        d = ImageDraw.Draw(im)
        d.rectangle((5, 14, 35, 16), fill=0); d.rectangle((5, 24, 35, 26), fill=0)
        if slash:
            d.line((28, 5, 12, 35), fill=0, width=2)
        return np.asarray(im)

    def test_equals_and_not_equals(self):
        self.assertEqual(_symbol_shape(self.draw(False)), "=")
        self.assertEqual(_symbol_shape(self.draw(True)), "≠")

    def test_book_labels(self):
        ocrs = [{"lines": [{"text": "Kay:"}, {"text": "a whole line"}]}] * 3
        self.assertEqual(book_labels(ocrs), {"kay"})


if __name__ == "__main__":
    unittest.main()
