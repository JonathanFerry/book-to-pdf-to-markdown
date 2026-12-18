import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from bookcap import strip


def make_page(path: Path, blocks):
    im = Image.new("RGB", (600, 800), (250, 248, 240))
    d = ImageDraw.Draw(im)
    for x, y, w, h in blocks:
        d.rectangle([x, y, x + w, y + h], fill=(20, 20, 20))
    im.save(path)


class StripLines(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_stamp_on_its_own_line_is_painted_out_and_dropped(self):
        img = self.tmp / "page_0001.png"
        make_page(img, [(50, 100, 500, 20), (220, 400, 160, 20)])
        ocr = {
            "width": 600,
            "height": 800,
            "lines": [
                {"text": "Body text of the book", "box": [50, 100, 500, 20]},
                {"text": "OceanofPDF.com", "box": [220, 400, 160, 20]},
            ],
        }
        out, clean, n, kept = strip.strip_page(img, ocr, ["oceanofpdf.com"], self.tmp / "out")
        self.assertEqual((n, kept), (1, []))
        self.assertNotEqual(out, img)
        self.assertEqual([ln["text"] for ln in clean["lines"]], ["Body text of the book"])
        with Image.open(out) as im:
            self.assertEqual(im.getpixel((300, 410)), (250, 248, 240))  # stamp gone
            self.assertEqual(im.getpixel((300, 110)), (20, 20, 20))  # body kept
        with Image.open(img) as im:
            self.assertEqual(im.getpixel((300, 410)), (20, 20, 20))  # saved page untouched
        self.assertEqual(len(ocr["lines"]), 2)

    def test_stamp_touching_other_print_is_kept(self):
        img = self.tmp / "page_0002.png"
        make_page(img, [(220, 400, 160, 20), (150, 424, 300, 20)])
        ocr = {
            "width": 600,
            "height": 800,
            "lines": [
                {"text": "OceanofPDF.com", "box": [220, 400, 160, 20]},
                {"text": "a line right under it", "box": [150, 424, 300, 20]},
            ],
        }
        out, clean, n, kept = strip.strip_page(img, ocr, ["OceanofPDF.com"], self.tmp / "out")
        self.assertEqual((out, n), (img, 0))
        self.assertTrue(kept and "other print" in kept[0])
        self.assertIs(clean, ocr)

    def test_only_a_whole_matching_line(self):
        img = self.tmp / "page_0003.png"
        make_page(img, [(50, 100, 500, 20)])
        ocr = {
            "width": 600,
            "height": 800,
            "lines": [{"text": "Download more at OceanofPDF.com today", "box": [50, 100, 500, 20]}],
        }
        out, clean, n, _ = strip.strip_page(img, ocr, ["OceanofPDF.com"], self.tmp / "out")
        self.assertEqual((out, n), (img, 0))


if __name__ == "__main__":
    unittest.main()
