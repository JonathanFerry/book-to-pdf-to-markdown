"""Books in other scripts, end to end, and text layers in any layout. Chapter titles from a Russian or Chinese
contents page came out wrong (an ASCII-only word pattern found no words in them), and a Chinese chapter was
lost; `check.py` reported any non-Latin quote, even an absent one, as on another page; a correct two-column
text layer was replaced by OCR because it was compared in reading order; a correct Greek layer was replaced by
OCR that can't read Greek; a Chinese PDF made by macOS stopped because pypdf returns CJK radicals where
pdftotext returns the ideographs; one Hebrew line stopped an English book; Chinese lines were joined with
spaces. Every text here is invented, and every PDF is generated here."""

from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bookcap import native, ocr as ocr_mod, pdfverify, structure, textexport, validate
from bookcap.util import join_line_hyphens, normalize_text, word_chars, words
from tests.helpers import TempWorkspace

MAC = native.is_macos()
ROOT = Path(__file__).resolve().parent.parent

ARIAL = "/System/Library/Fonts/Supplemental/Arial.ttf"
HIRAGINO = "/System/Library/Fonts/Hiragino Sans GB.ttc"

BOOKS = {
    "en": (
        "Contents",
        ["The Mill", "The Ferry", "The Granary"],
        "the old miller counted herons along the copper shore while lanterns drifted past the granary and quiet "
        "bells rang over meadows",
        " ",
        "en-US",
        ARIAL,
    ),
    "ru": (
        "Содержание",
        ["Мельница", "Паром", "Амбар"],
        "старый мельник считал цапель вдоль медного берега пока фонари плыли мимо амбара и тихие колокола "
        "звенели над лугами где фермеры чинили заборы",
        " ",
        "ru-RU,en-US",
        ARIAL,
    ),
    "zh": (
        "目录",
        ["磨坊", "渡口", "粮仓"],
        "老 磨 坊 主 沿 着 铜 色 的 河 岸 数 着 苍 鹭 灯 笼 漂 过 旧 粮 仓 安 静 的 钟 声 在 草 地 上 回 响",
        "",
        "zh-Hans,en-US",
        HIRAGINO,
    ),
    "el": (
        "Περιεχόμενα",
        ["Ο μύλος", "Η βάρκα", "Η αποθήκη"],
        "ο γέρος μυλωνάς μετρούσε ερωδιούς στην χάλκινη ακτή ενώ τα φανάρια περνούσαν δίπλα στην αποθήκη "
        "και ήσυχες καμπάνες χτυπούσαν",
        " ",
        "en-US",
        ARIAL,
    ),
}


