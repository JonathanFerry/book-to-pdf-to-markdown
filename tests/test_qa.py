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
        sel.append(
            {"x": 90, "y": y - 8 + (offset if i == 1 else 0), "w": 620, "h": 36, "text": "one two three four five"}
        )
    if missed:
        d.rectangle((40, 160, 60, 180), fill=0)  # a list number left of a line, not selected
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

    def test_kept_text_layer_judged_against_its_own_offset(self):
        """A source PDF's own text layer sits a little off its letters on every line (its boxes follow the
        font's ascent and descent): that is not a fault. One line clearly apart from the rest still is."""

        def page(shift, odd=0):
            im = Image.new("L", (800, 700), 255)
            d = ImageDraw.Draw(im)
            sel = []
            for i, y in enumerate((100, 160, 220, 280, 340, 400)):
                for x in range(100, 700, 10):
                    d.rectangle((x, y, x + 5, y + 20), fill=0)
                sel.append(
                    {
                        "x": 90,
                        "y": y - 8 - shift - (odd if i == 2 else 0),
                        "w": 620,
                        "h": 36,
                        "text": "one two three four five",
                    }
                )
            return im, sel

        def offc(im, sel, kept):
            return [
                p
                for p in qa.check_page(im, sel, 1.0, {"width": 800}, [], set(), kept_layer=kept)["problems"]
                if p["kind"] == "off-centre"
            ]

        im, sel = page(shift=6)  # every line ~17% high, as a publisher's layer sits
        self.assertEqual(len(offc(im, sel, kept=False)), 6)  # wrong for our own fitted layer
        self.assertEqual(offc(im, sel, kept=True), [])  # usual for a kept layer
        im, sel = page(shift=6, odd=-14)  # one line ~40% lower than the rest
        found = offc(im, sel, kept=True)
        self.assertEqual(len(found), 1)
        self.assertIn("than the page's other lines", found[0]["detail"])

    def test_garbled_and_figure_text(self):
        im, sel = page_with_lines()
        sel[0]["text"] = "the qzx wvrt plok and mrrp"
        r = qa.check_page(im, sel, 1.0, {"width": 800}, [[80, 270, 640, 60]], {"qzx", "wvrt", "plok", "mrrp"})
        kinds = [p["kind"] for p in r["problems"]]
        self.assertIn("garbled text", kinds)
        self.assertNotIn("text in picture", kinds)  # text on a flat background stays

    def test_accepted_problems_stay_out(self):
        acc = [{"page": 3, "kind": "missed ink", "box": [40, 160, 20, 20]}]
        self.assertTrue(qa._is_accepted(acc, 3, {"kind": "missed ink", "box": [41, 161, 19, 19]}))
        self.assertFalse(qa._is_accepted(acc, 4, {"kind": "missed ink", "box": [41, 161, 19, 19]}))


class Symbols(unittest.TestCase):
    def draw(self, slash):
        im = Image.new("L", (40, 40), 255)
        d = ImageDraw.Draw(im)
        d.rectangle((5, 14, 35, 16), fill=0)
        d.rectangle((5, 24, 35, 26), fill=0)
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


