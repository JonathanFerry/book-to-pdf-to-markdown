"""Paragraphs of indented text in the page-cited Markdown. A line indented from the page's usual margin
started a new paragraph, so every line of a block quotation, and every line of the right-hand column of a
two-column page, came out as a paragraph of its own. Now the lines of an indented run go on with their
paragraph while each line before runs to the run's right edge. The PDFs are generated here."""

from __future__ import annotations

import random
import re
import unittest
from pathlib import Path

import pikepdf

from bookcap import library, native
from bookcap.pipeline import Pipeline
from tests.helpers import TempWorkspace

WORDS = [
    "a",
    "of",
    "to",
    "in",
    "the",
    "and",
    "was",
    "keeper",
    "amber",
    "basin",
    "cinder",
    "ember",
    "falcon",
    "granite",
    "harbor",
    "lantern",
    "meadow",
    "orchard",
    "pebble",
    "quarry",
    "willow",
    "river",
    "counted",
    "morning",
    "thistle",
    "bramble",
    "folded",
    "copper",
    "saddle",
    "evening",
    "slowly",
]


def filled(k: int, width: int) -> str:
    """A line of exactly `width` characters, words chosen at random (seed `k`) so that the spaces of one
    line don't stand above those of the next (in Courier, aligned spaces would look like gutters)."""
    rng = random.Random(k)
    out = ""
    while True:
        w = rng.choice(WORDS)
        if len(out) + 1 + len(w) > width:
            need = width - len(out) - 1
            return out + " " + "abcdefghijklmnopqrstuvwxyz"[:need] if need > 0 else out + "s" * (width - len(out))
        out = (out + " " + w).strip()


def text_pdf(path: Path, pages: list[list[tuple[float, float, str]]]) -> None:
    """A PDF whose text layer draws each (x, y, text) in Courier 11 pt."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Courier,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
    )
    for lines in pages:
        ops = [f"BT /F1 11 Tf 1 0 0 1 {x} {y} Tm ({t}) Tj ET" for x, y, t in lines]
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
            Contents=pikepdf.Stream(pdf, "\n".join(ops).encode("latin-1")),
        )
        pdf.pages.append(pikepdf.Page(page))
    pdf.save(path)


def quotation_page() -> list[tuple[float, float, str]]:
    y, out = 780.0, []
    for k in range(8):  # body, then a block quotation indented 50 pt, then body again
        out.append((60, y, filled(k, 80) if k < 7 else "the river and the end of the sentence before it."))
        y -= 14
    for k in range(4):
        out.append((110, y, filled(k + 3, 64) if k < 3 else "Quoted line four ends the quotation here."))
        y -= 14
    for k in range(8):
        out.append((60, y, filled(k + 5, 80)))
        y -= 14
    return out


def columns_page() -> list[tuple[float, float, str]]:
    out = []
    for col, x in enumerate((50, 340)):  # 26 Courier characters are 172 pt: a gutter of 118 pt
        y = 720.0  # below the page's top tenth (a running head's place)
        for k in range(24):
            if col == 1 and k == 11:
                t = "and so it ends."  # a paragraph's short last line; the next opens a paragraph
            else:
                t = filled(k + 7 * col, 26)
            out.append((x + (12 if col == 1 and k == 12 else 0), y, t))
            y -= 12.5  # 11 pt type on 12.5 pt: a book's leading
    return out


def body_page(k0: int) -> list[tuple[float, float, str]]:
    return [(60, 780 - 14 * k, filled(k + k0, 80)) for k in range(30)]


@unittest.skipUnless(native.is_macos(), "needs macOS PDFKit to validate the PDF")
class IndentedParagraphs(TempWorkspace):
    def test_block_quotation_and_second_column_keep_their_paragraphs(self):
        src = self.tmp / "layout.pdf"
        text_pdf(src, [body_page(0), quotation_page(), columns_page(), body_page(3)])
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(src), "title": "Layout", "author": "Tester"})
        self.assertEqual(Pipeline(self.cfg, b, log=lambda s: None).run(), "PDF_READY", b.m.get("validation"))
        b.load()
        md = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()
        pages = dict(re.findall(r"⟦PDF (\d+)[^⟧]*⟧\s(.*?)(?=\n⟦PDF |\n## Transcription notes)", md, re.S))
        self.assertEqual(sorted(pages), ["1", "2", "3", "4"], md)
        quote = [p for p in pages["2"].split("\n\n") if p.strip()]
        self.assertEqual(len(quote), 3, quote)  # body, the quotation, body
        self.assertTrue(quote[1].startswith(filled(3, 64)) and quote[1].endswith("ends the quotation here."))
        cols = [p for p in pages["3"].split("\n\n") if p.strip()]
        # column one is one paragraph; column two is two (its paragraph break), not 24 one-line paragraphs
        self.assertEqual(len(cols), 3, cols)
        self.assertTrue(cols[1].endswith("and so it ends."))


if __name__ == "__main__":
    unittest.main()
