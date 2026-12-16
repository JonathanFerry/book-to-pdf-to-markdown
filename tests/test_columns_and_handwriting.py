"""Column-aware reading order, clipped line starts read again, and handwriting kept out of the text
(2026-12-05). Fixtures are drawn at run time with invented words."""

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

from bookcap import analysis, handwriting, ocrfix, pdfbuild
from bookcap.cli import parse_pages, valid_corrections
from bookcap.util import BookcapError

LH = 50


def line(text, x, y, w, h=LH):
    ws = text.split()
    step = w / max(1, len(ws))
    return {
        "text": text,
        "box": [x, y, w, h],
        "words": [{"text": t, "box": [x + k * step, y, step * 0.8, h]} for k, t in enumerate(ws)],
    }


def two_columns(n=10, head=True):
    lines = [line("Running head words", 2400, 60, 700)] if head else []
    for k in range(n):
        lines.append(line(f"left zorbel {k} quindle fasp morrow", 100, 300 + k * 60, 1400))
        lines.append(line(f"right yavel {k} plim tarrock wem", 1800, 300 + k * 60, 1400))
    lines.append(line("21", 3200, 2100, 40))
    return {"width": 3400, "height": 2200, "lines": lines}


def drawn_order(ocr):
    ops, _ = pdfbuild.text_layer_ops(ocr, 600, 400, level=True)
    out = []
    for row in ops.split("\n"):
        hexes = re.findall(r"<([0-9A-F]+)>", row)
        t = "".join(chr(int(h[i : i + 4], 16)) for h in hexes for i in range(0, len(h), 4)).strip()
        if t:
            out.append(t)
    return out


