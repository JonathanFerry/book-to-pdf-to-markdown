import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import ocrfix


def _line(y, text):
    return {"text": text, "box": [20, y, 360, 20], "words": [{"text": text, "box": [20, y, 360, 20]}]}


class MissedLines(unittest.TestCase):
    def _page(self, td):
        im = Image.new("L", (400, 300), 255)
        d = ImageDraw.Draw(im)
        for y in (40, 70, 100, 130):                  # four lines of "text"; OCR will have missed y=100
            for x in range(20, 380, 30):
                d.rectangle((x, y, x + 20, y + 20), fill=0)
        p = Path(td) / "p.png"
        im.save(p)
        ocr = {"width": 400, "height": 300, "lines": [_line(40, "one"), _line(70, "two"), _line(130, "four")]}
        return p, ocr

    def test_whole_line_reread_when_vision_skipped_it(self):
        calls = []

        def fake(cmd, path, timeout=60):
            calls.append(path)
            # the latest model returns nothing at 1x (as seen), something at 2x
            if len(calls) == 1:
                return {"lines": []}
            w, h = Image.open(path).size
            return {"lines": [{"text": "line three", "box": [60, 60, w - 120, h - 120],
                               "words": [{"text": "line three", "box": [60, 60, w - 120, h - 120]}]}]}

        with tempfile.TemporaryDirectory() as td:
            p, ocr = self._page(td)
            with mock.patch("bookcap.native.call", side_effect=fake):
                added, unread = ocrfix.recover_missed_lines(ocr, p)
        self.assertEqual((added, unread), (1, 0))
        self.assertEqual([l["text"] for l in ocr["lines"]], ["one", "two", "line three", "four"])
        y = ocr["lines"][2]["box"][1]
        self.assertTrue(90 <= y <= 105, y)

    def test_nothing_to_do_when_every_line_is_read(self):
        with tempfile.TemporaryDirectory() as td:
            p, ocr = self._page(td)
            ocr["lines"].insert(2, _line(100, "three"))
            with mock.patch("bookcap.native.call") as m:
                self.assertEqual(ocrfix.recover_missed_lines(ocr, p), (0, 0))
                m.assert_not_called()


if __name__ == "__main__":
    unittest.main()
