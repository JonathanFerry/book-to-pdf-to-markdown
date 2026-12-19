"""Every check that can stop a book does stop it.

Each test makes one check fail and expects NEEDS_REVIEW (or a failed run) with that reason, beside a clean book
that passes. The tools behind the checks are stubbed: what is tested is that a failed check is never ignored.
"""

from __future__ import annotations

import json
import zipfile
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from bookcap import library, linkaudit, native, pdfbuild, pdfverify, readercheck, validate
from bookcap.pipeline import Pipeline
from bookcap.routes import pdf_source
from bookcap.util import atomic_write_json
from tests.helpers import TempWorkspace
from tests.test_epub import make_epub

STOPS = [
    "printed_page_gap",
    "printed_page_repeat",
    "printed_page_backwards",
    "duplicate_page",
    "extra_pages",
    "near_duplicate_neighbours",
    "order_unverified",
    "ink_without_text",
    "near_empty_ocr",
    "image_unreadable",
    "blurred_photo",
    "dark_photo",
    "damaged_photo",
    "damaged_pages",
    "journal_truncated",
    "possible_duplicate_photo",
    "text_layer_figure_pages",
    "misread_text",
    "columns_read_across",
    "facing_pages",
]
VERIFIED = {"status": "verified", "evidence": [], "problems": []}


class Gate(TempWorkspace):
    """The decision about a finished book: `validate.evaluate`."""

    def setUp(self):
        super().setUp()
        pdf = self.tmp / "demo.pdf"
        Image.new("RGB", (160, 240), "white").save(pdf, "PDF")
        self.book, _ = library.register(self.cfg, {"title": "Demo", "type": "pdf", "path": str(pdf)})
        self.book.m["pdf"]["path"] = str(pdf)
        self.book.stage("acquire")["pdf_info"] = {"pages": 2}
        self.stub(validate, "verify_preserved_pdf", {"ok": True, "problems": []})
        self.stub(validate, "build_review_queue", {"items": []})

    def stub(self, where, name, result):
        p = mock.patch.object(where, name, return_value=result)
        p.start()
        self.addCleanup(p.stop)

    def evaluate(self, route="pdf", flags=(), low_pages=0, pages=2) -> dict:
        ana = [{"page": i + 1, "flags": []} for i in range(pages)]
        ana[0]["flags"] = list(flags)
        for p in ana[:low_pages]:
            p["flags"].append({"kind": "low_confidence_page", "severity": "warn", "page": p["page"], "detail": ""})
        atomic_write_json(self.book.output_dir / "analysis.json", {"book": {"flags": []}, "pages": ana})
        self.book.stage("acquire")["pdf_info"] = {"pages": getattr(self, "source_pages", pages)}
        pl = SimpleNamespace(
            book=self.book,
            route=route,
            title_author=lambda: ("Demo", ""),
            pages_index=lambda: {"route": route, "pages": [{"index": i + 1} for i in range(pages)]},
            _pdf_pages=lambda: [],
        )
        return validate.evaluate(pl)

    def stops(self, report: dict, reason: str):
        self.assertEqual(report["decision"], "NEEDS_REVIEW")
        self.assertIn(reason, " | ".join(report["blocking"]))

    def ready(self, report: dict):
        self.assertEqual((report["decision"], report["blocking"]), ("PDF_READY", []))

    def test_each_review_flag(self):
        """On the photo route, where all of them count: a PDF or a capture proves its page order in other ways."""
        self.assertEqual(set(STOPS), validate.BLOCKING)
        self.stub(validate, "photo_completeness", VERIFIED)
        self.stub(pdfverify, "verify_pdf", {"ok": True, "problems": []})
        self.ready(self.evaluate("photos"))
        for kind in STOPS:
            with self.subTest(kind):
                flag = {"kind": kind, "severity": "review", "page": 1, "detail": "shown to the operator"}
                self.stops(self.evaluate("photos", [flag]), f"{kind} (page 1): shown to the operator")
                self.ready(self.evaluate("photos", [flag | {"severity": "warn"}]))

    def test_source_and_book_have_different_page_counts(self):
        self.source_pages = 3
        self.stops(self.evaluate(), "page count mismatch")

    def test_photos_that_are_not_proven_complete(self):
        self.stub(pdfverify, "verify_pdf", {"ok": True, "problems": []})
        for status in ("heuristic", "failed"):
            with self.subTest(status):
                self.stub(
                    validate, "photo_completeness", VERIFIED | {"status": status, "problems": ["page 3: a guess"]}
                )
                self.stops(self.evaluate("photos"), f"completeness {status}: page 3: a guess")

    def test_failed_pdf_verification(self):
        self.stub(validate, "verify_preserved_pdf", {"ok": False, "problems": ["words missing"]})
        self.stops(self.evaluate(), "PDF verification failed: words missing")

    def test_too_many_pages_of_low_confidence(self):
        self.ready(self.evaluate(low_pages=2, pages=100))
        self.stops(self.evaluate(low_pages=3, pages=100), "3 page(s) with low OCR confidence")

    def test_a_right_to_left_book(self):
        self.stub(validate, "rtl_census", {"pages": [1], "rtl_letters": 4, "letters": 100})
        self.ready(self.evaluate())
        self.stub(validate, "rtl_census", {"pages": [1], "rtl_letters": 6, "letters": 100})
        self.stops(self.evaluate(), "right-to-left text is not supported")

    def captured(self, reader: dict) -> dict:
        self.stub(validate, "capture_completeness", VERIFIED)
        self.stub(pdfverify, "verify_pdf", {"ok": True, "problems": []})
        self.stub(readercheck, "check", reader)
        return self.evaluate(route="capture")

    def test_text_differs_from_the_readers_own(self):
        good = {"available": True, "ok": True, "failed_pages": [], "pages": {}, "rates": {"coverage": 1, "letters": 1}}
        self.ready(self.captured(good))
        page = {"failed_pages": [1], "pages": {1: {"lost": ["a lost line"], "letters": 0.9}}}
        self.stops(self.captured(good | page | {"ok": False}), "words missing from the PDF: 'a lost line'")
        self.stops(
            self.captured(good | {"ok": False, "rates": {"coverage": 0.9, "letters": 1}}), "book coverage 90.00%"
        )

    def test_broken_links(self):
        self.book.stage("pdf")["links"] = {"web": 1, "internal": 1, "unresolved": []}
        self.stub(linkaudit, "audit", {"problems": [], "checked": 1, "kinds": {}})
        self.stub(pdfbuild, "verify_links", [])
        none = {"available": False}
        self.ready(self.captured(none))
        self.stub(pdfbuild, "verify_links", ["a link leads nowhere"])
        self.stops(self.captured(none), "links: a link leads nowhere")