class ColumnBlocks(unittest.TestCase):
    def test_two_columns_read_column_by_column(self):
        ocr = two_columns()
        got = drawn_order(ocr)
        self.assertEqual(got[0], "Running head words")
        lefts = [i for i, t in enumerate(got) if t.startswith("left")]
        rights = [i for i, t in enumerate(got) if t.startswith("right")]
        self.assertEqual(len(lefts), 10)
        self.assertLess(max(lefts), min(rights))  # the whole left column first
        self.assertEqual(got[-1], "21")

    def test_single_column_page_is_unchanged(self):
        lines = [line(f"one wide line {k} of plain text here", 100, 300 + k * 60, 3000) for k in range(12)]
        ocr = {"width": 3400, "height": 2200, "lines": lines}
        boxes = [lin["box"] for lin in lines]
        self.assertIsNone(analysis.column_blocks(boxes, LH, 2200, [lin["text"] for lin in lines]))
        with mock.patch.object(analysis, "column_blocks", lambda *a, **k: None):
            before = drawn_order(ocr)
        self.assertEqual(drawn_order(ocr), before)

    def test_contents_labels_beside_titles_stay_in_rows(self):
        # "CHAPTER 1" labels beside their titles: a table read across, not two columns
        lines = []
        for k in range(8):
            lines.append(line(f"CHAPTER {k + 1}", 200, 300 + k * 120, 400))
            lines.append(line(f"THE ZORBEL PROBLEM {k}", 1000, 300 + k * 120, 900))
        texts = [lin["text"] for lin in lines]
        self.assertIsNone(analysis.column_blocks([lin["box"] for lin in lines], LH, 2200, texts))

    def test_narrow_numbers_are_not_a_column(self):
        lines = []
        for k in range(8):
            lines.append(line(f"a long contents entry about zorbels {k}", 200, 300 + k * 60, 1600))
            lines.append(line(f"{k + 10}", 3000, 300 + k * 60, 60))
        self.assertIsNone(
            analysis.column_blocks([lin["box"] for lin in lines], LH, 2200, [lin["text"] for lin in lines])
        )

    def test_three_caption_columns(self):
        lines = []
        for c in range(3):
            for k in range(6):
                lines.append(line(f"cap{c} line {k} with some words", 100 + c * 1100, 1200 + k * 60, 950))
        got = analysis.column_blocks([lin["box"] for lin in lines], LH, 2200, [lin["text"] for lin in lines])
        self.assertIsNotNone(got)
        order = [lines[i]["text"][:4] for blk in got for i in blk]
        self.assertEqual(order, ["cap0"] * 6 + ["cap1"] * 6 + ["cap2"] * 6)

    def test_table_rows_read_row_by_row(self):
        lines = []
        y = 300
        for r in range(4):
            for k in range(3):
                lines.append(line(f"cell{r} left {k} words here", 100, y + k * 60, 1300))
            for k in range(2):
                lines.append(line(f"cell{r} right {k} more words", 1800, y + k * 60, 1300))
            y += 3 * 60 + 80
        got = analysis.column_blocks([lin["box"] for lin in lines], LH, 2200, [lin["text"] for lin in lines])
        order = [lines[i]["text"].split()[0:2] for blk in got for i in blk]
        self.assertEqual([o[0] for o in order], [f"cell{r}" for r in range(4) for _ in range(5)])
        self.assertEqual(order[:5], [["cell0", "left"]] * 3 + [["cell0", "right"]] * 2)

    def test_analysis_order_uses_columns(self):
        ocr = two_columns(head=False)
        lines = ocr["lines"]
        roles, _, _ = analysis.classify_roles(lines, 3400, 2200)
        order, cols = analysis.reading_order(lines, 3400, 2200, roles)
        texts = [lines[i]["text"] for i in order if lines[i]["text"] != "21"]
        self.assertTrue(all(t.startswith("left") for t in texts[:10]))
        self.assertEqual(cols, 2)

    def test_numbered_items_in_two_columns_read_column_by_column(self):
        # items "1." .. beside their statements, two columns of them, breaks not shared: not a table
        lines = []
        y = 300
        for k in range(6):
            lines.append(line(f"{k + 1}.", 50, y, 60))
            n = 2 + k % 2
            for j in range(n):
                lines.append(line(f"left statement {k} goes on here", 300, y + j * 60, 1250))
            y += n * 60 + 70
        y = 300
        for k in range(8):
            lines.append(line(f"{k + 7}.", 1700, y, 60))
            lines.append(line(f"right statement {k} words go on", 1950, y, 1250))
            y += 60 + 100
        got = analysis.column_blocks([lin["box"] for lin in lines], LH, 2200, [lin["text"] for lin in lines])
        order = [lines[i]["text"] for blk in got for i in blk]
        firsts = [order.index(f"{k}.") for k in range(1, 15)]
        self.assertEqual(firsts, sorted(firsts))  # 1 .. 6 then 7 .. 14

    def test_a_line_reaching_into_the_gutter_stays_in_its_column(self):
        ocr = two_columns(head=False)
        # a stray blank read before a right-hand line, reaching well into the gutter
        r = ocr["lines"][3]
        r["words"].insert(0, {"text": "__", "box": [1450, r["box"][1], 60, LH]})
        r["text"] = "__ " + r["text"]
        r["box"] = [1450, r["box"][1], r["box"][0] + r["box"][2] - 1450, LH]
        got = drawn_order(ocr)
        lefts = [i for i, t in enumerate(got) if t.startswith("left")]
        rights = [i for i, t in enumerate(got) if "right" in t]
        self.assertLess(max(lefts), min(rights))

    def test_a_printed_rule_makes_capitalised_lists_columns(self):
        lines = []
        for k in range(8):
            lines.append(line(f"Zorbel entry {k} 12", 100, 300 + k * 60, 600))
        for k in range(8):
            ln = line(f"Credit Name {k} Here", 1300, 290 + k * 75, 700)
            if k % 2:
                ln["words"].insert(0, {"text": "\u2022", "box": [1230, ln["box"][1], 20, LH]})
            lines.append(ln)
        boxes = [analysis.text_box(lin) for lin in lines]
        texts = [lin["text"] for lin in lines]
        self.assertIsNone(analysis.column_blocks(boxes, LH, 2200, texts))  # capitals both sides
        rules = analysis.rule_marks(lines, LH)
        self.assertEqual(len(rules), 1)
        got = analysis.column_blocks(boxes, LH, 2200, texts, rules=rules)
        order = [lines[i]["text"].split()[0] for blk in got for i in blk]
        self.assertEqual(order, ["Zorbel"] * 8 + ["Credit"] * 8)

    def test_a_portrait_caption_comes_after_the_text_beside_it(self):
        lines = [line(f"left full width line {k} of the story", 100, 300 + k * 60, 1400) for k in range(4)]
        for k in range(10):
            lines.append(line(f"wrapped text {k} goes", 700, 560 + k * 60, 800))
        for k, t in enumerate(("Colonel", "Harlan", "Whitby")):
            lines.append(line(t, 120, 700 + k * 60, 160))
        for k in range(16):
            lines.append(line(f"right column {k} words here", 1800, 300 + k * 60, 1400))
        got = analysis.column_blocks([lin["box"] for lin in lines], LH, 2200, [lin["text"] for lin in lines])
        order = [lines[i]["text"] for blk in got for i in blk]
        self.assertLess(order.index("wrapped text 9 goes"), order.index("Colonel"))
        # at the end of the page: anywhere inside the text it would break a sentence
        self.assertGreater(order.index("Colonel"), order.index("right column 15 words here"))


