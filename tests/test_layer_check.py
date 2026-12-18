"""A PDF's own text layer is kept only when it says what the page prints. Each compared page must hold the
page's words both ways (what the layer says is printed, and what is printed is in the layer), and in OCR's
order or in OCR's places. A layer with lines in the wrong places, a third of its lines missing, a third from
another text, or many lines doubled used to be kept because its lines were compared as an unordered bag with a
low bar, and a decision on the median page let a minority of wrong pages through; short pages were never
compared; a layer in Greek or Chinese letters over an English page was kept unchecked because Vision can't
read those scripts, although it read the page confidently; the spacing of the sampled pages was rounded down,
so the last pages of a book were never compared. Every text here is invented, and every PDF is generated
here."""

from __future__ import annotations

import random
import unittest
from pathlib import Path
from unittest import mock

from bookcap import native, pdfverify
from bookcap.routes import pdf_source
from tests.helpers import TempWorkspace
from tests.test_other_scripts import scanned_book

MAC = native.is_macos()

BANK_TEXT = (
    "the old miller counted herons along the copper shore while lanterns drifted past the granary and quiet bells "
    "rang over meadows where farmers mended fences before the ferry crossed at dawn"
)
OTHER_TEXT = "quartz violet ember saddle harbor lantern pebble marble thistle canyon orchard falcon basket"
BANK, OTHER = BANK_TEXT.split(), OTHER_TEXT.split()
PX = 1240 / 420  # OCR reads a 150 dpi render; the layer is in points


def body(n: int = 30, seed: int = 1, bank: list[str] = BANK) -> list[str]:
    rng = random.Random(seed)
    return [" ".join(rng.choice(bank) for _ in range(9)) for _ in range(n)]


def reading(lines: list[tuple[str, float, float]], scale: float = 1.0, confidence: float = 1.0) -> dict:
    """A page reading in the shape both OCR and the text layer have: lines of words with boxes, from (text,
    x, y) in points on a 420 x 595 page, scaled (OCR's pixels)."""
    out = []
    for text, x, y in lines:
        ws, cx = [], x
        for w in text.split():
            ws.append({"text": w, "box": [cx * scale, (y - 9) * scale, 5 * len(w) * scale, 11 * scale]})
            cx += 5 * len(w) + 4
        out.append({"text": text, "confidence": confidence, "box": [x * scale, (y - 9) * scale, (cx - x) * scale, 11 * scale], "words": ws})  # fmt: skip
    return {"width": 420 * scale, "height": 595 * scale, "lines": out}


def column(texts: list[str], x: float = 40) -> list[tuple[str, float, float]]:
    return [(t, x, 60 + 16 * k) for k, t in enumerate(texts)]


def check(layer_lines, ocr_lines, **kw) -> dict:
    return pdfverify.layer_check(reading(layer_lines), reading(ocr_lines, PX, **kw))


