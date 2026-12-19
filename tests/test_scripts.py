"""Text in every script, not only a-z. Lines without a Latin letter were deleted as ornaments (Russian,
Greek, Arabic, Hebrew and Chinese lines vanished from OCR'd pages); the text-layer and second-extraction
checks counted only a-z and 0-9, so a wrong Russian text layer "agreed" at 1.000 and an EPUB in Arabic
was certified on no evidence; the Cyrillic look-alike fixer turned Russian words into Latin ones; and a
right-to-left PDF gave reversed Markdown with no flag. Every text here is invented."""

from __future__ import annotations

import json
import random
import re
import string
import unittest
from pathlib import Path
from types import SimpleNamespace

from bookcap import native, ocr as ocr_mod, ocrfix, pdfverify, validate
from bookcap.routes import pdf_source
from bookcap.util import has_letter, rtl_letters, word_chars
from tests.helpers import TempWorkspace, needs_word_list

MAC = native.is_macos()

RUSSIAN = "Старый смотритель маяка считал цапель"
RUSSIAN_OTHER = "Молодой рыбак продавал синие сети у моста"
GREEK = "Ο γέρος φαροφύλακας μετρούσε ερωδιούς"
ARABIC = "كان حارس المنارة العجوز يعد طيور البلشون"
HEBREW = "שומר המגדלור הזקן ספר אנפות בכל בוקר"
CHINESE = "老灯塔看守人每天早上数苍鹭"


def line(text: str) -> dict:
    return {"text": text, "confidence": 0.9, "box": [10, 10, 300, 20], "words": [{"text": w} for w in text.split()]}


class Letters(unittest.TestCase):
    def test_ascii_is_counted_exactly_as_before(self):
        """For ASCII text the shared helper is the old [a-z0-9] rule: English results do not move."""
        rng = random.Random(7)
        for _ in range(500):
            s = "".join(rng.choice(string.printable) for _ in range(rng.randint(0, 80)))
            self.assertEqual(word_chars(s), re.sub(r"[^0-9a-z]", "", s.lower()), s)
            self.assertEqual(word_chars(s, digits=False, lower=False), re.sub(r"[^A-Za-z]", "", s), s)
            self.assertEqual(has_letter(s), bool(re.search(r"[A-Za-z]", s)), s)

    def test_every_script_counts(self):
        for text in (RUSSIAN, GREEK, ARABIC, HEBREW, CHINESE):
            with self.subTest(text=text):
                self.assertTrue(has_letter(text))
                self.assertGreaterEqual(len(word_chars(text)), 10)
        self.assertEqual(word_chars("ﬁnd ²"), "find")  # a ligature normalized; a superscript mark is no digit
        self.assertFalse(has_letter("— * · 1905 ~"))

    def test_right_to_left_letters(self):
        self.assertGreater(rtl_letters(ARABIC), 20)
        self.assertGreater(rtl_letters(HEBREW), 20)
        self.assertEqual(rtl_letters(RUSSIAN + " plain English 1905"), 0)


class Ornaments(unittest.TestCase):
    def test_lines_in_other_scripts_are_text_not_ornaments(self):
        o = {
            "lines": [
                line("An English line before the quotation."),
                *(line(t) for t in (RUSSIAN, GREEK, ARABIC, HEBREW, CHINESE)),
                line("* * *"),
                line("_20"),
                line("~~ ~~"),
                line("3"),
                line("IV"),
            ]
        }
        self.assertEqual(ocrfix.drop_ornaments(o), 3)
        kept = [ln["text"] for ln in o["lines"]]
        for t in (RUSSIAN, GREEK, ARABIC, HEBREW, CHINESE, "3", "IV"):
            self.assertIn(t, kept)


