"""The real pipeline without a Mac: stand-ins for the two Apple services it calls.

Conversion needs Apple Vision (OCR) and PDFKit (one of three PDF readers), so on Linux most of `pipeline.py` never
ran in a test. `AppleStandIns` replaces those calls, and nothing else: every stage, the manifest, Poppler, pypdf and
qpdf are the real ones. What it proves is how the pipeline behaves (resume, retry, stop, replace a file), not how
well Vision reads: the stand-in "reads" a page by giving back the words the fixture was made with, in their places.
The tests that need the real services stay in the macOS job.
"""

from __future__ import annotations

import html.parser
import re
import shutil
import unittest
from pathlib import Path
from unittest import mock

import pikepdf
import pypdf
from PIL import Image, ImageOps

from bookcap import library, native, ocr as ocr_mod, pdfverify
from bookcap.capture.sim import Faults, SimReader, _font, make_text_screens
from bookcap.manifest import Book
from bookcap.pipeline import Pipeline
from bookcap.routes import epub_source
from bookcap.util import atomic_write_json
from tests.helpers import PARAGRAPHS, TempWorkspace, text_page, wrap
from tests.test_ocr_pdf import make_text_pdf

needs_pdf_tools = unittest.skipUnless(
    all(shutil.which(t) for t in ("pdftotext", "pdftoppm", "pdfinfo", "qpdf")), "needs Poppler and qpdf"
)


def page_texts(n: int) -> list[str]:
    """n invented pages, each with its own words."""
    return [f"Page {i + 1} begins here. " + " ".join(PARAGRAPHS[(i + k) % 8] for k in range(4)) for i in range(n)]