def scanned_book(
    tmp: Path,
    lang: str,
    two_columns: bool = False,
    layer: bool = True,
    layer_edit: Callable[[int, list[dict]], list[dict]] | None = None,
    more_titles: list[str] | None = None,
) -> Path:
    """A five-page book as a scan with an invisible text layer that says what is printed: a contents page
    (titles on the left, page numbers in a column on the right), a preface, and three chapters, each page with
    its folio. Laid out in points on a 420 x 595 page, drawn at 150 dpi. `two_columns`: the chapter pages are
    set in two columns. `layer` False: an image-only scan, read by OCR. `layer_edit(page, lines)`: the layer's
    lines of a page (OCR-shaped, the folio last), changed: a layer that is wrong in a chosen way. `more_titles`:
    chapters after the three, each on a page of its own and in the contents."""
    from PIL import Image, ImageDraw, ImageFont

    from bookcap import pdfbuild

    head, titles, bank, sep, _, fontp = BOOKS[lang]
    titles = titles + (more_titles or [])
    bank_words = bank.split()
    rng = random.Random(3)
    sc = 1240 / 420

    def text_lines(n: int, width: int) -> list[str]:
        out = []
        for _ in range(n):
            ws: list[str] = []
            while len(sep.join(ws)) < width:
                ws.append(rng.choice(bank_words))
            out.append(sep.join(ws))
        return out

    def page(items: list[tuple[str, float, float, float]], n: int) -> dict:
        im = Image.new("L", (1240, 1754), 252)
        d = ImageDraw.Draw(im)
        lines = []
        for t, x, y, s in [*items, (str(n), 210, 565, 9)]:
            f = ImageFont.truetype(fontp, int(s * sc))
            d.text((x * sc, (y - s) * sc), t, fill=15, font=f)
            box = [x * sc, (y - s) * sc, d.textlength(t, font=f), s * sc * 1.2]
            lines.append({"text": t, "confidence": 1.0, "box": box, "words": []})
        path = tmp / f"{lang}-{n}.png"
        im.save(path)
        if layer_edit:
            lines = layer_edit(n, lines)
        return {"image": str(path), "ocr": {"width": 1240, "height": 1754, "lines": lines if layer else []}, "dpi": 150}

    wide = 45 if lang != "zh" else 20
    entries = [
        item
        for i, t in enumerate(titles)
        for item in ((f"{i + 1}  {t}", 60, 110 + 22 * i, 12), (str(i + 3), 340, 110 + 22 * i, 12))
    ]
    pages = [page([(head, 50, 70, 16), *entries], 1)]
    pages.append(page([(t, 50, 70 + 15 * k, 11) for k, t in enumerate(text_lines(20, wide))], 2))
    for i, t in enumerate(titles):
        if two_columns:
            # paragraphs of eight lines, a gap between them, the right column's breaks four lines lower: Poppler
            # then reads the page as blocks taken from both columns in turn, Vision down each column
            def column(x: float, shift: int) -> list[tuple[str, float, float, float]]:
                ys = [110 + 13 * k + 7 * ((k + shift) // 8) for k in range(26)]
                return [
                    (t, x + (8 if (k + shift) % 8 == 0 else 0), y, 10)
                    for k, (t, y) in enumerate(zip(text_lines(26, 22), ys, strict=True))
                ]

            body = column(40, 0) + column(225, 4)
        else:
            body = [(x, 50, 110 + 15 * k, 11) for k, x in enumerate(text_lines(20, wide))]
        pages.append(page([(f"{i + 1}. {t}", 50, 70, 18), *body], i + 3))
    out = tmp / f"{lang}{'-2col' if two_columns else ''}{'' if layer else '-scan'}.pdf"
    pdfbuild.build_searchable_pdf(out, pages, "", "")
    return out


class Words(unittest.TestCase):
    def test_words_in_every_script(self):
        self.assertEqual(words("The Mill, 1905"), ["the", "mill", "1905"])
        self.assertEqual(words("1 Мельница"), ["1", "мельница"])
        self.assertEqual(words("第三章 粮仓"), ["第三章", "粮仓"])
        self.assertEqual(words("第三章粮仓", cjk_pairs=True), ["第三", "三章", "章粮", "粮仓"])
        self.assertEqual(words("3粮", cjk_pairs=True), ["3", "粮"])
        self.assertEqual(words("André Мельница", fold_accents=True), ["andre", "мельница"])
        self.assertEqual(words("ﬁnd"), ["find"])

    def test_ascii_words_are_what_they_were(self):
        rng = random.Random(11)
        alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,;:'’-—\n"
        for _ in range(300):
            s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
            self.assertEqual(words(s), re.findall(r"[a-z0-9]+", s.lower()), s)
            self.assertEqual(structure.sig(s), {w for w in re.findall(r"[a-z0-9]+", s.lower().replace("’", "'"))
                                                if w not in structure.STOP and len(w) > 1}, s)  # fmt: skip

    def test_footnote_marks_are_not_part_of_a_word(self):
        """NFKC made "The Mill¹" "the mill1", and a heading with a footnote mark matched no contents entry.
        Superscript and subscript marks, fractions and circled numbers separate words, as before 1.3.0."""
        self.assertEqual(words("1. The Mill¹"), ["1", "the", "mill"])
        self.assertEqual(words("x² and H₂O, ½ cup, ① first, a footnoteⁿ⁽³⁾"), ["x", "and", "h", "o", "cup", "first", "a", "footnote"])  # fmt: skip
        self.assertEqual(structure.sig("3 The Granary²"), structure.sig("3 The Granary"))
        self.assertEqual(word_chars("Мельница¹"), "мельница")
        self.assertEqual(words("第三章粮仓¹", cjk_pairs=True), ["第三", "三章", "章粮", "粮仓"])
        rng = random.Random(12)
        alphabet = "abcdefghijklmnopqrstuvwxyzABC0123456789 .,;'-\n¹²³⁴⁵⁰₁₂ⁿ⁽⁾½¼①"
        for _ in range(300):
            s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
            self.assertEqual(words(s), re.findall(r"[a-z0-9]+", s.lower()), s)

    def test_contents_titles_have_words(self):
        """The cause: a Russian or Chinese contents title had no words, so it matched no page."""
        self.assertEqual(structure.sig("1 Мельница"), {"мельница"})
        self.assertTrue(structure.sig("3 粮仓") <= structure.sig("3. 粮仓 老磨坊主"))
        self.assertEqual(textexport.sig("Паром"), {"паром"})
        self.assertEqual(structure.canonical_title("3粮仓"), ("Chapter 3: 粮仓", "chapter"))
        self.assertEqual(structure.canonical_title("3 The Granary"), ("Chapter 3: The Granary", "chapter"))
        es = structure.parse_contents_lines(["Содержание", "1 Мельница 3", "2 Паром 4", "3 Амбар 6"])
        self.assertEqual([e["raw_title"] for e in es], ["1 Мельница", "2 Паром", "3 Амбар"])

    def test_hyphen_at_a_line_end_in_any_script(self):
        self.assertEqual(join_line_hyphens("prod-\nucts and мель-\nница"), "products and мельница")
        self.assertEqual(join_line_hyphens("Knows-\nBest"), "Knows-\nBest")  # a capital: a real hyphen


class Radicals(unittest.TestCase):
    """A Chinese PDF typeset by macOS (PingFang through CoreText): pypdf returns CJK radicals where pdftotext
    returns the ideographs they are drawn as (⺠ for 民, ⻛ for 风, ⽼ for 老)."""

    PDFTOTEXT = "老人民在风中数着苍鹭，农民修补篱笆。" * 4
    PYPDF = PDFTOTEXT.replace("民", "⺠").replace("风", "⻛").replace("老", "⽼")

    def test_both_readings_compare_equal(self):
        self.assertEqual(normalize_text(self.PYPDF), normalize_text(self.PDFTOTEXT))
        self.assertEqual(pdfverify.content_overlap(self.PYPDF, self.PDFTOTEXT), 1.0)
        self.assertEqual(pdfverify.similarity(self.PYPDF, self.PDFTOTEXT), 1.0)

    def test_ascii_is_untouched(self):
        self.assertEqual(normalize_text("The ⟦PDF 3⟧ mark"), "The ⟦PDF 3⟧ mark")
        self.assertEqual(word_chars("Hello, World 42"), "helloworld42")


class SearchSample(unittest.TestCase):
    def test_words_to_search_for(self):
        self.assertEqual(pdfverify.search_words("The lighthouse keeper, 1905"), ["lighthouse"])
        self.assertEqual(pdfverify.search_words("старый смотритель маяка"), ["смотритель"])
        self.assertEqual(pdfverify.search_words("老磨坊主沿着 河岸"), ["老磨坊主"])
        self.assertEqual(pdfverify.search_words("שומר המגדלור הזקן Lighthouse"), ["Lighthouse"])


class Scripts(unittest.TestCase):
    def test_scripts_vision_reads(self):
        with mock.patch.object(native, "vision_languages", return_value=["en-US", "ru-RU", "zh-Hans"]):
            self.assertEqual(ocr_mod.unsupported_languages("el-GR,en-US"), ["el-GR"])
            self.assertEqual(ocr_mod.unsupported_languages("zh-Hans,en-US"), [])
            self.assertEqual(ocr_mod.unreadable_script("ο γέρος μυλωνάς μετρούσε", "el-GR,en-US"), "Greek")
            self.assertEqual(ocr_mod.unreadable_script("老磨坊主沿着铜色的河岸", "en-US"), "Han")
            self.assertIsNone(ocr_mod.unreadable_script("老磨坊主沿着铜色的河岸", "zh-Hans"))
            self.assertIsNone(ocr_mod.unreadable_script("старый мельник считал", "en-US"))
            self.assertIsNone(ocr_mod.unreadable_script("The old miller, with one word: μῦθος", "en-US"))
        with mock.patch.object(native, "vision_languages", return_value=None):  # not macOS: nothing to warn
            self.assertEqual(ocr_mod.unsupported_languages("el-GR"), [])

    @unittest.skipUnless(MAC, "needs macOS Vision")
    def test_this_macs_vision_does_not_read_greek_or_hebrew(self):
        self.assertIn("en-US", native.vision_languages())
        self.assertEqual(ocr_mod.unsupported_languages("el-GR,he-IL,en-US"), ["el-GR", "he-IL"])


class CJKLines(unittest.TestCase):
    def test_chinese_lines_join_without_a_space(self):
        self.assertEqual(textexport._join_lines("老磨坊主沿着铜色的", "河岸数着苍鹭"), "老磨坊主沿着铜色的河岸数着苍鹭")
        self.assertEqual(textexport._join_lines("灯笼漂过旧粮仓，", "安静的钟声"), "灯笼漂过旧粮仓，安静的钟声")
        self.assertEqual(textexport._join_lines("the copper", "kettle"), "the copper kettle")
        self.assertEqual(textexport._join_lines("灯笼", "Lantern"), "灯笼 Lantern")


def _line(text: str) -> dict:
    return {"text": text, "confidence": 0.9, "box": [10, 10, 300, 20], "words": []}


class RightToLeftShare(unittest.TestCase):
    """One Hebrew line in an English book is named, not a stop; a book in Hebrew still stops."""

    ENGLISH = "The keeper of the lighthouse counted herons every morning by the ferry landing. " * 6
    HEBREW = "שומר המגדלור הזקן ספר אנפות בכל בוקר"

    def evaluate(self, pages: dict[int, list[dict]]) -> dict:
        pl = SimpleNamespace(ocr_for=lambda e: {"lines": pages[e["index"]]})
        return validate.rtl_census(pl, {"pages": [{"index": i} for i in pages]})

    def test_a_passage_is_a_small_share(self):
        census = self.evaluate(
            {i: [_line(self.ENGLISH)] for i in range(1, 8)} | {5: [_line(self.ENGLISH), _line(self.HEBREW)]}
        )
        self.assertEqual(census["pages"], [5])
        self.assertLess(census["rtl_letters"] / census["letters"], validate.RTL_BOOK_SHARE)

    def test_a_book_in_hebrew_is_most_of_its_letters(self):
        census = self.evaluate({i: [_line(self.HEBREW)] * 3 for i in range(1, 4)})
        self.assertEqual(census["pages"], [1, 2, 3])
        self.assertGreater(census["rtl_letters"] / census["letters"], 0.9)


@unittest.skipUnless(MAC, "needs macOS Vision and PDFKit")
class Books(TempWorkspace):
    def run_book(self, pdf: Path, title: str):
        from bookcap import library
        from bookcap.pipeline import Pipeline

        logs: list[str] = []
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": title, "author": "Tester"})
        Pipeline(self.cfg, b, log=logs.append).run()
        b.load()
        md = (
            Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()
            if "full_text_draft" in b.m["artifacts"]
            else ""
        )
        return b, md, logs

    def chapters(self, lang: str) -> tuple[str, list[str]]:
        self.cfg.ocr_languages = BOOKS[lang][4]
        b, md, _ = self.run_book(scanned_book(self.tmp, lang), f"Contents {lang}")
        self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))
        return re.search(r'^structure: "([^,]+)', md, re.M).group(1), re.findall(r"^## (.+)$", md, re.M)

    def test_russian_contents_give_the_chapter_titles(self):
        method, heads = self.chapters("ru")
        self.assertEqual(method, "contents_page")
        self.assertEqual(heads[1:4], ["Chapter 1: Мельница", "Chapter 2: Паром", "Chapter 3: Амбар"])

    def test_chinese_contents_give_every_chapter(self):
        method, heads = self.chapters("zh")
        self.assertEqual(method, "contents_page")
        self.assertEqual(heads[1:4], ["Chapter 1: 磨坊", "Chapter 2: 渡口", "Chapter 3: 粮仓"])

    def test_headings_with_footnote_marks_match_the_contents(self):
        """Each chapter heading's text layer ends in a footnote mark ("1. The Mill¹")."""
        self.cfg.ocr_languages = "en-US"

        def mark(n: int, lines: list[dict]) -> list[dict]:
            if n >= 3:
                lines[0] = {**lines[0], "text": lines[0]["text"] + "¹²³"[n - 3]}
            return lines

        b, md, _ = self.run_book(scanned_book(self.tmp, "en", layer_edit=mark), "Footnote Marks")
        self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))
        self.assertEqual(re.search(r'^structure: "([^,]+)', md, re.M).group(1), "contents_page")
        heads = re.findall(r"^## (.+)$", md, re.M)
        self.assertEqual(heads[1:4], ["Chapter 1: The Mill", "Chapter 2: The Ferry", "Chapter 3: The Granary"])

    def test_english_contents_as_before(self):
        method, heads = self.chapters("en")
        self.assertEqual(method, "contents_page")
        self.assertEqual(heads[1:4], ["Chapter 1: The Mill", "Chapter 2: The Ferry", "Chapter 3: The Granary"])

    def test_scans_in_russian_and_chinese(self):
        """Image-only scans, read by Vision: chapter titles from the contents page, and Chinese lines joined
        without a space at the line ends. Five chapters: a contents page needs three entries with a page number,
        and OCR can miss one of the numbers (Vision on macOS 27.3 misses the first one on the Russian page)."""
        more = {"ru": ["Берег", "Луга"], "zh": ["河岸", "草地"]}
        for lang, title in (("ru", "Мельница"), ("zh", "磨坊")):
            with self.subTest(lang=lang):
                self.cfg.ocr_languages = BOOKS[lang][4]
                pdf = scanned_book(self.tmp, lang, layer=False, more_titles=more[lang])
                b, md, _ = self.run_book(pdf, f"Scan {lang}")
                self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))
                self.assertEqual(b.stage("acquire")["mode"], "repair")
                self.assertIn(f"## Chapter 1: {title}", md)
                if lang == "zh":
                    body = md.split("## Chapter 1:", 1)[1].split("## Transcription notes")[0]
                    self.assertFalse(re.search(r"[\u4e00-\u9fff] [\u4e00-\u9fff]", body), body[:400])

    def test_epubs_in_russian_and_chinese(self):
        from tests.test_epub import make_epub

        for lang in ("ru", "zh"):
            with self.subTest(lang=lang):
                _, titles, bank, sep, _, _ = BOOKS[lang]
                text = sep.join(bank.split())
                html = (
                    '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
                    "<head><title>{t}</title></head><body><h1>{t}</h1>"
                    + "".join(f"<p>{text}</p>" for _ in range(4))
                    + "</body></html>"
                )
                src = self.tmp / f"{lang}.epub"
                make_epub(src, extra={f"OEBPS/ch{c + 1}.xhtml": html.format(t=t) for c, t in enumerate(titles)})
                from bookcap import library
                from bookcap.pipeline import Pipeline

                b, _ = library.register(
                    self.cfg, {"type": "epub", "path": str(src), "title": f"E {lang}", "author": "T"}
                )
                Pipeline(self.cfg, b, log=lambda s: None).run()
                b.load()
                self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))
                md = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()
                self.assertEqual(re.findall(r"^## (.+)$", md, re.M)[:3], titles)
                self.assertIn(text[:30], md)

    def test_a_two_column_text_layer_is_kept(self):
        """The layer reads across both columns, OCR down each: in order they disagree, line by line they
        don't. The layer is kept (preserve), and nothing says it was replaced."""
        b, md, logs = self.run_book(scanned_book(self.tmp, "en", two_columns=True), "Two Columns")
        acq = b.stage("acquire")
        self.assertLess(sorted(acq["text_layer_agreement"].values())[len(acq["text_layer_agreement"]) // 2], 0.85)
        self.assertEqual(acq["mode"], "preserve")
        self.assertGreater(min(c["placed"] for c in acq["text_layer_check"].values() if "placed" in c), 0.9)
        self.assertTrue(any(x.startswith("text layer kept: it reads in another order") for x in logs), logs)
        self.assertFalse([s for s in b.m["suspects"] if s["kind"] == "text_layer_replaced"])

    def test_a_lone_caption_a_blank_page_and_two_dense_columns(self):
        """An image-only scan: a short caption alone on its page is read, an empty page stays blank, and two
        columns with a narrow gutter are read one after the other."""
        from PIL import Image, ImageDraw, ImageFont

        rng = random.Random(5)
        bank = BOOKS["en"][2].lower().split()
        small = ImageFont.truetype(BOOKS["en"][5], 26)
        pages = [Image.new("L", (1240, 1754), 252) for _ in range(5)]
        ImageDraw.Draw(pages[0]).text((480, 1500), "The Old Granary", fill=15, font=small)
        for n, im in enumerate(pages[2:]):
            d = ImageDraw.Draw(im)
            for side, x in (("west", 90), ("east", 650)):
                for k in range(36):
                    t = f"{side} " if k in (0, 35) else ""
                    while d.textlength(t + "lanterns ", font=small) < 530:
                        t += rng.choice(bank) + " "
                    ws = t.split()
                    room = (530 - sum(d.textlength(w, font=small) for w in ws)) / (len(ws) - 1)
                    at = x
                    for w in ws:
                        d.text((at, 150 + 40 * k), w, fill=15, font=small)
                        at += d.textlength(w, font=small) + room
            d.text((600, 1660), str(n + 3), fill=15, font=small)
        pdf = self.tmp / "dense.pdf"
        pages[0].save(pdf, save_all=True, append_images=pages[1:], resolution=150)
        self.cfg.ocr_languages = "en-US"
        b, md, _ = self.run_book(pdf, "Dense Columns")
        acq = b.stage("acquire")
        self.assertEqual(acq["captions_on_empty_pages"], [1])
        self.assertIn("The Old Granary", md)
        self.assertEqual(md.count("{Blank page}"), 1)
        for n in (3, 4, 5):
            text = md.split(f"⟦PDF {n}", 1)[1].split(f"⟦PDF {n + 1}", 1)[0]
            marks = re.findall(r"\b(?:west|east)\b", text)
            self.assertEqual(marks, ["west", "west", "east", "east"], text[:600])

    def test_a_replaced_layer_is_reported(self):
        """The existing wrong-layer case, end to end, now also says why the layer was replaced."""
        from tests import test_scripts

        maker = test_scripts.ScannedPagesInOtherScripts("scanned_pdf")
        maker.tmp = self.tmp
        page = ["Старый смотритель маяка считал цапель каждое", "утро, и медный чайник пел у причала."] * 4
        wrong = ["Молодой рыбак продавал синие сети у моста", "вечером, когда река была совсем тихой."] * 4
        self.cfg.ocr_languages = "ru-RU,en-US"
        b, md, logs = self.run_book(maker.scanned_pdf([page] * 3, layers=[wrong] * 3), "Wrong Layer")
        self.assertEqual(b.stage("acquire")["mode"], "rebuild")
        self.assertTrue([s for s in b.m["suspects"] if s["kind"] == "text_layer_replaced"])
        self.assertTrue(any(x.startswith("text layer replaced: the text layer says something else") for x in logs))
        self.assertNotIn("Молодой", md)

    def test_a_greek_text_layer_is_kept(self):
        """Vision reads no Greek: its OCR of a Greek page is junk, no evidence against a correct layer."""
        self.cfg.ocr_languages = "el-GR,en-US"
        b, md, logs = self.run_book(scanned_book(self.tmp, "el"), "Greek")
        self.assertEqual(b.stage("acquire")["mode"], "preserve")
        self.assertEqual(b.stage("acquire")["text_layer_unchecked"], "Greek")
        self.assertTrue(any("doesn't read: scanned pages" in x and "el-GR" in x for x in logs), logs)
        self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))
        self.assertIn("μυλωνάς", md)