class CaptureProof(TempWorkspace):
    """Apple Books: the start, every page turn and the end must each be proven."""

    def completeness(self, start=True, turns=("start", "backstep"), end=True) -> dict:
        journal = self.tmp / "captures.jsonl"
        journal.write_text("".join(json.dumps({"seq": i, "verified": v}) + "\n" for i, v in enumerate(turns, 1)))
        cap = {"start": {"verified": start}, "end": {"verified": end}}
        book = SimpleNamespace(m={"capture": cap, "suspects": []}, captures_journal=journal)
        return validate.capture_completeness(SimpleNamespace(book=book))

    def test_each_part(self):
        self.assertEqual(self.completeness()["status"], "verified")
        for args, reason in (
            ({"start": False}, "start of book not proven"),
            ({"turns": ("start", "backstep", "guess")}, "1 screen(s) committed without adjacency proof"),
            ({"end": False}, "end of book not proven"),
        ):
            with self.subTest(reason):
                got = self.completeness(**args)
                self.assertEqual(got["status"], "heuristic")
                self.assertIn(reason, " | ".join(got["problems"]))


class PreservedPdf(TempWorkspace):
    """A source PDF that is kept: `validate.verify_preserved_pdf`."""

    TEXT = "The harbour master walked along the quay every morning before the boats came in."

    def problems(self, *, info=None, hashes=("a", "b"), qpdf=0, second=None, text=TEXT, find=True) -> list[str]:
        word = {"words": [{"text": t} for t in ("The", "harbour", "everyone", "morning")], "text": self.TEXT}
        clean = {"pages": 2, "markup": {}, "content_hashes": ["a", "b"], "docinfo": {"Title": "Demo"}}
        pl = SimpleNamespace(
            pages_index=lambda: {"mode": "preserve", "base_pdf": "base.pdf", "pages": [{"index": 1}, {"index": 2}]},
            absp=lambda p: self.tmp / p,
            ocr_for=lambda e: {"lines": [word]},
        )
        finds = [{"query": "everyone", "pages": [1, 2] if find else []}]
        final = clean | {"content_hashes": list(hashes)} | (info or {})
        patches = [
            mock.patch.object(
                pdf_source, "inspect_pdf", side_effect=lambda p: clean if p.name == "base.pdf" else final
            ),
            mock.patch("bookcap.util.run", return_value=SimpleNamespace(returncode=qpdf, stdout="", stderr="")),
            mock.patch.object(pdfverify, "pdftotext_pages", return_value=[self.TEXT, text]),
            mock.patch.object(pdfverify, "pypdf_pages", return_value=[self.TEXT, second or text]),
            mock.patch.object(
                native, "pdfcheck", return_value={"page_count": 2, "title": "Demo", "author": "", "finds": finds}
            ),
        ]
        for p in patches:
            p.start()
        try:
            got = validate.verify_preserved_pdf(pl, self.tmp / "final.pdf", "Demo", "")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(got["ok"], not got["problems"])
        return got["problems"]

    def test_each_check(self):
        self.assertEqual(self.problems(), [])
        for args, reason in (
            ({"info": {"pages": 3}}, "page count changed"),
            ({"info": {"markup": {"/Highlight": 1}}}, "markup annotations remain"),
            ({"hashes": ("a", "x")}, "page content changed on pages [2]"),
            ({"qpdf": 2}, "qpdf --check reports errors"),
            ({"second": self.TEXT.replace("harbour master", "")}, "extract different content on 1 page(s): [2]"),
            ({"text": ""}, "1 inked page(s) still have no text layer: [2]"),
            ({"find": False}, "PDFKit search missed"),
            ({"info": {"docinfo": {}}}, "title metadata not set"),
        ):
            with self.subTest(reason):
                self.assertIn(reason, " | ".join(self.problems(**args)))

    def test_a_page_with_ink_is_never_called_blank(self):
        pages = [{"page": n, "chars": c, "ink": ink} for n, c, ink in ((1, 0, 0.001), (2, 0, 0.004), (3, 900, 0.05))]
        self.assertEqual(pdf_source.pages_without_text(pages), ([2], [1]))