class ClippedStarts(unittest.TestCase):
    def page(self, d):
        im = Image.new("L", (1200, 400), 255)
        dr = ImageDraw.Draw(im)
        for y in (100, 170, 240):
            dr.rectangle([150, y, 900, y + 30], fill=0)  # three lines of "letters"
        f = Path(d) / "p.png"
        im.save(f)
        return f

    def ocr(self):
        def mk(t, x, y):
            return {
                "text": t,
                "box": [x, y - 10, 900 - x, 50],
                "words": [{"text": w, "box": [x + 120 * k, y - 10, 100, 50]} for k, w in enumerate(t.split())],
            }

        return {
            "width": 1200,
            "height": 400,
            "lines": [
                mk("inted so that", 190, 170),
                mk("a full line here", 150, 100),
                mk("another line here", 150, 240),
            ],
        }

    def test_lost_letters_are_read_again(self):
        def fake(band, td, tag):
            return [("pointed so that", [0, 10, band.shape[1], 30], [])]

        ocr = self.ocr()
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", fake),
            mock.patch.object(ocrfix.wordlist, "known_word", lambda w, v=None: w.lower() in {"pointed"}),
        ):
            n = ocrfix.reread_clipped_starts(ocr, self.page(d))
        self.assertEqual(n, 1)
        ln = ocr["lines"][0]
        self.assertEqual(ln["text"], "pointed so that")
        self.assertEqual(ln["words"][0]["text"], "pointed")
        self.assertLess(ln["box"][0], 190)

    def test_a_different_reading_is_not_glued_on(self):
        def fake(band, td, tag):
            return [("zap inted so", [0, 10, band.shape[1], 30], [])]

        ocr = self.ocr()
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", fake),
            mock.patch.object(ocrfix.wordlist, "known_word", lambda w, v=None: False),
        ):
            self.assertEqual(ocrfix.reread_clipped_starts(ocr, self.page(d)), 0)
        self.assertEqual(ocr["lines"][0]["text"], "inted so that")

    def test_no_ink_before_the_word_no_reread(self):
        calls = []
        ocr = self.ocr()
        ocr["lines"][0]["box"][0] = ocr["lines"][0]["words"][0]["box"][0] = 150
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", lambda *a: calls.append(1) or []),
        ):
            self.assertEqual(ocrfix.reread_clipped_starts(ocr, self.page(d)), 0)
        self.assertEqual(calls, [])

    def test_a_first_letter_half_outside_is_read_again(self):
        def fake(band, td, tag):
            return [("Youth so that", [0, 10, band.shape[1], 30], [])]

        ocr = self.ocr()
        ocr["lines"][0]["text"] = "louth so that"
        ocr["lines"][0]["words"][0]["text"] = "louth"
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", fake),
            mock.patch.object(ocrfix.wordlist, "known_word", lambda w, v=None: w.lower() in {"youth"}),
        ):
            n = ocrfix.reread_clipped_starts(ocr, self.page(d))
        self.assertEqual(n, 1)
        self.assertEqual(ocr["lines"][0]["text"], "Youth so that")

    def test_an_acronym_is_not_changed_by_a_first_letter_reading(self):
        def fake(band, td, tag):
            return [("IRA so that", [0, 10, band.shape[1], 30], [])]

        ocr = self.ocr()
        ocr["lines"][0]["text"] = "Book 09 so that"
        ocr["lines"][0]["words"][0]["text"] = "Book 09"
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", fake),
            mock.patch.object(ocrfix.wordlist, "known_word", lambda w, v=None: w.lower() in {"ira"}),
        ):
            self.assertEqual(ocrfix.reread_clipped_starts(ocr, self.page(d)), 0)
        self.assertEqual(ocr["lines"][0]["text"], "Book 09 so that")