class Lookalikes(unittest.TestCase):
    def fixed(self, text: str, cyrillic_expected: bool = False) -> str:
        o = {"lines": [line(text)]}
        ocrfix.fix_lookalikes(o, cyrillic_expected)
        return o["lines"][0]["text"]

    def test_russian_words_made_of_look_alikes_stay_russian(self):
        for text in ("КАРТА", "ТОМ", "Ехо", "ТОМ 2", "КАРТА 1905", "СТО ОКОН"):
            with self.subTest(text=text):
                self.assertEqual(self.fixed(text), text)

    @needs_word_list
    def test_latin_read_as_cyrillic_is_still_repaired(self):
        self.assertEqual(self.fixed("З Мау 1905"), "3 May 1905")
        self.assertEqual(self.fixed("Mаy 1905"), "May 1905")  # a Cyrillic а inside a Latin word
        self.assertEqual(self.fixed("Тhe river and the НОТЕL"), "The river and the HOTEL")

    def test_nothing_is_replaced_when_cyrillic_is_expected(self):
        self.assertEqual(self.fixed("З Мау 1905", cyrillic_expected=True), "З Мау 1905")
        self.assertTrue(ocr_mod.cyrillic_expected("ru-RU,en-US"))
        self.assertTrue(ocr_mod.cyrillic_expected(["uk-UA"]))
        self.assertFalse(ocr_mod.cyrillic_expected("en-US"))


class Agreement(unittest.TestCase):
    def test_a_wrong_layer_in_another_script_disagrees(self):
        """A Russian text layer that says something else than the page compared nothing and scored 1.000."""
        self.assertLess(pdfverify.similarity(RUSSIAN_OTHER, RUSSIAN), 0.6)
        self.assertEqual(pdfverify.similarity(RUSSIAN, RUSSIAN), 1.0)
        layer = [{"lines": [{"text": RUSSIAN_OTHER}] * 3}]
        ocr = {1: {"lines": [{"text": RUSSIAN}] * 3}}
        agree = pdf_source.text_layer_agreement(layer, ocr)
        self.assertIn(1, agree)
        self.assertLess(agree[1], 0.6)

    def test_too_little_text_is_not_compared(self):
        self.assertEqual(pdf_source.text_layer_agreement([{"lines": [{"text": "x"}]}], {1: {"lines": []}}), {})


class EpubSecondExtraction(TempWorkspace):
    def evaluate(self, blocks: list[str], second: list[str]) -> dict:
        root = self.tmp / "book"
        (root / "work").mkdir(parents=True, exist_ok=True)
        data = {"blocks": [[["p", t]] for t in blocks], "second": second}
        (root / "work" / "epub_text.json").write_text(json.dumps(data), encoding="utf-8")
        pl = SimpleNamespace(book=SimpleNamespace(root=root, m={"artifacts": {}}))
        return validate.evaluate_epub(pl, {"toc_entries": 1})

    def test_text_in_other_scripts_is_compared(self):
        blocks = [RUSSIAN * 2, ARABIC * 2, CHINESE * 3]
        r = self.evaluate(blocks, blocks)
        self.assertEqual(r["decision"], "PDF_READY")
        self.assertEqual(len(r["pdf"]["checks"]["second_extraction"]), 3)
        r = self.evaluate(blocks, [RUSSIAN_OTHER * 2, ARABIC * 2, CHINESE * 3])
        self.assertEqual(r["decision"], "NEEDS_REVIEW")

    def test_nothing_compared_is_not_a_pass(self):
        """An EPUB of pictures (or of text no extractor reads) was certified: "agrees on all 0 items"."""
        r = self.evaluate(["", ""], ["", ""])
        self.assertEqual(r["decision"], "NEEDS_REVIEW")
        self.assertIn("not compared", r["blocking"][0])


class RightToLeft(unittest.TestCase):
    def test_pages_with_a_right_to_left_passage(self):
        pages = {1: [line("English only.")], 2: [line(HEBREW)], 3: [line(ARABIC)], 4: [line("א")]}
        pl = SimpleNamespace(ocr_for=lambda e: {"lines": pages[e["index"]]})
        self.assertEqual(validate.rtl_pages(pl, {"pages": [{"index": i} for i in pages]}), [2, 3])


def _draw_page(lines: list[str], path: Path, size=(1240, 1754)) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 34)
    im = Image.new("L", size, 252)
    d = ImageDraw.Draw(im)
    for i, t in enumerate(lines):
        d.text((110, 110 + 54 * i), t, fill=15, font=font)
    im.save(path)
    return path


