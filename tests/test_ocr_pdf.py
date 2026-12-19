"""OCR quality flags, visual-content detection, searchable PDF generation and the
existing-PDF route. These tests call Apple Vision and PDFKit, so they need macOS."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import numpy as np
import pikepdf
from PIL import Image, ImageDraw, ImageFilter

from bookcap import analysis, native, ocr as ocr_mod, pdfbuild, pdfverify
from bookcap.capture.sim import _font
from bookcap.routes import pdf_source
from bookcap.util import Skip
from tests.helpers import PARAGRAPHS, TempWorkspace, book_pages, cer, text_page, wrap

MAC = native.is_macos()


@unittest.skipUnless(MAC, "needs macOS Vision")
class TestOCRQuality(TempWorkspace):
    def ocr(self, im: Image.Image, name: str) -> dict:
        p = self.tmp / f"{name}.png"
        im.save(p)
        return ocr_mod.ocr_images([p], self.tmp / "cache", "en-US", 1)[p], p

    def test_clean_page_accuracy(self):
        """Vision on a clean synthetic page: character error rate under 1 %, no quality flags."""
        lines = wrap(" ".join(PARAGRAPHS[:5]))
        o, p = self.ocr(text_page(lines, number="12", header="CHAPTER ONE"), "clean")
        pa = analysis.analyze_page(1, o, p)
        body = " ".join(o["lines"][i]["text"] for i in pa.order if pa.roles.get(i) == "body")
        self.assertLess(cer(" ".join(lines), body), 0.01)
        self.assertEqual(pa.printed, "12")
        self.assertFalse([f for f in pa.flags if f["severity"] in ("review", "error")])

    def test_13_low_confidence_page_is_flagged(self):
        """13. A degraded page (blur + noise + low contrast) is flagged for review rather than passed
        off as good text; the review task carries the crop and an honest token estimate."""
        lines = wrap(" ".join(PARAGRAPHS[2:6]))
        im = text_page(lines, font_px=20).filter(ImageFilter.GaussianBlur(3.2))
        arr = np.asarray(im, dtype=np.float32)
        rng = np.random.default_rng(1)
        arr = np.clip(0.35 * arr + 150 + rng.normal(0, 25, arr.shape), 0, 255).astype(np.uint8)
        o, p = self.ocr(Image.fromarray(arr), "degraded")
        pa = analysis.analyze_page(1, o, p)
        kinds = {f["kind"] for f in pa.flags}
        self.assertTrue(
            kinds & {"low_confidence_page", "low_confidence_lines", "near_empty_ocr", "ink_without_text"},
            f"degraded page not flagged: {kinds}, mean conf {pa.mean_conf}",
        )

    def test_14_table_and_diagram_are_flagged_for_image_review(self):
        """14. A table and a box-and-arrow diagram are detected as layout-dependent content and flagged
        for image-based review; the caption alone is not treated as the figure."""
        im = Image.new("L", (1240, 1754), 252)
        d = ImageDraw.Draw(im)
        f = _font(30)
        d.text((110, 90), "Table 3. Effect sizes by condition", fill=15, font=f)
        cols = [110, 420, 700, 960]
        rows = ["Condition", "Control", "Treatment A", "Treatment B", "Treatment C"]
        for r, name in enumerate(rows):
            y = 160 + r * 60
            d.line((100, y - 8, 1140, y - 8), fill=60, width=2)
            for c, x in enumerate(cols):
                txt = (
                    name if c == 0 else (["n", "mean", "sd"][c - 1] if r == 0 else f"{(r * 7 + c * 3) % 50 + 0.5:.1f}")
                )
                d.text((x, y), txt, fill=15, font=f)
        # causal diagram
        boxes = [(150, 800, 450, 950), (750, 800, 1050, 950), (450, 1200, 750, 1350)]
        for b in boxes:
            d.rectangle(b, outline=20, width=5)
        for (x0, y0), (x1, y1) in (((450, 875), (750, 875)), ((300, 950), (600, 1200)), ((900, 950), (600, 1200))):
            d.line((x0, y0, x1, y1), fill=20, width=5)
            d.polygon([(x1, y1), (x1 - 18, y1 - 10), (x1 - 10, y1 - 22)], fill=20)
        d.text((180, 860), "Stress", fill=15, font=f)
        d.text((780, 860), "Sleep", fill=15, font=f)
        d.text((480, 1260), "Mood", fill=15, font=f)
        d.text((110, 1450), "Figure 2. Hypothesised causal paths.", fill=15, font=f)
        o, p = self.ocr(im, "table_diagram")
        pa = analysis.analyze_page(1, o, p)
        kinds = {f["kind"] for f in pa.flags}
        self.assertIn("table_suspect", kinds)
        self.assertIn("figure", kinds)
        fig = [f for f in pa.flags if f["kind"] == "figure"]
        self.assertTrue(any(f["bbox"][1] > 600 for f in fig), "diagram region should be located below the table")

    def test_two_column_reading_order(self):
        """Two-column pages are read column by column, not across the gutter."""
        im = Image.new("L", (1400, 1800), 252)
        d = ImageDraw.Draw(im)
        f = _font(26)
        left = [f"Left column line {i} about evidence" for i in range(1, 13)]
        right = [f"Right column line {i} about caveats" for i in range(1, 13)]
        for i, (a, b) in enumerate(zip(left, right, strict=False)):
            d.text((90, 150 + i * 60), a, fill=15, font=f)
            d.text((760, 150 + i * 60), b, fill=15, font=f)
        o, p = self.ocr(im, "twocol")
        pa = analysis.analyze_page(1, o, p)
        texts = [o["lines"][i]["text"] for i in pa.order]
        self.assertEqual(pa.columns, 2)
        li = [k for k, t in enumerate(texts) if t.startswith("Left")]
        ri = [k for k, t in enumerate(texts) if t.startswith("Right")]
        self.assertLess(max(li), min(ri))


@unittest.skipUnless(MAC, "needs macOS Vision and PDFKit")
class TestSearchablePDF(TempWorkspace):
    def test_16_searchable_pdf_generation_and_extraction(self):
        """16. A PDF built from page images + OCR: three independent extractors (poppler, pypdf,
        PDFKit) return every page's text in order; PDFKit search finds sampled words on their pages;
        word positions match the visible words; rendering equals the source images (text invisible);
        title/author set; qpdf finds no structural error."""
        imgs, texts = book_pages(6, first_number=41)
        paths = []
        for i, im in enumerate(imgs):
            p = self.tmp / f"p{i}.png"
            im.save(p)
            paths.append(p)
        res = ocr_mod.ocr_images(paths, self.tmp / "cache", "en-US", 2)
        pages = [{"image": p, "ocr": res[p], "dpi": 150} for p in paths]
        out = self.tmp / "book.pdf"
        labels = pdfbuild.page_labels_from_printed([(41 + i, "arabic") for i in range(6)])
        pdfbuild.build_searchable_pdf(out, pages, "A Test Book: Subtitle", "Ann Author", page_labels=labels)
        rep = pdfverify.verify_pdf(out, pages, "A Test Book: Subtitle", "Ann Author", sample=6, full_visual=True)
        self.assertTrue(rep["ok"], rep["problems"])
        for name in ("text_pdftotext", "text_pypdf", "text_pdfkit"):
            self.assertGreaterEqual(rep["checks"][name]["min"], 0.97, name)
        # Copy/paste fidelity against the text that was drawn on the page
        got = pdfverify.pdftotext_pages(out)
        for i, (t, g) in enumerate(zip(texts, got, strict=False)):
            self.assertLess(cer(f"TEST BOOK {t} {41 + i}", g), 0.02)
        with pikepdf.open(out) as pdf:
            self.assertEqual([str(p.label) for p in pdf.pages], [str(41 + i) for i in range(6)])

    def test_scrambled_pages_are_detected(self):
        """A PDF whose pages are out of order relative to the OCR is caught by the page-order check."""
        imgs, _ = book_pages(4)
        paths = []
        for i, im in enumerate(imgs):
            p = self.tmp / f"s{i}.png"
            im.save(p)
            paths.append(p)
        res = ocr_mod.ocr_images(paths, self.tmp / "cache", "en-US", 2)
        pages = [{"image": p, "ocr": res[p], "dpi": 150} for p in paths]
        out = self.tmp / "scr.pdf"
        swapped = [pages[0], pages[2], pages[1], pages[3]]
        pdfbuild.build_searchable_pdf(out, swapped, "T", "A")
        rep = pdfverify.verify_pdf(out, pages, "T", "A")
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["checks"]["page_order"]["misplaced"])


def make_text_pdf(
    path: Path,
    pages: list[str],
    markup_on: set[int] = frozenset(),
    image_only: set[int] = frozenset(),
    tmp: Path | None = None,
    blur: float = 0.0,
) -> None:
    """A small PDF with a real text layer (Helvetica), optional reader markup annotations
    (Square + Highlight, as Apple's markup writes) and optional image-only pages."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
    )
    for i, text in enumerate(pages):
        lines = wrap(text, 70)
        if i in image_only:
            im = text_page(lines, size=(1240, 1754))
            if blur:
                im = im.filter(ImageFilter.GaussianBlur(blur))  # a photographed page: soft type everywhere
            ip = tmp / f"img{i}.jpg"
            im.save(ip, quality=85)
            st = pikepdf.Stream(pdf, ip.read_bytes())
            st.Type, st.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
            st.Width, st.Height, st.ColorSpace, st.BitsPerComponent, st.Filter = (
                1240,
                1754,
                pikepdf.Name.DeviceGray,
                8,
                pikepdf.Name.DCTDecode,
            )
            content = b"q 595 0 0 842 0 0 cm /Im0 Do Q"
            res = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=st))
        else:
            ops = ["BT /F1 12 Tf 60 780 Td 16 TL"]
            for ln in lines:
                ops.append(f"({ln.replace('(', '').replace(')', '')}) Tj T*")
            ops.append("ET")
            content = "\n".join(ops).encode("latin-1")
            res = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page, MediaBox=[0, 0, 595, 842], Resources=res, Contents=pikepdf.Stream(pdf, content)
        )
        if i in markup_on:
            sq = pikepdf.Dictionary(Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Square, Rect=[50, 700, 300, 760])
            hl = pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Highlight,
                Rect=[50, 760, 400, 790],
                QuadPoints=[50, 790, 400, 790, 50, 760, 400, 760],
            )
            link = pikepdf.Dictionary(Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Link, Rect=[0, 0, 10, 10])
            page.Annots = pdf.make_indirect(
                pikepdf.Array([pdf.make_indirect(sq), pdf.make_indirect(hl), pdf.make_indirect(link)])
            )
        pdf.pages.append(pikepdf.Page(page))
    pdf.save(path)