class Handwriting(unittest.TestCase):
    def page(self):
        im = Image.new("L", (1600, 600), 255)
        dr = ImageDraw.Draw(im)
        for row in range(3):  # printed "letters": 30 px blobs in rows
            for k in range(25):
                x = 100 + k * 32
                dr.rectangle([x, 100 + row * 80, x + 20, 130 + row * 80], fill=0)
        for k in range(8):  # a title: 8 tall blobs in a row
            dr.rectangle([100 + k * 70, 20, 150 + k * 70, 85], fill=0)
        dr.ellipse([1000, 90, 1060, 200], outline=0, width=5)  # a pen bracket, tall
        dr.rectangle([1070, 140, 1090, 165], fill=0)  # a small pen digit inside the mark
        dr.ellipse([1100, 90, 1160, 200], outline=0, width=5)
        return np.asarray(im)

    def test_pen_strokes_masked_print_and_titles_kept(self):
        g = self.page()
        mask, st = handwriting.pen_mask(g)
        self.assertTrue(mask[145, 1003])  # the bracket
        self.assertTrue(mask[150, 1080])  # what it encloses
        self.assertFalse(mask[110:130, 100:900].any())  # printed letters untouched
        self.assertFalse(mask[20:85, 100:700].any())  # the title untouched
        self.assertGreaterEqual(st["pen_marks"], 1)

    def test_erase_writes_a_copy_and_keeps_the_original(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "p.png", Path(d) / "out" / "p.png"
            Image.fromarray(self.page()).save(src)
            st = handwriting.erase_pen(src, dst)
            a = np.asarray(Image.open(dst).convert("L"))
            self.assertEqual(a[145, 1003], 255)
            self.assertEqual(np.asarray(Image.open(src))[145, 1003], 0)
            self.assertGreater(st["pixels_erased"], 0)

    def test_words_left_of_a_mark_drop_but_words_stay(self):
        ocr = {
            "width": 1600,
            "lines": [
                {
                    "text": "Plain zorbel 2/10 2022",
                    "box": [100, 100, 900, 40],
                    "words": [
                        {"text": "Plain", "box": [100, 100, 100, 40]},
                        {"text": "zorbel", "box": [220, 100, 120, 40]},
                        {"text": "2/10", "box": [700, 100, 80, 40]},
                        {"text": "2022", "box": [790, 100, 90, 40]},
                    ],
                },
                {
                    "text": "12. A question here",
                    "box": [100, 300, 500, 40],
                    "words": [
                        {"text": "12.", "box": [100, 300, 40, 40]},
                        {"text": "A", "box": [150, 300, 20, 40]},
                        {"text": "question", "box": [180, 300, 160, 40]},
                        {"text": "here", "box": [350, 300, 80, 40]},
                    ],
                },
            ],
        }
        marks = [[690, 95, 30, 60], [110, 290, 30, 60]]
        with mock.patch.object(
            ocrfix.wordlist, "known_word", lambda w, v=None: w.lower() in {"plain", "question", "here"}
        ):
            n = handwriting.drop_pen_words(ocr, marks, 29, 1600)
        self.assertEqual(n, 2)
        self.assertEqual(ocr["lines"][0]["text"], "Plain zorbel")
        self.assertEqual(ocr["lines"][1]["text"], "12. A question here")


class RuleDots(unittest.TestCase):
    def run_on(self, draw, lines):
        im = Image.new("L", (1200, 800), 255)
        draw(ImageDraw.Draw(im))
        ocr = {"width": 1200, "height": 800, "lines": lines}
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "p.png"
            im.save(f)
            return ocrfix.drop_rule_dots(ocr, f), ocr

    def dotline(self, text, x, y):
        return {
            "text": "\u2022 " + text,
            "box": [x, y, 500, 40],
            "words": [{"text": "\u2022", "box": [x, y, 12, 40]}]
            + [{"text": t, "box": [x + 40 + 90 * k, y, 80, 40]} for k, t in enumerate(text.split())],
        }

    def test_dots_of_a_rule_leave_the_text(self):
        def draw(d):
            for y in range(100, 700, 12):
                d.rectangle([300, y, 304, y + 4], fill=0)  # a dotted upright rule

        lines = [
            self.dotline("zorbel words here", 296, 200),
            self.dotline("quindle more words", 296, 400),
            {"text": "plain line", "box": [340, 300, 400, 40], "words": [{"text": "plain", "box": [340, 300, 80, 40]}]},
        ]
        n, ocr = self.run_on(draw, lines)
        self.assertEqual(n, 2)
        self.assertEqual(ocr["lines"][0]["text"], "zorbel words here")

    def test_a_list_s_own_bullets_stay(self):
        def draw(d):
            for y in (215, 415):
                d.ellipse([298, y, 308, y + 10], fill=0)  # bullets with blank paper between

        lines = [self.dotline("zorbel words here", 296, 200), self.dotline("quindle more words", 296, 400)]
        n, ocr = self.run_on(draw, lines)
        self.assertEqual(n, 0)
        self.assertTrue(ocr["lines"][0]["text"].startswith("\u2022"))


class SuspectWords(unittest.TestCase):
    def page(self, d):
        im = Image.new("L", (1200, 400), 255)
        ImageDraw.Draw(im).rectangle([100, 200, 900, 230], fill=0)
        f = Path(d) / "p.png"
        im.save(f)
        return f

    def run_with(self, words, readings, unknown=frozenset(), vocab=frozenset()):
        ws = [{"text": t, "box": [100 + 150 * k, 195, 120, 40]} for k, t in enumerate(words)]
        ocr = {
            "width": 1200,
            "height": 400,
            "lines": [{"text": " ".join(words), "box": [100, 195, 800, 40], "words": ws}],
        }
        calls = []

        def fake(*a, **k):
            return calls.append(1) or {"lines": [{"text": readings[(len(calls) - 1) % 3]}]}

        with tempfile.TemporaryDirectory() as d, mock.patch("bookcap.native.call", fake):
            ch = ocrfix.reread_suspects(
                ocr,
                self.page(d),
                set(unknown),
                vocab=set(vocab),
                known=lambda w: w.lower() in {"her", "cup", "modern", "modem"},
            )
        return ch, ocr["lines"][0]["text"]

    def test_two_sizes_agree_on_a_known_word(self):
        ch, t = self.run_with(["ner", "cup."], ["her cup.", "her cup.", "ner cup."], unknown={"ner"})
        self.assertEqual(t, "her cup.")

    def test_a_lost_leading_dot_from_one_size(self):
        ch, t = self.run_with(["the", "45", "Zorb"], ["the 45 Zorb", "the .45 Zorb", "the 45 Zorb"])
        self.assertEqual(t, "the .45 Zorb")

    def test_an_ampersand_pair(self):
        ch, t = self.run_with(["40", "SSW", "and"], ["40 SSW and", "40 S&W and", "40 S8W and"])
        self.assertIn("S&W", t)

    def test_a_split_vote_without_the_book_s_word_stays(self):
        ch, t = self.run_with(
            ["with", "moder", "zorb"], ["with modern zorb", "with moder zorb", "with modem zorb"], unknown={"moder"}
        )
        self.assertEqual(t, "with moder zorb")
        ch, t = self.run_with(
            ["with", "moder", "zorb"],
            ["with modern zorb", "with moder zorb", "with modem zorb"],
            unknown={"moder"},
            vocab={"modern"},
        )
        self.assertEqual(t, "with modern zorb")

    def test_a_different_word_is_not_taken(self):
        ch, t = self.run_with(["zap", "ner", "cup"], ["zap quindle cup"] * 3, unknown={"ner"})
        self.assertEqual(t, "zap ner cup")

    def test_a_decimal_point_seen_in_the_ink(self):
        im = Image.new("L", (400, 200), 255)
        d = ImageDraw.Draw(im)
        d.rectangle([105, 132, 111, 138], fill=0)  # the point, on the baseline
        d.rectangle([120, 100, 140, 138], fill=0)  # "4"
        d.rectangle([146, 100, 166, 138], fill=0)  # "5"
        g = np.asarray(im)
        self.assertTrue(ocrfix._dot_before_digits(g, [100, 95, 70, 48], 1, 1))
        im2 = Image.new("L", (400, 200), 255)
        ImageDraw.Draw(im2).rectangle([120, 100, 140, 138], fill=0)
        self.assertFalse(ocrfix._dot_before_digits(np.asarray(im2), [100, 95, 70, 48], 1, 1))


class LabelsAndCorrections(unittest.TestCase):
    def test_a_picture_label_beside_the_text_is_read_last(self):
        lines = [line(f"body line {k} of zorbel quindle text", 1100, 300 + k * 60, 1800) for k in range(8)]
        lines.append(line("Casing", 800, 300 + 4 * 60, 120))  # beside line 4, alone
        ocr = {"width": 3400, "height": 2200, "lines": lines}
        self.assertEqual(ocrfix.mark_labels(ocr), 1)
        self.assertTrue(lines[-1].get("label"))
        got = drawn_order(ocr)
        self.assertEqual(got[-1], "Casing")
        roles, _, _ = analysis.classify_roles(lines, 3400, 2200)
        order, _ = analysis.reading_order(lines, 3400, 2200, roles)
        self.assertEqual(lines[order[-1]]["text"], "Casing")

    def test_a_sentence_end_or_a_number_is_not_a_label(self):
        lines = [line(f"body line {k} of zorbel quindle text", 1100, 300 + k * 60, 1800) for k in range(8)]
        lines.append(line("an inch.", 800, 300 + 4 * 60, 120))
        lines.append(line("21.", 800, 300 + 6 * 60, 60))
        self.assertEqual(ocrfix.mark_labels({"width": 3400, "height": 2200, "lines": lines}), 0)

    def test_find_replace_word_for_word(self):
        ocr = {"width": 1000, "height": 400, "lines": [line("Tea cnps are", 100, 100, 600)]}
        done = ocrfix.apply_corrections(
            ocr,
            None,
            24,
            [
                {"page": 24, "find": "Tea cnps are", "replace": "Tea cups are"},
                {"page": 25, "find": "Tea", "replace": "Coffee"},
            ],
        )
        self.assertEqual(len(done), 1)
        self.assertEqual(ocr["lines"][0]["text"], "Tea cups are")

    def test_a_missed_line_is_added_only_when_the_ink_reads_so(self):
        im = Image.new("L", (1000, 400), 255)
        ImageDraw.Draw(im).rectangle([100, 175, 180, 200], fill=0)  # the missed line's ink
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "p.png"
            im.save(f)
            for reading, n in (("alm.", 1), ("zap", 0)):
                ocr = {"width": 1000, "height": 400, "lines": [line("the point of", 100, 100, 600)]}
                with mock.patch.object(ocrfix.lines, "_read_band", lambda *a, r=reading: [(r, [0, 0, 10, 10], [])]):
                    done = ocrfix.apply_corrections(ocr, f, 7, [{"page": 7, "below": "the point of", "text": "aim."}])
                self.assertEqual(len(done), n)
                if n:
                    self.assertEqual(ocr["lines"][-1]["text"], "aim.")

    def test_a_missed_line_read_in_its_own_box(self):
        im = Image.new("L", (1000, 400), 255)
        ImageDraw.Draw(im).rectangle([40, 140, 200, 160], fill=0)  # flush left under a centred heading
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "p.png"
            im.save(f)
            seen = []

            def read(cut, *a):
                seen.append(cut.shape)
                return [("1. Note (2011).", [0, 0, 10, 10], [])]

            for at, n in ((None, 0), ([30, 130, 900, 40], 1)):
                ocr = {"width": 1000, "height": 400, "lines": [line("Chapter 9", 400, 100, 200)]}
                c = {"page": 7, "below": "Chapter 9", "text": "1. Note (2011)."}
                if at:
                    c["at"] = at
                with mock.patch.object(ocrfix.lines, "_read_band", read):
                    done = ocrfix.apply_corrections(ocr, f, 7, [c])
                self.assertEqual(len(done), n)
            self.assertEqual(ocr["lines"][-1]["text"], "1. Note (2011).")
            self.assertLess(ocr["lines"][-1]["box"][0], 60)


class Round5(unittest.TestCase):
    """Labels read last instead of dropped, leaders that are not rules, a form's blanks that are not a column,
    one type size for every column (2026-12-05, round 5)."""

    def test_dotted_leaders_are_not_a_rule(self):
        lines = []
        for k in range(8):
            y = 300 + k * 90
            lines.append(line(f"ZORBEL OFFICE {k}", 100, y, 500))
            num = line(f".. (555) 010-{k:04d}", 1250, y, 400)
            lines.append(num)
            lines.append(line(f"QUINDLE DESK {k}", 1800, y + 10, 500))
            lines.append(line(f"{'..' if k % 2 else '...'} (555) 020-{k:04d}", 2900, y + 10, 330))
        self.assertEqual(analysis.rule_marks(lines, LH), [])
        got = analysis.column_blocks(
            [ln["box"] for ln in lines], LH, 2200, [ln["text"] for ln in lines], rules=analysis.rule_marks(lines, LH)
        )
        self.assertIsNone(got)  # each name stays on its row with its number

    def test_a_form_s_blanks_at_line_ends_are_not_a_column(self):
        lines = [line(f"left question {k} about the zorbel", 100, 300 + k * 60, 1400) for k in range(12)]
        for k in range(12):
            w = 1400 if k in (0, 1, 10, 11) else 1000  # a few lines run the column's full width
            lines.append(line(f"right answer {k} quindle wem", 1800, 300 + k * 60, w))
        lines.append(line("____ fasp", 2900, 300 + 3 * 60, 300))
        lines.append(line("____ morrow", 2900, 300 + 8 * 60, 300))
        got = analysis.column_blocks([ln["box"] for ln in lines], LH, 2200, [ln["text"] for ln in lines])
        order = [lines[i]["text"] for blk in got for i in blk]
        self.assertEqual(order.index("____ fasp"), order.index("right answer 3 quindle wem") + 1)
        self.assertEqual(order.index("____ morrow"), order.index("right answer 8 quindle wem") + 1)

    def test_a_row_of_photo_names_under_the_text_is_read_last(self):
        lines = [line(f"body line {k} of zorbel quindle text", 100, 300 + k * 60, 3000) for k in range(6)]
        lines += [
            line("Slide-Mounted Plim", 120, 800, 500),
            line("Frame-Mounted Wem", 1300, 795, 480),
            line("Trigger Tarrock", 2500, 800, 380),
        ]
        ocr = {"width": 3400, "height": 2200, "lines": lines}
        self.assertEqual(ocrfix.mark_labels(ocr), 3)
        self.assertEqual(drawn_order(ocr)[-3:], ["Slide-Mounted Plim", "Frame-Mounted Wem", "Trigger Tarrock"])

    def test_a_heading_over_its_text_is_not_a_label(self):
        lines = [line("Zorbel Basics", 100, 300, 400), line("Quindle Rules", 1800, 300, 400)]
        lines += [line(f"text {k} under the heading here", 100, 370 + k * 60, 1400) for k in range(5)]
        lines += [line(f"more {k} under the other heading", 1800, 370 + k * 60, 1400) for k in range(5)]
        self.assertEqual(ocrfix.mark_labels({"width": 3400, "height": 2200, "lines": lines}), 0)

    def test_the_words_round_a_diagram_are_read_last(self):
        lines = [line(f"caption {k} beside the wheel of parts", 2300, 900 + k * 60, 900) for k in range(5)]
        lines += [
            line("Zorbing", 400, 500, 250),
            line("7", 800, 560, 30),
            line("Plimming", 300, 1000, 300),
            line("2", 1200, 1300, 30),
            line("INDEX", 1800, 600, 200),
        ]
        ocr = {"width": 3400, "height": 2200, "lines": lines}
        ocrfix.mark_labels(ocr)
        self.assertEqual(sorted(ln["text"] for ln in lines if ln.get("label")), ["2", "7", "Plimming", "Zorbing"])
        got = drawn_order(ocr)
        self.assertEqual(sorted(got[-4:]), ["2", "7", "Plimming", "Zorbing"])
        caps = [i for i, t in enumerate(got) if t.startswith("caption")]
        self.assertEqual(caps, list(range(caps[0], caps[0] + 5)))

    def test_a_step_number_and_a_slanted_label_stay_in_the_text(self):
        lines = [line(f"step caption {k} of zorbel text", 400, 300 + k * 60, 1400) for k in range(5)]
        num = line("4", 200, 280, 60, h=90)  # set large in its circle
        slant = line("Lead nose", 1900, 900, 200)
        slant["quad"] = [1900, 1000, 2050, 900, 2100, 960, 1950, 1060]  # rising at about 34 degrees
        lines += [num, slant]
        ocr = {"width": 3400, "height": 2200, "lines": lines}
        ocrfix.mark_labels(ocr)
        self.assertIn(num, ocr["lines"])
        self.assertFalse(num.get("label"))
        self.assertIn(slant, ocr["lines"])
        self.assertTrue(slant.get("label"))
        self.assertNotIn("figure_lines", ocr)

    def test_a_label_correction_keeps_the_words(self):
        ocr = {"width": 1000, "height": 400, "lines": [line("EDERA", 100, 100, 200), line("body text", 100, 200, 600)]}
        done = ocrfix.apply_corrections(ocr, None, 16, [{"page": 16, "label": "EDERA"}])
        self.assertEqual(len(done), 1)
        self.assertTrue(ocr["lines"][0].get("label"))
        self.assertEqual(len(ocr["lines"]), 2)

    def test_columns_are_drawn_in_one_type_size(self):
        ops, _ = pdfbuild.text_layer_ops(two_columns(6), 600, 400, level=True)
        sizes = set(re.findall(r"/FBC ([0-9.]+) Tf", ops))
        self.assertEqual(len(sizes), 1)


class PageList(unittest.TestCase):
    def test_corrections_file_kinds(self):
        self.assertTrue(
            valid_corrections(
                [
                    {"page": 3, "find": "a", "replace": "b"},
                    {"page": 4, "below": "x", "text": "y"},
                    {"page": 5, "drop": "z"},
                    {"page": 6, "label": "w"},
                ]
            )
        )
        self.assertFalse(valid_corrections([{"page": 3, "find": "a"}]))
        self.assertFalse(valid_corrections({"page": 3}))

    def test_parse(self):
        self.assertEqual(parse_pages("198-202,5"), [5, 198, 199, 200, 201, 202])
        self.assertEqual(parse_pages(""), [])
        with self.assertRaises(BookcapError):
            parse_pages("9-3")


if __name__ == "__main__":
    unittest.main()