@unittest.skipUnless(MAC, "needs macOS Vision and PDFKit")
class ScannedPagesInOtherScripts(TempWorkspace):
    ENGLISH = [
        "The keeper of the lighthouse counted herons every",
        "morning, and the copper kettle sang by the ferry",
        "landing while the tide came slowly over the stones.",
    ]

    def scanned_pdf(
        self, pages: list[list[str]], layers: list[list[str]] | None = None, rtl: bool | set[int] = False
    ) -> Path:
        """An image-only PDF of these pages; with `layers`, an invisible text layer saying those lines.
        `rtl`: the page's lines (all pages, or these 0-based pages) are drawn right to left (Pillow draws
        characters in the order given)."""
        from bookcap import pdfbuild

        built = []
        for i, lines in enumerate(pages):
            backwards = rtl if isinstance(rtl, bool) else i in rtl
            img = _draw_page([t[::-1] for t in lines] if backwards else lines, self.tmp / f"page{i}.png")
            text = (layers or pages)[i] if layers else []
            ocr = {
                "width": 1240,
                "height": 1754,
                "lines": [
                    {"text": t, "confidence": 1.0, "box": [110, 110 + 54 * k, 900, 40], "words": []}
                    for k, t in enumerate(text)
                ],
            }
            built.append({"image": str(img), "ocr": ocr, "dpi": 150})
        out = self.tmp / "scan.pdf"
        pdfbuild.build_searchable_pdf(out, built, "", "")
        return out

    def run_book(self, pdf: Path, title: str):
        from bookcap import library
        from bookcap.pipeline import Pipeline

        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": title, "author": "Tester"})
        Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        md = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text() if b.state == "PDF_READY" else ""
        return b, md

    def test_a_russian_line_on_an_english_page_is_kept(self):
        pdf = self.scanned_pdf([self.ENGLISH + [RUSSIAN] + self.ENGLISH for _ in range(3)])
        b, md = self.run_book(pdf, "Mixed Lines")
        self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))
        self.assertEqual(md.count(RUSSIAN), 3)
        pages = pdfverify.pdftotext_pages(Path(b.m["artifacts"]["searchable_pdf"]["path"]))
        self.assertTrue(all(RUSSIAN in re.sub(r"\s+", " ", p) for p in pages))

    def test_a_wrong_russian_text_layer_is_replaced(self):
        page = ["Старый смотритель маяка считал цапель каждое", "утро, и медный чайник пел у причала."] * 4
        wrong = ["Молодой рыбак продавал синие сети у моста", "вечером, когда река была совсем тихой."] * 4
        self.cfg.ocr_languages = "ru-RU,en-US"
        b, md = self.run_book(self.scanned_pdf([page] * 3, layers=[wrong] * 3), "Wrong Layer")
        self.assertEqual(b.stage("acquire")["mode"], "rebuild")
        self.assertLess(max(b.stage("acquire")["text_layer_agreement"].values()), 0.85)
        self.assertNotIn("Молодой", md)
        self.assertIn("смотритель", md)

    def test_a_hebrew_page_in_an_english_book_is_marked(self):
        """Under 5% of the book's letters: the book goes on, and the Markdown marks the page, whose letters
        may be reversed (the note in the log and validation.json was the only trace)."""
        rng = random.Random(8)
        bank = " ".join(self.ENGLISH).replace(",", "").replace(".", "").split()
        english = [[" ".join(rng.choice(bank) for _ in range(8)) for _ in range(12)] for _ in range(6)]
        pages = [*english, [HEBREW] * 3]
        b, md = self.run_book(self.scanned_pdf(pages, layers=pages, rtl={6}), "One Hebrew Page")
        self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))
        marks = re.findall(r"⟦issue: right-to-left: PDF (\d+)[^⟧]*⟧", md)
        self.assertEqual(marks, ["7"])
        self.assertRegex(md, r"open_issues: [1-9]")

    def test_a_hebrew_text_layer_stops_for_review(self):
        """Right-to-left text is not supported: the book stops with that reason instead of reversed text."""
        # (Vision reads no Hebrew: its OCR is weak or too short, so the layer is kept unchecked, then stopped)
        pdf = self.scanned_pdf([[HEBREW] * 3] * 3, layers=[[HEBREW] * 3] * 3, rtl=True)
        b, _ = self.run_book(pdf, "Right To Left")
        self.assertEqual(b.state, "NEEDS_REVIEW")
        self.assertIn("right-to-left text is not supported", b.m["validation"]["blocking"][0])


if __name__ == "__main__":
    unittest.main()
