"""`pdfverify.verify_pdf`: a PDF that differs from the pages it was made from never passes.

A sound PDF is built from drawn pages, then damaged in one way at a time; each damage must be reported by the check
that is there for it. Poppler, pypdf and qpdf are real; PDFKit is a stand-in (`tests/portable.py`), and a test of the
real one is in `test_ocr_pdf.py` (macOS)."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pikepdf
from PIL import Image

from bookcap import native, pdfbuild, pdfverify
from bookcap.util import BookcapError
from tests.helpers import TempWorkspace
from tests.portable import AppleStandIns, drawn_page, needs_pdf_tools, page_texts

TITLE, AUTHOR = "Demo Book", "A. Tester"


@needs_pdf_tools
class Verify(TempWorkspace):
    def setUp(self):
        super().setUp()
        AppleStandIns().start(self)
        self.pages = [self.page(i, text) for i, text in enumerate(page_texts(4))]
        self.pdf = self.tmp / "sound.pdf"
        self.build(self.pdf, self.pages)

    def page(self, i: int, text: str) -> dict:
        im, ocr = drawn_page(text)
        path = self.tmp / f"page_{i + 1:04d}.png"
        im.save(path)
        return {"image": path, "ocr": ocr, "dpi": 150}

    def build(self, out: Path, pages: list[dict], title=TITLE, author=AUTHOR) -> Path:
        pdfbuild.build_searchable_pdf(out, pages, title, author)
        return out

    def problems(self, pdf: Path, pages=None, **kw) -> str:
        rep = pdfverify.verify_pdf(pdf, pages or self.pages, TITLE, AUTHOR, full_visual=True, **kw)
        self.assertEqual(rep["ok"], not rep["problems"])
        return " | ".join(rep["problems"])

    def edited(self, change) -> Path:
        out = self.tmp / "edited.pdf"
        with pikepdf.open(self.pdf) as pdf:
            kw = change(pdf) or {}
            pdf.save(out, **kw)
        return out

    def with_page(self, i: int, **kw) -> list[dict]:
        """The pages with one of them changed: what a PDF made from the wrong material looks like."""
        return [p | kw if k == i else p for k, p in enumerate(self.pages)]

    def test_a_sound_pdf_passes_every_check(self):
        rep = pdfverify.verify_pdf(self.pdf, self.pages, TITLE, AUTHOR, full_visual=True)
        self.assertEqual((rep["ok"], rep["problems"]), (True, []))
        c = rep["checks"]
        self.assertEqual(c["page_count"], {"pdf": 4, "expected": 4})
        self.assertEqual(c["visual"]["pages"], 4)
        self.assertGreater(c["word_positions"]["checked"], 0)
        self.assertGreater(c["search_pdfkit"]["queries"], 0)

    def test_a_page_too_many_or_too_few(self):
        """An added page is reported. A lost one can't be compared at all: that is an error, never a pass."""

        def add(pdf):
            pdf.pages.append(pdf.pages[0])

        def drop(pdf):
            del pdf.pages[-1]

        self.assertIn("PDF has 5 pages, expected 4", self.problems(self.edited(add)))
        with self.assertRaisesRegex(BookcapError, "after the last page"):
            self.problems(self.edited(drop))

    def test_pages_in_the_wrong_order(self):
        def swap(pdf):
            pages = list(pdf.pages)
            pdf.pages[1], pdf.pages[2] = pages[2], pages[1]

        got = self.problems(self.edited(swap))
        self.assertIn("pages out of order or scrambled: [2, 3]", got)
        self.assertIn("rendered pages differ from the source images", got)

    def test_a_line_missing_from_the_text_layer(self):
        ocr = self.pages[2]["ocr"]
        short = self.with_page(2, ocr=ocr | {"lines": ocr["lines"][:3] + ocr["lines"][4:]})
        got = self.problems(self.build(self.tmp / "short.pdf", short))
        for reader in ("pdftotext", "pypdf", "pdfkit"):
            self.assertIn(f"{reader}: 1 page(s) whose extracted text differs from OCR (first: [(3,", got)

    def test_a_page_without_any_text(self):
        bare = self.with_page(1, ocr=self.pages[1]["ocr"] | {"lines": []})
        got = self.problems(self.build(self.tmp / "bare.pdf", bare))
        self.assertIn("pdftotext: 1 page(s) whose extracted text differs from OCR (first: [(2, 0.0", got)

    def test_words_that_are_not_where_the_page_shows_them(self):
        def moved(p):
            lines = [
                ln | {"words": [w | {"box": [w["box"][0], w["box"][1] + 700, *w["box"][2:]]} for w in ln["words"]]}
                for ln in p["ocr"]["lines"]
            ]
            lines = [ln | {"box": [ln["box"][0], ln["box"][1] + 700, *ln["box"][2:]]} for ln in lines]
            return p | {"ocr": p["ocr"] | {"lines": lines}}

        got = self.problems(self.build(self.tmp / "moved.pdf", [moved(p) for p in self.pages]))
        self.assertIn("sampled words are not where the page shows them", got)
        self.assertNotIn("extracted text differs", got)  # the words are all there: only their places are wrong

    def test_a_picture_with_a_line_missing(self):
        """One line gone changes the page's mean a little and one band of it a lot."""
        with Image.open(self.pages[3]["image"]) as im:
            damaged = im.copy()
        damaged.paste(252, (100, 105, 1140, 155))
        path = self.tmp / "damaged.png"
        damaged.save(path)
        got = self.problems(self.build(self.tmp / "gap.pdf", self.with_page(3, image=path)))
        self.assertIn("part of a rendered page differs from its source image", got)

    def test_title_author_and_encryption(self):
        got = self.problems(self.build(self.tmp / "named.pdf", self.pages, "Another Book", "Nobody"))
        self.assertIn("title metadata missing or wrong", got)
        self.assertIn("author metadata missing or wrong", got)
        locked = self.edited(
            lambda pdf: {"encryption": pikepdf.Encryption(owner="test-owner", user="", R=4, aes=False, metadata=False)}
        )
        self.assertIn("PDF is encrypted", self.problems(locked))

    def test_a_damaged_file(self):
        """qpdf finds damage that the readers repair silently; a file no reader can open is an error."""
        broken = self.tmp / "broken.pdf"
        with pikepdf.open(self.pdf) as pdf:
            pdf.save(broken, object_stream_mode=pikepdf.ObjectStreamMode.disable)
        data = broken.read_bytes()
        at = data.rindex(b"startxref")
        broken.write_bytes(data[:at] + b"startxref\n12\n%%EOF\n")
        self.assertIn("qpdf --check failed", self.problems(broken))
        broken.write_bytes(data[: len(data) // 3])
        with self.assertRaises(BookcapError):
            self.problems(broken)

    def test_pdfkit_that_fails_or_finds_nothing(self):
        with mock.patch.object(native, "pdfcheck", side_effect=BookcapError("cannot open")):
            self.assertIn("PDFKit could not open the PDF: cannot open", self.problems(self.pdf))
        real = native.pdfcheck

        def blind(pdf, finds=None, **kw):
            return real(pdf, finds) | {"finds": [{"query": q, "pages": []} for q in finds or []]}

        with mock.patch.object(native, "pdfcheck", blind):
            self.assertIn("PDFKit search did not find", self.problems(self.pdf))


class OneReader(TempWorkspace):
    """A page only one extractor reads short is that extractor's reading; one that two read short is lost text."""

    TEXT = "the harbour master walked along the quay every morning before the boats came in"

    def test_who_is_short(self):
        full, short = [self.TEXT], [self.TEXT[:40]]
        low = [(1, 0.5, 0.5)]
        got = {"pdftotext": short, "pypdf": full, "pdfkit": full}
        self.assertEqual(pdfverify.extractor_only("pdftotext", low, full, got), low)
        self.assertEqual(pdfverify.extractor_only("pdftotext", low, full, got | {"pypdf": short}), [])
        self.assertEqual(pdfverify.extractor_only("pdftotext", low, full, got | {"pypdf": []}), [])
        del got["pdfkit"]  # PDFKit could not open it: one other reader is not enough
        self.assertEqual(pdfverify.extractor_only("pdftotext", low, full, got), [])