class LayerCheck(unittest.TestCase):
    PAGE = column(body())

    def test_a_correct_layer_agrees(self):
        c = check(self.PAGE, self.PAGE)
        self.assertTrue(c["agrees"], c)
        self.assertEqual((c["precision"], c["recall"]), (1.0, 1.0))

    def test_two_columns_read_across_agree(self):
        """The layer reads across both columns, OCR down each: another order, the same words in the same places."""
        left, right = body(26, 2), body(26, 3)
        ocr = column(left, 30) + column(right, 225)
        layer = [(a + "   " + b, 30, 60 + 16 * k) for k, (a, b) in enumerate(zip(left, right, strict=True))]
        # the layer's line spans both columns: place the right half's words where they are printed
        lay = reading(layer)
        for ln, b in zip(lay["lines"], right, strict=True):
            n = len(b.split())
            cx = 225.0
            for w in ln["words"][-n:]:
                w["box"][0] = cx
                cx += w["box"][2] + 4
        c = pdfverify.layer_check(lay, reading(ocr, PX))
        self.assertLess(c["in_order"], pdfverify.LAYER_ORDER_MIN)
        self.assertGreaterEqual(c["placed"], 0.99)
        self.assertTrue(c["agrees"], c)

    def test_lines_in_the_wrong_places_disagree(self):
        texts = [t for t, _, _ in self.PAGE]
        random.Random(4).shuffle(texts)
        c = check(column(texts), self.PAGE)
        self.assertEqual((c["precision"], c["recall"]), (1.0, 1.0))  # the same words, as a bag
        self.assertLess(c["placed"], 0.3)
        self.assertFalse(c["agrees"])
        self.assertIn("not where the page prints them", pdfverify.layer_fault(c))

    def test_two_lines_swapped_in_order_still_agree(self):
        """In-order reading forgives a little: two neighbouring lines swapped (a caption, a heading)."""
        texts = [t for t, _, _ in self.PAGE]
        texts[10], texts[11] = texts[11], texts[10]
        self.assertTrue(check(column(texts), self.PAGE)["agrees"])

    def test_missing_lines_disagree(self):
        for share in (0.35, 0.15):
            with self.subTest(missing=share):
                kept = self.PAGE[: round(len(self.PAGE) * (1 - share))]
                c = check(kept, self.PAGE)
                self.assertEqual(c["precision"], 1.0)
                self.assertLess(c["recall"], pdfverify.LAYER_MATCH_MIN)
                self.assertFalse(c["agrees"])
                self.assertIn("printed words are in it", pdfverify.layer_fault(c))

    def test_lines_from_another_text_disagree(self):
        for share in (0.3, 0.4, 0.15):
            with self.subTest(other=share):
                rng = random.Random(6)
                swap = set(rng.sample(range(len(self.PAGE)), round(len(self.PAGE) * share)))
                layer = [
                    (" ".join(rng.choice(OTHER) for _ in t.split()) if k in swap else t, x, y)
                    for k, (t, x, y) in enumerate(self.PAGE)
                ]
                c = check(layer, self.PAGE)
                self.assertLess(c["precision"], pdfverify.LAYER_MATCH_MIN)
                self.assertLess(c["recall"], pdfverify.LAYER_MATCH_MIN)
                self.assertFalse(c["agrees"])

    def test_doubled_lines_disagree(self):
        """Each of 40% of the lines twice, 3 points apart: in the same place, but one copy is extra."""
        layer = self.PAGE + [(t, x, y + 3) for t, x, y in self.PAGE[:12]]
        c = check(layer, self.PAGE)
        self.assertEqual(c["recall"], 1.0)
        self.assertLess(c["precision"], pdfverify.LAYER_MATCH_MIN)
        self.assertFalse(c["agrees"])
        self.assertIn("extra or doubled", pdfverify.layer_fault(c))

    def test_a_short_layer_on_a_full_page_disagrees(self):
        c = check(self.PAGE[:1], self.PAGE)
        self.assertFalse(c["agrees"])

    def test_a_page_turned_a_quarter_agrees(self):
        """A page with /Rotate: OCR may read it in another frame than the layer's. Placed in any of the turns."""
        texts = [t for t, _, _ in self.PAGE]
        texts[0], texts[20] = texts[20], texts[0]  # in another order, so the places decide
        turned = [{**ln} for ln in reading(column(texts))["lines"]]
        layer = {"width": 420, "height": 595, "lines": []}
        for ln in turned:  # (x, y) to (1 - y, x): the layer's frame turned a quarter
            words = []
            for w in ln["words"]:
                x0, y0, bw, bh = w["box"]
                cx, cy = (x0 + bw / 2) / 420, (y0 + bh / 2) / 595
                nx, ny = cy, 1 - cx
                words.append({"text": w["text"], "box": [nx * 420 - 1, ny * 595 - 1, 2, 2]})
            layer["lines"].append({**ln, "words": words})
        c = pdfverify.layer_check(layer, reading(self.PAGE, PX))
        self.assertTrue(c["agrees"], c)

    def test_one_misread_word_on_a_short_page_is_forgiven(self):
        page = column(["The Ferry Landing at Dawn", "a story of herons and lanterns"])
        layer = column(["The Ferry Landing at Dawn", "a story of herons and lantern5"])
        self.assertTrue(check(layer, page)["agrees"])

    def test_too_little_ocr_is_not_compared(self):
        self.assertIsNone(check(self.PAGE, column(["Chapter 1"])))

    def test_chinese_pairs(self):
        line = "老磨坊主沿着铜色的河岸数着苍鹭灯笼漂过旧粮仓安静的钟声在草地上回响"
        page = column([line] * 10)
        self.assertTrue(check(page, page)["agrees"])
        self.assertFalse(check(column([line[::-1]] * 10), page)["agrees"])