class CheckQuotes(unittest.TestCase):
    """contrib/library/check.py: a non-Latin quote normalized to nothing, and nothing is in every page."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bookcap-check-"))
        lib = self.tmp / "lib"
        lib.mkdir()
        pages = {
            1: "Старый мельник считал цапель вдоль медного берега.",
            2: "Тихие колокола звенели над лугами.",
            3: "Фонари медного колокола горели всю ночь у амбара.",
            4: "老磨坊主沿着铜色的河岸数着苍鹭。",
            5: "The keeper counted herons by the ferry landing.",
        }
        body = "".join(f"[p. {n}]\n{t}\n\n" for n, t in pages.items())
        (lib / "Markdown: Epsilon Book").write_text(
            f"# Epsilon Book\n\n**Book id:** `epsilon-book`\n\n---\n{body}", encoding="utf-8"
        )
        (self.tmp / "library.toml").write_text(f'cache = "{self.tmp}/cache"\n', encoding="utf-8")
        self.env = {**os.environ, "BOOKCAP_HOME": str(self.tmp), "BOOK_LIBRARY_DIR": str(lib)}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check(self, page: int, quote: str) -> tuple[int, str]:
        r = subprocess.run(
            [sys.executable, str(ROOT / "contrib" / "library" / "check.py"), "epsilon-book", str(page), quote],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
        )
        self.assertNotIn("Traceback", r.stderr)
        return r.returncode, r.stdout

    def test_a_russian_quote_on_its_page(self):
        self.assertEqual(self.check(3, "Фонари медного колокола"), (0, "OK         epsilon-book p. 3\n"))

    def test_a_quote_on_another_page(self):
        code, out = self.check(5, "Старый мельник считал")
        self.assertEqual((code, out.split("→")[-1].strip()), (1, "p. 1"))
        code, out = self.check(1, "数着苍鹭")
        self.assertEqual((code, out.split("→")[-1].strip()), (1, "p. 4"))

    def test_an_absent_quote_is_not_found(self):
        code, out = self.check(5, "Этой фразы нет в книге")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("NOT FOUND"), out)
        code, out = self.check(5, "— … —")
        self.assertTrue(out.startswith("NOT FOUND"), out)


if __name__ == "__main__":
    unittest.main()