class QARun(unittest.TestCase):
    """qa.run over a whole book, with PDFKit's line reader replaced by a fake."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = self.root / "book.pdf"
        Image.new("RGB", (160, 240), "white").save(self.pdf, "PDF")
        self.book = SimpleNamespace(root=self.root, book_id="demo", m={"source": {"title": "Demo"}})
        Image.new("RGB", (160, 240), "white").save(self.root / "one.png")

    def index(self, pages, route="pdf"):
        from bookcap.util import atomic_write_json

        atomic_write_json(self.root / "pages.json", {"route": route, "pages": pages})

    def run_qa(self, n_pdf_pages, out_html=None, lines=None):
        from unittest import mock

        from bookcap.util import atomic_write_json

        def fake(cmd, pdf, out, timeout):
            self.assertEqual(cmd, "pdflines")
            atomic_write_json(out, {"pages": [{"w": 160, "h": 240, "lines": lines or []}] * n_pdf_pages})

        with mock.patch.object(qa.native, "call", side_effect=fake):
            return qa.run(self.book, self.pdf, out_html)

    def test_kept_text_layer_page_uses_its_analysis_image_and_ocr_path(self):
        from bookcap.util import atomic_write_json

        atomic_write_json(self.root / "ocr/text_layer/page_0001.json", {"width": 160, "height": 240, "lines": []})
        self.index(
            [
                {
                    "index": 1,
                    "ocr_kind": "text_layer",
                    "analysis_image": "one.png",
                    "ocr": "ocr/text_layer/page_0001.json",
                }
            ]
        )
        self.assertEqual(self.run_qa(1)["pages"], 1)

    def test_mixed_book_of_kept_and_ocr_pages(self):
        self.index(
            [
                {"index": 1, "analysis_image": "one.png", "ocr": "ocr/text_layer/page_0001.json"},
                {"index": 2, "image": "one.png", "ocr": "ocr/page_0002.json"},
            ]
        )
        self.assertEqual(self.run_qa(2)["pages"], 2)

    def test_different_page_counts_stop_and_leave_no_current_report(self):
        from bookcap.util import BookcapError

        self.index([{"index": i, "image": "one.png"} for i in (1, 2)])
        self.assertEqual(self.run_qa(2)["pages"], 2)  # a clean earlier run
        for n in (1, 3):
            with self.subTest(pdf_pages=n), self.assertRaises(BookcapError) as cm:
                self.run_qa(n)
            self.assertIn(f"the PDF has {n} page(s) but the book has 2", str(cm.exception))
            self.assertFalse((self.root / "qa/report.json").exists())
        self.assertTrue((self.root / "qa/report.previous.json").exists())
        with self.assertRaises(BookcapError):
            qa.accept(self.book, [1])

    def test_missing_page_image_names_the_page(self):
        from bookcap.util import BookcapError

        self.index([{"index": 1, "image": "one.png"}, {"index": 2, "image": "gone.png"}])
        with self.assertRaises(BookcapError) as cm:
            self.run_qa(2)
        self.assertIn("page 2", str(cm.exception))
        self.index([{"index": 1}])
        with self.assertRaises(BookcapError) as cm:
            self.run_qa(1)
        self.assertIn("no page image", str(cm.exception))

    def test_epub_book_is_pointed_to_its_own_checks(self):
        from bookcap.util import BookcapError

        self.index([{"index": 1}], route="epub")
        with self.assertRaises(BookcapError) as cm:
            self.run_qa(1)
        self.assertIn("EPUB", str(cm.exception))

    def test_missing_pdf_is_an_error(self):
        from bookcap.util import BookcapError

        self.index([{"index": 1, "image": "one.png"}])
        self.pdf.unlink()
        with self.assertRaises(BookcapError):
            self.run_qa(1)

    def test_html_review_with_a_flag_and_a_sample(self):
        im, sel = page_with_lines(missed=True)
        im.convert("RGB").save(self.root / "flag.png")
        clean, _ = page_with_lines()
        clean.convert("RGB").save(self.root / "clean.png")
        self.index([{"index": 1, "image": "flag.png"}, {"index": 2, "analysis_image": "clean.png"}])
        from unittest import mock

        from bookcap.util import atomic_write_json

        def fake(cmd, pdf, out, timeout):
            atomic_write_json(out, {"pages": [{"w": 800, "h": 600, "lines": sel}] * 2})

        with (
            mock.patch.object(qa.native, "call", side_effect=fake),
            mock.patch.object(qa.native, "ensure_built", return_value="true"),
        ):
            rep = qa.run(self.book, self.pdf, self.root / "review.html")
        self.assertEqual(rep["pages"], 2)
        self.assertEqual([p["page"] for p in rep["flagged_pages"]], [1])
        self.assertEqual(rep["sample"], [2])
        html = (self.root / "review.html").read_text()
        self.assertIn('data-page="1"', html)
        self.assertIn('data-page="2"', html)