def drawn_page(text: str, number: str | None = None) -> tuple[Image.Image, dict]:
    """A printed page with `text`, and what a perfect reader finds on it (OCR's JSON shape)."""
    lines, font, small = wrap(text), _font(34), _font(25)
    im = text_page(lines, number=number)
    rows = [(110.0, 110.0 + k * int(34 * 1.55), 34.0, font, line) for k, line in enumerate(lines)]
    if number:
        rows.append((im.width // 2 - 20.0, float(int(im.height * 0.95)), 25.0, small, number))
    out = []
    for x0, y, h, f, line in rows:
        x, words = x0, []
        for w in line.split():
            words.append({"text": w, "box": [x, y, f.getlength(w), h]})
            x += f.getlength(w + " ")
        out.append({"text": line, "box": [x0, y, x - x0, h], "words": words, "confidence": 1.0})
    return im, {"width": im.width, "height": im.height, "lines": out}


class AppleStandIns:
    """`printed`: a PDF with a text layer that says what each page image shows. Page images are matched to its pages
    by the number in their file name (page_0003.png, p-3.png)."""

    def __init__(self, printed: Path | None = None):
        self.pages = ocr_mod.text_layer_pages(printed) if printed else []
        self.photos: dict[str, dict] = {}  # a photo's working copy (named by its digest) -> what it shows
        self.read: list[str] = []  # the images "Vision" was asked to read, in order
        self.before_read = lambda image: None  # a test's fault: raise here, or return an error text

    def ocr_batch(self, jobs, languages="en-US", timeout=3600.0) -> list[dict]:
        out = []
        for image, dst in jobs:
            fault = self.before_read(Path(image))
            self.read.append(Path(image).name)
            if fault:
                out.append({"ok": False, "image": str(image), "error": fault})
                continue
            atomic_write_json(Path(dst), self.reading(Path(image)))
            out.append({"ok": True, "image": str(image)})
        return out

    def show_screens(self, texts: list[str], size: tuple[int, int]) -> None:
        """What the simulated reader's screens say (`make_text_screens`), where it draws them."""
        w, h = size
        font = _font(max(10, h // 40))
        self.pages = []
        for text in texts:
            lines = []
            for k, line in enumerate(text.split("\n")):
                x, y, words = float(int(w * 0.08)), float(int(h * 0.08) + k * int(h * 0.82 / 18)), []
                for word in line.split():
                    words.append({"text": word, "box": [x, y, font.getlength(word), h / 40]})
                    x += font.getlength(word + " ")
                lines.append({"text": line, "box": [w * 0.08, y, x - w * 0.08, h / 40], "words": words})
            self.pages.append({"width": w, "height": h, "lines": lines})

    def reading(self, image: Path) -> dict:
        page = self.photos.get(image.stem) or self.pages[int(re.findall(r"\d+", image.stem)[-1]) - 1]
        with Image.open(image) as im:
            w, h = im.size
        sx, sy = w / page["width"], h / page["height"]

        def scaled(box):
            return [box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy]

        lines = [
            {
                "confidence": 1.0,
                **ln,
                "box": scaled(ln["box"]),
                "words": [{**wd, "box": scaled(wd["box"])} for wd in ln["words"]],
            }
            for ln in page["lines"]
        ]
        return {"engine": "stand-in", "width": w, "height": h, "lines": lines}

    @staticmethod
    def exif(path: Path) -> dict:
        with Image.open(path) as im:
            tags = im.getexif()
            taken = tags.get_ifd(0x8769).get(0x9003)
            return {"orientation": tags.get(0x0112, 1)} | ({"datetime_original": taken} if taken else {})

    @classmethod
    def normalize(cls, src: Path, dst: Path, max_dim=None, jpeg=None) -> dict:
        with Image.open(src) as im:
            ImageOps.exif_transpose(im).save(dst, format="PNG")
        return cls.exif(src)

    @staticmethod
    def pdfcheck(pdf: Path, finds=None, timeout=300.0) -> dict:
        """PDFKit's answer in its shape, read by Poppler (so it isn't a third opinion here)."""
        texts = pdfverify.pdftotext_pages(Path(pdf))
        info = pypdf.PdfReader(str(pdf)).metadata or {}
        return {
            "page_count": len(texts),
            "title": info.get("/Title", ""),
            "author": info.get("/Author", ""),
            "page_text": texts,
            "finds": [{"query": q, "pages": [i for i, t in enumerate(texts, 1) if q in t]} for q in finds or []],
        }

    @staticmethod
    def textutil(path: Path, spine: list[dict]) -> list[str]:
        """The second reading of an EPUB (macOS textutil), by the standard library's HTML parser."""

        class Text(html.parser.HTMLParser):
            def __init__(self):
                super().__init__()
                self.out: list[str] = []
                self.skip = 0

            def handle_starttag(self, tag, attrs):
                self.skip += tag in ("head", "style", "script")

            def handle_endtag(self, tag):
                self.skip -= tag in ("head", "style", "script")

            def handle_data(self, data):
                if not self.skip:
                    self.out.append(data)

        r = epub_source.EpubReader(path)
        got = []
        try:
            for s in spine:
                p = Text()
                p.feed(r.read(s["href"]).decode("utf-8"))
                got.append(" ".join(p.out))
        finally:
            r.close()
        return got

    def start(self, case: unittest.TestCase) -> AppleStandIns:
        no_helper = Path(shutil.which("false") or "/usr/bin/false")  # a helper that reads nothing
        for target, name, new in (
            (native, "is_macos", lambda: False),
            (native, "ensure_built", lambda: no_helper),
            (native, "_helpers", {}),  # one that an earlier test left running would still answer, with real Vision
            (native, "ocr_batch", self.ocr_batch),
            (native, "pdfcheck", self.pdfcheck),
            (native, "pdftext", lambda pdf, timeout=900: pdfverify.pdftotext_pages(Path(pdf))),
            (native, "exif", self.exif),
            (native, "normalize", self.normalize),
            (epub_source, "second_extraction", self.textutil),
        ):
            p = mock.patch.object(target, name, new)
            p.start()
            case.addCleanup(p.stop)
        return self


class PortablePipeline(TempWorkspace):
    """A workspace, PDF books made on the spot, and the pipeline with the stand-ins."""

    def pdf(self, name="demo.pdf", pages=3, **kw) -> Path:
        path = self.tmp / name
        make_text_pdf(path, page_texts(pages), tmp=self.tmp, **kw)
        with pikepdf.open(path, allow_overwriting_input=True) as pdf:  # its own bytes: a book is known by them
            pdf.docinfo["/Subject"] = name
            pdf.save(path)
        return path

    def pdf_book(self, name="demo.pdf", title="Demo Book", pages=3, **kw) -> Book:
        src = {"type": "pdf", "path": str(self.pdf(name, pages, **kw)), "title": title, "author": "A. Tester"}
        return library.register(self.cfg, src)[0]

    def stand_ins(self, pages=3) -> AppleStandIns:
        return AppleStandIns(self.pdf("printed.pdf", pages)).start(self)

    def screen_book(self, n=6, title="Demo Screens", faults=None) -> tuple[Book, AppleStandIns, SimReader]:
        """A book "on screen" in the simulated reader, whose app stays open from one run to the next."""
        screens, texts = make_text_screens(n, size=(900, 1200), seed=5)
        apple = AppleStandIns().start(self)
        apple.show_screens(texts, (900, 1200))
        book, _ = library.register(self.cfg, {"type": "sim", "title": title, "author": "A. Tester", "n": n})
        return book, apple, SimReader(screens, faults or Faults())

    def pipeline(self, book: Book, **kw) -> Pipeline:
        self.logged: list[str] = []
        return Pipeline(self.cfg, book, log=self.logged.append, **kw)

    def reopen(self, book: Book) -> Book:
        """The book as another process finds it: only what was saved."""
        return Book.open(book.root)