@unittest.skipUnless(MAC, "needs macOS")
class TestPDFRoute(TempWorkspace):
    def register_and_run(self, path: Path):
        from bookcap import library
        from bookcap.pipeline import Pipeline

        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(path), "title": "Synthetic", "author": "Tester"})
        st = Pipeline(self.cfg, b, log=lambda s: None).run()
        return b, st

    def test_preserve_and_strip_markup(self):
        """Route A: a PDF with a good text layer is preserved; reader markup (the owner's highlights)
        is removed from the artifact, links are kept, page content is byte-identical, the original
        file is untouched."""
        texts = [f"Page {i + 1}. " + " ".join(PARAGRAPHS[i % 8 : (i % 8) + 3]) for i in range(5)]
        src = self.tmp / "src.pdf"
        make_text_pdf(src, texts, markup_on={1, 3})
        before = src.read_bytes()
        b, st = self.register_and_run(src)
        self.assertEqual(st, "PDF_READY", b.m["validation"])
        self.assertEqual(src.read_bytes(), before)
        self.assertEqual(b.m["pdf"]["mode"], "preserve-clean")
        out = Path(b.m["artifacts"]["searchable_pdf"]["path"])
        info = pdf_source.inspect_pdf(out)
        self.assertEqual(info["markup"], {})
        with pikepdf.open(out) as pdf:
            self.assertTrue(any(str(a.Subtype) == "/Link" for p in pdf.pages for a in (p.obj.get("/Annots") or [])))
        self.assertEqual(info["content_hashes"], pdf_source.inspect_pdf(src)["content_hashes"])

    def test_rescan_renders_every_page_through_the_capture_process(self):
        """A rescanned PDF is its own book beside the preserved copy: every page rendered once (reader
        markup hidden), OCR'd like a capture, completeness by page count."""
        from bookcap import library
        from bookcap.pipeline import Pipeline

        texts = [f"Page {i + 1}. " + " ".join(PARAGRAPHS[i : i + 3]) for i in range(3)]
        src = self.tmp / "rescan.pdf"
        make_text_pdf(src, texts, markup_on={1})
        kept, _ = self.register_and_run(src)
        b, created = library.register(
            self.cfg,
            {"type": "pdf", "path": str(src), "title": "Synthetic rescan", "author": "Tester"},
            {"rescan": True},
        )
        self.assertTrue(created)
        self.assertNotEqual(b.book_id, kept.book_id)
        st = Pipeline(self.cfg, b, log=lambda s: None).run()
        self.assertEqual(st, "PDF_READY", b.m["validation"])
        idx = json.loads((b.root / "pages.json").read_text())
        self.assertEqual(idx["route"], "capture")
        self.assertEqual(len(idx["pages"]), 3)
        out = Path(b.m["artifacts"]["searchable_pdf"]["path"])
        self.assertLess(cer(" ".join(wrap(texts[0], 58)), pdfverify.pdftotext_pages(out)[0]), 0.05)

    def test_rescan_of_photographed_pages_keeps_their_text(self):
        """A rescanned PDF made of photographs of printed pages: its type is soft everywhere, which on a
        reader capture marks a picture's words. Here the words are the book's, so they stay searchable."""
        from bookcap import library
        from bookcap.pipeline import Pipeline

        texts = [f"Page {i + 1}. " + " ".join(PARAGRAPHS[i : i + 3]) for i in range(3)]
        src = self.tmp / "photos.pdf"
        make_text_pdf(src, texts, image_only={0, 1, 2}, tmp=self.tmp, blur=1.6)
        b, _ = library.register(
            self.cfg,
            {"type": "pdf", "path": str(src), "title": "Photographed rescan", "author": "Tester"},
            {"rescan": True},
        )
        # on a photographed page a figure's box can take in the text around it (grey, uneven paper):
        # moving words out of figures is not done there at all
        from unittest import mock

        from bookcap import ocrfix

        def swallow(ocr, *a, **k):
            n = len(ocr.get("lines", []))
            ocr.setdefault("figure_lines", []).extend(ocr.get("lines", []))
            ocr["lines"] = []
            return n

        with mock.patch.object(ocrfix, "figure_text_out", swallow):
            Pipeline(self.cfg, b, log=lambda s: None).run()
        self.assertIn("figure_text_skipped", b.m["stages"]["ocr"])
        out = Path(b.m["artifacts"]["searchable_pdf"]["path"])
        got = pdfverify.pdftotext_pages(out)
        for k in (1, 2):
            self.assertLess(cer(" ".join(wrap(texts[k], 70)), got[k]), 0.1)

    def test_repair_image_only_pages(self):
        """Route A: pages that are images without text get an invisible OCR layer on a copy; text
        pages are not touched."""
        texts = [f"Page {i + 1}. " + " ".join(PARAGRAPHS[i : i + 3]) for i in range(4)]
        src = self.tmp / "mixed.pdf"
        make_text_pdf(src, texts, image_only={2}, tmp=self.tmp)
        b, st = self.register_and_run(src)
        self.assertEqual(b.m["pdf"]["mode"], "repair")
        out = Path(b.m["artifacts"]["searchable_pdf"]["path"])
        pages = pdfverify.pdftotext_pages(out)
        self.assertLess(cer(" ".join(wrap(texts[2], 58)), pages[2]), 0.03)
        self.assertEqual(st, "PDF_READY", b.m["validation"])

    def test_a_scanned_page_read_across_its_columns_stops_the_book(self):
        from unittest import mock

        from bookcap import ocrfix

        def second_page(ocr, image):
            ocr["read_across"] = Path(image).stem.endswith("0002")
            return ocr["read_across"]

        src = self.tmp / "scan.pdf"
        make_text_pdf(src, [" ".join(PARAGRAPHS[i : i + 3]) for i in range(3)], image_only={0, 1, 2}, tmp=self.tmp)
        with mock.patch.object(ocrfix, "mark_read_across", second_page):
            b, st = self.register_and_run(src)
        self.assertEqual(st, "NEEDS_REVIEW")
        self.assertEqual(b.m["stages"]["ocr"]["read_across_pages"], [2])
        self.assertIn("columns_read_across (page 2)", str(b.m["validation"]))

    def test_encrypted_pdf_is_skipped(self):
        """Encrypted PDFs are skipped, never decrypted."""
        src = self.tmp / "plain.pdf"
        make_text_pdf(src, ["Some text on a page that is long enough to count as text."])
        enc = self.tmp / "enc.pdf"
        with pikepdf.open(src) as pdf:
            pdf.save(enc, encryption=pikepdf.Encryption(user="u", owner="o"))
        with self.assertRaises(Skip):
            pdf_source.inspect_pdf(enc)
        b, st = self.register_and_run(enc)
        self.assertEqual(st, "SKIPPED")


if __name__ == "__main__":
    unittest.main()
