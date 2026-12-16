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
        for y in (40, 70, 100, 130):  # four lines of "text"; OCR will have missed y=100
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
            with Image.open(path) as im:
                w, h = im.size
            return {
                "lines": [
                    {
                        "text": "line three",
                        "box": [60, 60, w - 120, h - 120],
                        "words": [{"text": "line three", "box": [60, 60, w - 120, h - 120]}],
                    }
                ]
            }

        with tempfile.TemporaryDirectory() as td:
            p, ocr = self._page(td)
            with mock.patch("bookcap.native.call", side_effect=fake):
                added, unread = ocrfix.recover_missed_lines(ocr, p)
        self.assertEqual((added, unread), (1, 0))
        self.assertEqual([ln["text"] for ln in ocr["lines"]], ["one", "two", "line three", "four"])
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


class FigureText(unittest.TestCase):
    def test_picture_words_leave_the_text_but_body_lines_stay(self):
        from PIL import ImageFilter

        im = Image.new("L", (400, 400), 255)
        d = ImageDraw.Draw(im)
        d.rectangle((100, 40, 300, 200), fill=200)  # a photo ...
        d.rectangle((130, 100, 270, 120), fill=20)  # ... with words in it
        im.paste(im.crop((100, 40, 300, 200)).filter(ImageFilter.GaussianBlur(3)), (100, 40))  # scaled: soft
        for y in (260, 300):
            d.rectangle((20, y, 380, y + 18), fill=0)  # two crisp lines of body text
        ocr = {
            "width": 400,
            "height": 400,
            "lines": [
                {"text": "BOOK COVER TITLE", "box": [125, 95, 150, 30]},
                {"text": "The publisher prints quality books", "box": [15, 255, 370, 28]},
                {"text": "A caption next to the photo", "box": [15, 295, 370, 28]},
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            im.save(p)
            n = ocrfix.separate_figure_text(ocr, [], p)
        self.assertEqual(n, 1)
        self.assertEqual([ln["text"] for ln in ocr["figure_lines"]], ["BOOK COVER TITLE"])
        self.assertIn("A caption next to the photo", [ln["text"] for ln in ocr["lines"]])

    def test_crisp_words_on_a_cover_panel_go_with_the_picture(self):
        from PIL import ImageFilter

        im = Image.new("L", (400, 400), 255)
        d = ImageDraw.Draw(im)
        d.rectangle((20, 20, 380, 380), fill=110)  # a cover filling the page ...
        for y in (60, 120, 180):
            d.rectangle((40, y, 360, y + 20), fill=10)  # ... its title and author, scaled: soft
        im = im.filter(ImageFilter.GaussianBlur(3))
        d = ImageDraw.Draw(im)
        d.rectangle((40, 250, 300, 262), fill=210)  # a small crisp subtitle on the panel
        d.rectangle((40, 392, 300, 399), fill=0)  # a crisp line on the paper
        ocr = {
            "width": 400,
            "height": 400,
            "lines": [
                {"text": "TITLE", "box": [35, 55, 330, 30]},
                {"text": "SUBTITLE", "box": [35, 115, 330, 30]},
                {"text": "AUTHOR", "box": [35, 175, 330, 30]},
                {"text": "A Cognitive-Behavioral Approach", "box": [35, 245, 270, 22]},
                {"text": "on the paper", "box": [35, 386, 270, 14]},
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.png"
            im.save(p)
            ocrfix.separate_figure_text(ocr, [], p)
        self.assertTrue(ocr.get("picture_page"))
        self.assertIn("A Cognitive-Behavioral Approach", [ln["text"] for ln in ocr["figure_lines"]])
        self.assertEqual([ln["text"] for ln in ocr["lines"]], ["on the paper"])

    def test_without_reader_text_crisp_type_stays_and_a_picture_page_goes(self):
        with tempfile.TemporaryDirectory() as td:
            crisp = Image.new("L", (400, 200), 255)
            d = ImageDraw.Draw(crisp)
            for y in (40, 100):
                d.rectangle((20, y, 380, y + 20), fill=0)
            p = Path(td) / "crisp.png"
            crisp.save(p)
            ocr = {
                "width": 400,
                "height": 200,
                "lines": [
                    {"text": "one line", "box": [15, 35, 370, 30]},
                    {"text": "two line", "box": [15, 95, 370, 30]},
                ],
            }
            self.assertEqual(ocrfix.separate_figure_text(ocr, [], p), 0)
            # the same page scaled down and back up: soft edges, a picture
            soft = crisp.resize((50, 25)).resize((400, 200), Image.BILINEAR)
            p2 = Path(td) / "soft.png"
            soft.save(p2)
            ocr2 = {"width": 400, "height": 200, "lines": [dict(ln) for ln in ocr["lines"]]}
            self.assertEqual(ocrfix.separate_figure_text(ocr2, [], p2), 2)
            self.assertTrue(ocr2.get("picture_page"))