class Epub(TempWorkspace):
    def test_contents_entry_that_leads_nowhere(self):
        text = "The harbour master walked along the quay every morning."
        atomic_write_json(self.tmp / "work" / "epub_text.json", {"blocks": [[["p", text]]], "second": [text]})
        pl = SimpleNamespace(book=SimpleNamespace(root=self.tmp, m={"artifacts": {}}))
        self.assertEqual(validate.evaluate_epub(pl, {"toc_entries": 1})["decision"], "PDF_READY")
        got = validate.evaluate_epub(pl, {"toc_entries": 1, "toc_unresolved": ["ch9.xhtml"]})
        self.assertEqual(got["decision"], "NEEDS_REVIEW")
        self.assertIn("contents entries do not resolve", got["blocking"][0])

    def test_second_extraction_finds_other_text(self):
        text = "The harbour master walked along the quay every morning."
        blocks = {"blocks": [[["p", text]]], "second": [text + " Then the boats came in, one by one."]}
        atomic_write_json(self.tmp / "work" / "epub_text.json", blocks)
        pl = SimpleNamespace(book=SimpleNamespace(root=self.tmp, m={"artifacts": {}}))
        got = validate.evaluate_epub(pl, {"toc_entries": 1})
        self.assertEqual(got["decision"], "NEEDS_REVIEW")
        self.assertIn("second extraction disagrees on 1 spine item(s)", got["blocking"][0])

    def test_missing_chapter_file(self):
        whole, cut = self.tmp / "whole.epub", self.tmp / "cut.epub"
        make_epub(whole)
        with zipfile.ZipFile(whole) as a, zipfile.ZipFile(cut, "w") as z:
            for item in a.infolist():
                if not item.filename.endswith("ch2.xhtml"):
                    z.writestr(item, a.read(item))
        book, _ = library.register(self.cfg, {"type": "epub", "path": str(cut), "title": "Cut", "author": "A"})
        self.assertEqual(Pipeline(self.cfg, book, log=lambda s: None).run(), "FAILED")
        self.assertIn("spine references missing files: ['OEBPS/ch2.xhtml']", json.dumps(book.m["failures"]))