GREEK = "αβγδεζηθικλμνξοπρστυφχψω"


class Verdict(unittest.TestCase):
    PAGE = column(body())

    def verdict(self, layers: dict[int, list], ocrs: dict[int, dict], languages: str = "en-US") -> dict:
        checks = {p: pdfverify.layer_check(reading(layers[p]), ocrs[p]) for p in layers}
        texts = {p: "\n".join(t for t, _, _ in layers[p]) for p in layers}
        with mock.patch("bookcap.native.vision_languages", return_value=["en-US", "ru-RU", "zh-Hans"]):
            return pdf_source.layer_verdict(checks, texts, languages)

    def test_one_wrong_page_in_seven_is_enough(self):
        """The median of seven agreeing pages hid two or three wrong ones."""
        layers = {p: self.PAGE for p in range(1, 8)}
        layers[5] = column(body(seed=9, bank=OTHER))
        v = self.verdict(layers, {p: reading(self.PAGE, PX) for p in layers})
        self.assertEqual(v, {"bad": [5], "unchecked": {}, "figures": []})

    def test_a_greek_layer_over_a_page_ocr_reads_confidently_is_wrong(self):
        rng = random.Random(2)
        greek = [("".join(rng.choice(GREEK) if ch.isalpha() else ch for ch in t), x, y) for t, x, y in self.PAGE]
        v = self.verdict({1: greek}, {1: reading(self.PAGE, PX, confidence=1.0)})
        self.assertEqual(v["bad"], [1])

    def test_a_chinese_letter_layer_over_an_english_page_is_wrong(self):
        rng = random.Random(3)
        han = [("".join(chr(0x4E00 + rng.randrange(3000)) if ch.isalpha() else ch for ch in t), x, y) for t, x, y in self.PAGE]  # fmt: skip
        self.assertEqual(self.verdict({1: han}, {1: reading(self.PAGE, PX)})["bad"], [1])

    def test_a_greek_layer_over_a_page_ocr_reads_as_junk_is_unchecked(self):
        """Vision reading Greek with en-US: Latin letters at confidence 0.3-0.5. No evidence against the layer."""
        greek = column(["ο γέρος μυλωνάς μετρούσε ερωδιούς στην χάλκινη ακτή ενώ τα φανάρια"] * 20)
        junk = reading(column(["o yepoc puAwvac pctpouoe epwSIouc otnv xaAkivn akti"] * 20), PX, confidence=0.4)
        self.assertEqual(self.verdict({1: greek}, {1: junk}), {"bad": [], "unchecked": {1: "Greek"}, "figures": []})

    def test_a_latin_layer_is_never_unchecked(self):
        layer = column(body(seed=9, bank=OTHER))
        self.assertEqual(self.verdict({1: layer}, {1: reading(self.PAGE, PX, confidence=0.4)})["bad"], [1])


