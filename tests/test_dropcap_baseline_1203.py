"""12-03: a line whose box takes in a drop cap spans two rows of text; its baseline is its own row's, not
the row above (Book 05 p. 101: "first obtaining permission..." was laid among "Empowerment failure...")."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from bookcap.ocrfix import measure_baselines


def row(a, top, x0=200, x1=1300, xh=18, asc=10):
    for x in range(x0, x1, 22):           # letters: an x-height body with an ascender every few letters
        a[top:top + xh, x:x + 14] = 0
        if (x // 22) % 4 == 0:
            a[top - asc:top, x:x + 4] = 0


class DropCapBaseline(unittest.TestCase):
    def test_two_row_box_takes_its_own_row(self):
        a = np.full((1000, 1482), 255, np.uint8)
        tops = [100, 140, 180, 220, 260, 300, 340]
        for t in tops:
            row(a, t)
        a[300:372, 140:195] = 0               # a drop cap beside rows 6 and 7
        lines = [{"text": "row", "box": [200, t - 12, 1100, 36]} for t in tops[:5]]
        lines.append({"text": "first row", "box": [200, 288, 1100, 36]})
        lines.append({"text": "second row", "box": [140, 296, 1160, 80]})     # takes in the drop cap
        ocr = {"width": 1482, "height": 1000, "lines": lines}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "p.png"
            Image.fromarray(a).save(p)
            measure_baselines(ocr, p)
        self.assertAlmostEqual(lines[5]["baseline"], 318, delta=2)
        self.assertAlmostEqual(lines[6]["baseline"], 358, delta=2)
        self.assertAlmostEqual(lines[0]["baseline"], 118, delta=2)

if __name__ == "__main__":
    unittest.main()
