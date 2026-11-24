"""Links carried into a captured book's PDF: address-shaped text becomes a web/email link, a
contents entry links to the page with the matching heading, anything else is left unlinked."""

import tempfile
import unittest
from pathlib import Path

import pikepdf
from PIL import Image

from bookcap import pdfbuild


def ocr(*lines):
    return {"width": 850, "height": 1100,
            "lines": [{"text": t, "box": [100, 100 + 40 * i, 300, 30]} for i, t in enumerate(lines)]}


class Links(unittest.TestCase):
    def test_targets(self):
        lines = [{"contents", "sit quietly", "wonder"}, {"sit quietly", "body text"}, {"wonder", "more"}]
        T = pdfbuild.link_target
        self.assertEqual(T("http://www.Example.com", "", 0, lines), ("uri", "http://www.Example.com"))
        self.assertEqual(T("www.example.com", "", 0, lines), ("uri", "http://www.example.com"))
        self.assertEqual(T("tai@example.com", "", 0, lines), ("uri", "mailto:tai@example.com"))
        self.assertEqual(T("Wonder", "", 0, lines), ("page", 2))
        self.assertEqual(T("Sit Quietly", "", 0, lines), ("page", 1))
        self.assertIsNone(T("Tell a friend about this book", "", 0, lines))

    def test_annotations_written(self):
        with tempfile.TemporaryDirectory() as d:
            imgs = []
            for i in range(3):
                f = Path(d, f"p{i}.png")
                Image.new("RGB", (850, 1100), "white").save(f)
                imgs.append(f)
            pages = [
                {"image": imgs[0], "dpi": 100, "ocr": ocr("Contents", "Chapter Two", "Tell a friend"),
                 "links": [{"text": "Chapter Two", "url": "", "box": [100, 140, 300, 30]},
                           {"text": "Tell a friend", "url": "", "box": [100, 180, 300, 30]},
                           {"text": "http://example.com", "url": "", "box": [100, 220, 300, 30]}]},
                {"image": imgs[1], "dpi": 100, "ocr": ocr("Chapter One")},
                {"image": imgs[2], "dpi": 100, "ocr": ocr("Chapter Two")},
            ]
            out = Path(d, "o.pdf")
            rep = pdfbuild.build_searchable_pdf(out, pages, "T", "A")
            self.assertEqual(rep["links"], {"web": 1, "internal": 1, "unresolved": ["Tell a friend"]})
            with pikepdf.open(out) as pdf:
                annots = pdf.pages[0].obj.Annots
                self.assertEqual(len(annots), 2)
                dest = [a for a in annots if "/Dest" in a][0].Dest
                self.assertEqual(dest[0].objgen, pdf.pages[2].obj.objgen)
                rect = [float(v) for v in annots[0].Rect]
                self.assertAlmostEqual(rect[0], 72.0)                    # 100 px at 100 dpi
                self.assertAlmostEqual(rect[3], 792 - 140 * 0.72, places=1)


if __name__ == "__main__":
    unittest.main()