class Sample(unittest.TestCase):
    @staticmethod
    def rows(chars: list[int], ink: float = 0.1) -> list[dict]:
        return [{"page": i + 1, "chars": c, "ink": ink, "layer": {}} for i, c in enumerate(chars)]

    def test_short_pages_are_candidates(self):
        """Pages with 20-199 characters of layer were never compared."""
        self.assertEqual(pdf_source.layer_sample(self.rows([60, 150, 120])), [1, 2, 3])
        self.assertEqual(pdf_source.layer_sample(self.rows([5, 19])), [])

    def test_a_page_short_for_its_ink_is_compared(self):
        chars = [1600] * 200
        chars[37] = 70  # its first line only
        sample = pdf_source.layer_sample(self.rows(chars))
        self.assertIn(38, sample)
        self.assertEqual(len(sample), 9)  # 200 // 25 = 8 spread from the first page to the last, and that one

    def test_a_long_book_is_sampled_more(self):
        self.assertEqual(len(pdf_source.layer_sample(self.rows([1600] * 1000))), pdf_source.LAYER_SAMPLE_MAX)

    def test_the_sample_reaches_the_last_page(self):
        """The stride was rounded down: a 12-page book was compared on pages 1-8 only."""
        for n in (9, 12, 15, 30, 100, 200, 401, 600, 1000):
            with self.subTest(pages=n):
                s = pdf_source.layer_sample(self.rows([1600] * n))
                self.assertEqual((s[0], s[-1]), (1, n))
                self.assertEqual(len(s), min(pdf_source.LAYER_SAMPLE_MAX, max(pdf_source.LAYER_SAMPLE_MIN, n // 25)))
                gaps = [b - a for a, b in zip(s, s[1:], strict=False)]
                self.assertLessEqual(max(gaps) - min(gaps), 1)  # evenly spread

    def test_a_twelve_page_book(self):
        self.assertEqual(pdf_source.layer_sample(self.rows([1600] * 12)), [1, 3, 4, 6, 7, 9, 10, 12])

    def test_the_last_page_with_a_layer_ends_the_spread(self):
        rows = self.rows([1600] * 40)
        for r in rows[35:]:
            r["chars"] = 0  # blank pages at the end
        self.assertEqual(pdf_source.layer_sample(rows)[-1], 35)


def wrong_tail_scan(tmp: Path, pages: int = 12, wrong: tuple[int, ...] = (10, 11, 12)) -> Path:
    """A scan of `pages` pages with an invisible text layer; the layer of the `wrong` pages has another text."""
    from PIL import Image, ImageDraw

    from bookcap import pdfbuild
    from tests.helpers import _font

    rng = random.Random(9)
    f = _font(33)
    out = []
    for n in range(1, pages + 1):
        im = Image.new("L", (1240, 1754), 252)
        d = ImageDraw.Draw(im)
        lines = []
        for k in range(24):
            t = " ".join(rng.choice(BANK) for _ in range(7))
            y = 150 + 60 * k
            d.text((120, y), t, fill=15, font=f)
            shown = " ".join(rng.choice(OTHER) for _ in t.split()) if n in wrong else t
            lines.append({"text": shown, "confidence": 1.0, "box": [120, y, d.textlength(t, font=f), 40], "words": []})
        p = tmp / f"tail-{n}.png"
        im.save(p)
        out.append({"image": str(p), "ocr": {"width": 1240, "height": 1754, "lines": lines}, "dpi": 150})
    pdf = tmp / "wrong-tail.pdf"
    pdfbuild.build_searchable_pdf(pdf, out, "", "")
    return pdf


def body_lines(lines: list[dict]) -> list[dict]:
    """The chapter page's text lines (not its heading or folio)."""
    return lines[1:-1]


@unittest.skipUnless(MAC, "needs macOS Vision")
class WrongLayers(TempWorkspace):
    """End to end: the scanned book's chapter pages (3-5) get a layer that is wrong in one way. Each is rebuilt
    from OCR, says why, and its Markdown has the printed words, not the layer's."""

    def run_book(self, pdf: Path, title: str) -> tuple:
        from bookcap import library
        from bookcap.pipeline import Pipeline

        logs: list[str] = []
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": title, "author": "Tester"})
        Pipeline(self.cfg, b, log=logs.append).run()
        b.load()
        art = b.m["artifacts"].get("full_text_draft")
        return b, Path(art["path"]).read_text() if art else "", logs

    def run_wrong(self, edit, pages=(3, 4, 5)) -> tuple:
        def layer_edit(n: int, lines: list[dict]) -> list[dict]:
            if n not in pages:
                return lines
            b = body_lines(lines)
            return [lines[0], *edit(b), lines[-1]]

        self.cfg.ocr_languages = "en-US"
        return self.run_book(scanned_book(self.tmp, "en", layer_edit=layer_edit), "Wrong Layer")

    def assert_rebuilt(self, b, md: str, logs: list[str], pages=(3, 4, 5)) -> None:
        acq = b.stage("acquire")
        self.assertEqual(acq["mode"], "rebuild")
        self.assertEqual(acq["text_layer_bad_pages"], list(pages))
        self.assertTrue([s for s in b.m["suspects"] if s["kind"] == "text_layer_replaced"])
        self.assertTrue(any(x.startswith("text layer replaced: the text layer says something else") for x in logs))
        self.assertNotIn("quartz", md)

    def test_lines_in_the_wrong_places(self):
        def shuffle(b):
            texts = [ln["text"] for ln in b]
            random.Random(1).shuffle(texts)
            return [{**ln, "text": t} for ln, t in zip(b, texts, strict=True)]

        self.assert_rebuilt(*self.run_wrong(shuffle))

    def test_a_third_of_the_lines_missing(self):
        self.assert_rebuilt(*self.run_wrong(lambda b: b[: round(len(b) * 0.65)]))

    def test_a_third_of_the_lines_from_another_text(self):
        def other(b):
            rng = random.Random(2)
            swap = set(rng.sample(range(len(b)), round(len(b) * 0.3)))
            return [{**ln, "text": " ".join(rng.choice(OTHER) for _ in ln["text"].split())} if k in swap else ln for k, ln in enumerate(b)]  # fmt: skip

        self.assert_rebuilt(*self.run_wrong(other))

    def test_lines_doubled(self):
        def dup(b):
            return b + [{**ln, "box": [ln["box"][0], ln["box"][1] + 9, *ln["box"][2:]]} for ln in b[: round(len(b) * 0.4)]]  # fmt: skip

        b, md, logs = self.run_wrong(dup)
        self.assert_rebuilt(b, md, logs)

    def test_one_wrong_page(self):
        b, md, logs = self.run_wrong(lambda b: [{**ln, "text": " ".join(OTHER[: len(ln["text"].split())])} for ln in b], pages=(4,))  # fmt: skip
        self.assert_rebuilt(b, md, logs, pages=(4,))

    def test_a_page_with_only_its_first_line(self):
        """Under 200 characters of layer: never compared before."""
        b, md, logs = self.run_wrong(lambda b: b[:1], pages=(4,))
        self.assert_rebuilt(b, md, logs, pages=(4,))

    def test_greek_letters_over_an_english_page(self):
        def greek(b):
            rng = random.Random(4)
            return [{**ln, "text": "".join(rng.choice(GREEK) if ch.isalpha() else ch for ch in ln["text"])} for ln in b]  # fmt: skip

        b, md, logs = self.run_wrong(greek)
        self.assert_rebuilt(b, md, logs)
        self.assertNotIn("text_layer_unchecked", b.stage("acquire"))
        self.assertIn("miller", md)

    def test_wrong_pages_at_the_end_are_compared(self):
        """A 12-page book whose last 3 pages have another text in their layer was compared on pages 1-8 only, and
        reached PDF_READY with a fifth of its text wrong."""
        self.cfg.ocr_languages = "en-US"
        b, md, logs = self.run_book(wrong_tail_scan(self.tmp), "Wrong Tail")
        acq = b.stage("acquire")
        self.assertEqual(acq["mode"], "rebuild", logs)
        self.assertEqual(acq["text_layer_bad_pages"], [10, 12])
        self.assertNotIn("quartz", md)

    def test_the_correct_layer_is_kept(self):
        b, md, logs = self.run_wrong(lambda b: b)
        acq = b.stage("acquire")
        self.assertEqual(acq["mode"], "preserve")
        self.assertTrue(all(c["agrees"] for c in acq["text_layer_check"].values()))
        self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))


if __name__ == "__main__":
    unittest.main()
