"""Dense two-column scans (lines OCR reads across the gutter) and captions alone on nearly empty pages.
Fixtures are made at run time with invented words."""

import contextlib
import copy
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import analysis, ocrfix, pdfbuild
from bookcap.ocrfix import columns
from bookcap.routes import pdf_source
from tests.helpers import needs_word_list

LH, STEP, GUTTER = 30, 40, 800
LEFT, RIGHT, WIDTH = 100, 810, 690


def line(text, x, y, w, h=LH):
    ws = text.split()
    step = w / len(ws)
    words = [{"text": t, "box": [x + k * step, y, step * 0.9, h]} for k, t in enumerate(ws)]
    words[-1]["box"][2] = step
    return {"text": text, "confidence": 1.0, "box": [x, y, w, h], "words": words}


def left(k, y=None):
    return line(f"left{k} zorbel quindle fasp morrow tarn", LEFT, 200 + k * STEP if y is None else y, WIDTH)


def right(k, y=None):
    return line(f"right{k} yavel plim tarrock wem osk", RIGHT, 200 + k * STEP if y is None else y, WIDTH)


def joined(k, rule=0):
    a, b = left(k), right(k)
    mid = [{"text": "|", "box": [rule, a["box"][1], 6, LH]}] if rule else []
    words = a["words"] + mid + b["words"]
    return {
        "text": " ".join(w["text"] for w in words),
        "confidence": 1.0,
        "box": [LEFT, a["box"][1], RIGHT + WIDTH - LEFT, LH],
        "words": words,
        "alternatives": [{"text": "both"}],
    }


def page(n=16, across=(), rule=0, extra=()):
    lines = []
    for k in range(n):
        lines += [joined(k, rule)] if k in across else [left(k), right(k)]
    return {"width": 1600, "height": 2400, "lines": [*lines, *extra]}


def wide_page(across):
    """The page with a gutter wide enough for a printed rule."""
    ocr = page(across=across)
    for ln in ocr["lines"]:
        for part in (ln, *ln["words"]):
            if part["box"][0] < GUTTER:
                part["box"][0] -= 15 if part["box"][0] > LEFT else 0
        if ln["text"].startswith("left"):
            ln["box"][2] = ln["words"][5]["box"][0] + ln["words"][5]["box"][2] - LEFT if len(ln["words"]) == 6 else 1410
    return ocr


def nudged(ocr):
    """OCR's boxes for joined lines: every space alike, so the right column's first word reaches into the gutter."""
    ocr = copy.deepcopy(ocr)
    for ln in ocr["lines"]:
        if ln.get("alternatives"):
            box = next(w["box"] for w in ln["words"] if w["text"].startswith("right"))
            box[0] -= 14
            box[2] += 14
    return ocr


@contextlib.contextmanager
def drawn(ocr, rule):
    """The page as an image: a block of ink for each word and, with `rule`, a broken line down the gutter."""
    im = Image.new("L", (ocr["width"], ocr["height"]), 255)
    pen = ImageDraw.Draw(im)
    for w in (w for ln in ocr["lines"] for w in ln["words"]):
        x, y, wide, high = w["box"]
        pen.rectangle((x, y + 4, x + wide - 8, y + high - 4), fill=0)
    if rule:
        for y in range(150, 900, 20):
            pen.rectangle((791, y, 793, y + 12), fill=60)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "page.png"
        im.save(path)
        yield path


def firsts(ocr):
    pa = analysis.analyze_page(1, ocr)
    return [ocr["lines"][i]["text"].split()[0] for i in pa.order], pa


class JoinedLines(unittest.TestCase):
    def test_cut_at_the_gutter_and_read_down_each_column(self):
        for rule in (0, 791, 801):  # no printed rule, or one read on either side of the gutter
            ocr = page(across=range(3, 11), rule=rule)
            self.assertEqual(ocrfix.split_column_lines(ocr), 8)
            self.assertAlmostEqual(ocr["gutter"], GUTTER, delta=LH)
            got, pa = firsts(ocr)
            self.assertEqual(got, [f"left{k}" for k in range(16)] + [f"right{k}" for k in range(16)])
            self.assertEqual(pa.columns, 2)
            self.assertNotIn("|", " ".join(ln["text"] for ln in ocr["lines"]))

    def test_a_cut_line_keeps_every_word_and_no_stale_reading(self):
        ocr = page(across=[4])
        before = sorted(w["text"] for ln in ocr["lines"] for w in ln["words"])
        ocrfix.split_column_lines(ocr)
        self.assertEqual(before, sorted(w["text"] for ln in ocr["lines"] for w in ln["words"]))
        cut = [ln for ln in ocr["lines"] if ln.get("repairs")]
        self.assertEqual(len(cut), 2)
        self.assertTrue(all(r["kind"] == "column_cut" for ln in cut for r in ln["repairs"]))
        self.assertTrue(all("alternatives" not in ln for ln in cut))

    def test_a_one_letter_word_beside_the_gutter_stays(self):
        ocr = page(across=[4])
        ws = next(ln for ln in ocr["lines"] if ln.get("alternatives"))["words"]
        x, y, w, h = ws[5]["box"]
        ws[5] = {"text": "I", "box": [x + w - 10, y, 10, h]}
        self.assertEqual(ocrfix.split_column_lines(ocr), 1)
        self.assertTrue(any(ln["text"].endswith(" I") for ln in ocr["lines"]))

    def test_spaces_measured_on_the_page(self):
        """OCR's word boxes in a joined line are estimates: the page image shows the gutter is blank, or is not."""
        for rule in (False, True):
            for across in ([6], [0], range(3, 11)):  # inside the text, at its edge, and a run of such lines
                ocr = wide_page(across)
                with drawn(ocr, rule) as image:
                    self.assertEqual(ocrfix.split_column_lines(nudged(ocr), image), len(across), (rule, across))

    def test_a_page_whose_lines_are_all_joined(self):
        """No line shows the gutter: the strip the whole page leaves blank does."""
        for rule in (False, True):
            ocr = wide_page(range(16))
            with drawn(ocr, rule) as image:
                self.assertEqual(ocrfix.split_column_lines(nudged(ocr)), 0)
                got = nudged(ocr)
                self.assertEqual(ocrfix.split_column_lines(got, image), 16)
            self.assertEqual(firsts(got)[0], [f"left{k}" for k in range(16)] + [f"right{k}" for k in range(16)])

    def test_a_page_set_across_is_not_cut(self):
        rng = random.Random(3)
        bank = ["pelm", "durnow", "askel", "vint", "brolly", "tamsin", "ockle", "yarrow", "finch", "o", "ti"]
        lines = [line(" ".join(rng.choices(bank, k=14)), 100, 200 + k * STEP, 1410) for k in range(30)]
        for ln in lines:  # words as wide as their letters, so the spaces fall where they may
            room = 1410 / (len(ln["text"]) + 1)
            at = 100.0
            for w in ln["words"]:
                w["box"] = [at, w["box"][1], room * (len(w["text"]) + 0.6), LH]
                at += room * (len(w["text"]) + 1)
        ocr = {"width": 1600, "height": 2400, "lines": lines}
        with drawn(ocr, False) as image:
            self.assertEqual(ocrfix.split_column_lines(ocr, image), 0)

    def test_a_line_between_two_columns_of_text_is_theirs(self):
        ocr = wide_page([6])
        word = next(ln for ln in ocr["lines"] if ln.get("alternatives"))["words"][5]
        word["box"][2] += 20  # the left column's line runs on into the gutter
        with drawn(ocr, False) as image:
            self.assertEqual(ocrfix.split_column_lines(ocr, image), 1)

    def test_a_line_set_across_both_columns_has_ink_in_the_gutter(self):
        ocr = wide_page([])
        ocr["lines"][12:14] = [line("pelm durnow askel vint brolly tamsin ockle yarrow finch", 100, 440, 1410)]
        with drawn(ocr, True) as image:
            self.assertEqual(ocrfix.split_column_lines(ocr, image), 0)

    def test_a_line_under_a_running_head_or_a_caption(self):
        """What stands in the middle of the page says nothing about the line next to it."""
        for y in (160, 240 + 6 * STEP):
            ocr = page(across=[0 if y == 160 else 7], extra=[line("ZORBEL QUINDLE", 600, y, 400)])
            if y != 160:
                ocr["lines"] = [ln for ln in ocr["lines"] if "ft6 " not in ln["text"] and "ht6 " not in ln["text"]]
            self.assertEqual(ocrfix.split_column_lines(ocr), 1, y)
            self.assertIn("ZORBEL QUINDLE", [ln["text"] for ln in ocr["lines"]])

    def test_the_rest_of_a_line_that_ocr_broke_at_a_wide_space(self):
        """ "... were well founded." | "But the king had" + "their ruin.": the second line starts and ends in mid-page."""
        ocr = wide_page([6])
        k = next(i for i, ln in enumerate(ocr["lines"]) if ln.get("alternatives"))
        ws = ocr["lines"][k]["words"]
        first, rest = ws[:2], ws[2:9]
        ocr["lines"][k : k + 1] = [
            line(
                " ".join(w["text"] for w in part),
                part[0]["box"][0],
                ws[0]["box"][1],
                sum(part[-1]["box"][::2]) - part[0]["box"][0],
            )
            | {"words": part}
            for part in (first, rest)
        ]
        with drawn(ocr, True) as image:
            self.assertEqual(ocrfix.split_column_lines(ocr, image), 1)
        got = [t for t in firsts(ocr)[0] if t[-1].isdigit()]
        self.assertEqual(got, [f"left{k}" for k in range(16)] + [f"right{k}" for k in range(16)])

    def test_a_line_above_one_that_leans_into_the_gutter(self):
        """A right-hand line whose box starts a little too far left can't be cut, and says nothing about its neighbour."""
        ocr = page(across=[6])
        lean = next(ln for ln in ocr["lines"] if ln["text"].startswith("right7 "))
        lean["box"] = [RIGHT - 50, lean["box"][1], WIDTH + 50, LH]
        self.assertEqual(ocrfix.split_column_lines(ocr), 1)
        got = [t for t in firsts(ocr)[0] if t[-1].isdigit()]
        self.assertEqual(got, [f"left{k}" for k in range(16)] + [f"right{k}" for k in range(16)])

    def test_each_part_has_the_height_of_its_own_words(self):
        ocr = page(across=[4])
        whole = next(ln for ln in ocr["lines"] if ln.get("alternatives"))
        whole["box"][1] -= 20
        whole["box"][3] += 40
        self.assertEqual(ocrfix.split_column_lines(ocr), 1)
        self.assertEqual({ln["box"][3] for ln in ocr["lines"]}, {LH})

    def test_boxes_that_touch_at_the_gutter(self):
        ocr = page()
        for ln in ocr["lines"]:
            if ln["text"].startswith("left"):
                ln["box"][2] += 15
        ocrfix.split_column_lines(ocr)
        self.assertEqual(firsts(ocr)[0][:16], [f"left{k}" for k in range(16)])

    def test_a_tilted_scan(self):
        ocr = page(n=40, across=range(3, 11))
        for ln in ocr["lines"]:
            for part in (ln, *ln["words"]):
                part["box"][0] -= 0.02 * part["box"][1]
        self.assertEqual(ocrfix.split_column_lines(ocr), 8)
        self.assertEqual(firsts(ocr)[0], [f"left{k}" for k in range(40)] + [f"right{k}" for k in range(40)])

    def test_the_pdf_text_layer_runs_down_each_column(self):
        ocr = page(across=range(3, 11))
        ocrfix.split_column_lines(ocr)
        ops, _ = pdfbuild.text_layer_ops(ocr, 400, 600)
        at = [ops.find(pdfbuild._hex(w)) for w in ("left0", "left15", "right0", "right15")]
        self.assertNotIn(-1, at)
        self.assertEqual(at, sorted(at))


class LeftAlone(unittest.TestCase):
    def unchanged(self, ocr):
        was = copy.deepcopy(ocr)
        self.assertEqual(ocrfix.split_column_lines(ocr), 0)
        self.assertEqual(ocr, was)

    def test_one_column(self):
        self.unchanged({"width": 1600, "height": 2400, "lines": [joined(k) for k in range(20)]})

    def test_a_contents_page(self):
        rows = [
            ln
            for k in range(20)
            for ln in (line("Zorbel quindle of fasp", 100, 200 + k * 40, 600), line(f"{k}", 1450, 200 + k * 40, 40))
        ]
        self.unchanged({"width": 1600, "height": 2400, "lines": rows})

    def test_a_few_lines_side_by_side(self):
        self.unchanged(page(n=4, extra=[line("zorbel quindle", 100, 600 + k * STEP, 300) for k in range(6)]))

    def test_lists_side_by_side(self):
        ocr = page()
        for ln in ocr["lines"]:
            ln["text"] = ln["text"].title()
        self.unchanged(ocr)

    def test_verse_with_ragged_ends(self):
        ocr = page()
        for k, ln in enumerate(ocr["lines"]):
            ln["box"][2] -= 60 * (k // 2 % 5)
        self.unchanged(ocr)

    def test_step_captions_in_four_columns(self):
        steps = [line("step zorbel fasp", x, 1000 + k * STEP, 250) for k in range(12) for x in (280, 1000, 1200)]
        self.unchanged(page(n=8, extra=steps))

    def test_a_paragraph_across_both_columns(self):
        wide = [line(" ".join(f"wide{k}{c}" for c in "abcdefg"), LEFT, 900 + k * STEP, 1400) for k in range(4)]
        ocr = page(extra=wide)
        self.assertEqual(ocrfix.split_column_lines(ocr), 0)
        self.assertEqual(sum(ln["text"].startswith("wide") for ln in ocr["lines"]), 4)

    def test_a_caption_across_both_columns_with_a_word_space_at_the_gutter(self):
        words = [("zorbel", 100, 330), ("quindle", 440, 354), ("fasp", 804, 300), ("morrow", 1114, 386)]
        wide = line(" ".join(w for w, _, _ in words), LEFT, 900, 1400)
        wide["words"] = [{"text": t, "box": [x, 900, w, LH]} for t, x, w in words]
        ocr = page(extra=[wide])
        self.assertEqual(ocrfix.split_column_lines(ocr), 0)
        self.assertIn("gutter", ocr)

    def test_cells_of_text_side_by_side(self):
        ocr = page(n=24)
        for ln in ocr["lines"]:
            ln["box"][1] += (ln["box"][1] - 200) // STEP // 3 * STEP
        self.unchanged(ocr)

    def test_a_running_head_between_its_date_and_page_number(self):
        head = [
            line("[ZORBEL.", 100, 100, 150),
            line("QUINDLE OF THE TARROCK", 500, 100, 600),
            line("481", 1440, 100, 50),
        ]
        self.assertEqual(ocrfix.split_column_lines(page(extra=head)), 0)

    def test_a_centred_title(self):
        ocr = page(extra=[line("The Quindle Tarrock", 600, 100, 400)])
        self.assertEqual(ocrfix.split_column_lines(ocr), 0)


class Order(unittest.TestCase):
    def sections(self, up_end, low_start, gap=900):
        lines = [f(k) for k in range(8) for f in (left, right)]
        y0 = 200 + 8 * STEP + gap
        lines += [f(k + 8, y0 + k * STEP) for k in range(8) for f in (left, right)]
        for ln in lines:
            if ln["text"].split()[0] in ("left7", "right7"):
                ln["text"] += up_end
            if ln["text"].split()[0] in ("left8", "right8"):
                ln["text"] = low_start(ln["text"])
        cap = line("Caption words", 700, y0 - 60, 200)
        ocr = {"width": 1600, "height": 2400, "lines": [*lines, cap]}
        self.assertEqual(ocrfix.split_column_lines(ocr), 0)
        self.assertEqual(
            [i for i in analysis.analyze_page(1, ocr).order if i != len(lines)],
            [i for i in columns.column_order(ocr["lines"], list(range(len(lines))), ocr["gutter"])],
        )
        body = list(range(len(ocr["lines"])))
        return [
            ocr["lines"][i]["text"].split()[0].lower() for i in columns.column_order(ocr["lines"], body, ocr["gutter"])
        ]

    def test_columns_run_on_under_a_picture(self):
        want = [f"left{k}" for k in range(16)] + [f"right{k}" for k in range(16)] + ["caption"]
        self.assertEqual(self.sections("-", str), want)
        # text that stops in mid-sentence runs on, whatever the next word looks like
        self.assertEqual(self.sections("", str.capitalize), want)

    def test_text_that_ended_above_starts_again_below(self):
        got = self.sections(".", str.capitalize)
        want = [f"left{k}" for k in range(8)] + [f"right{k}" for k in range(8)] + ["caption"]
        self.assertEqual(got[:17], want)

    def test_a_chapter_that_begins_lower_on_the_page(self):
        lines = [f(k) for k in range(8) for f in (left, right)]
        lines += [f(k + 8, 900 + k * STEP) for k in range(8) for f in (left, right)]
        lines[15]["text"] += "."
        lines[16]["text"] = lines[16]["text"].capitalize()
        body = [*lines, line("CHAPTER ZORBEL", 650, 700, 300)]
        order = columns.column_order(body, list(range(len(body))), GUTTER)
        got = [body[i]["text"].split()[0].lower() for i in order]
        want = [f"{side}{k}" for side in ("left", "right") for k in range(8)] + ["chapter"]
        self.assertEqual(got, want + [f"{side}{k}" for side in ("left", "right") for k in range(8, 16)])

    def test_first_and_last_lines_are_text_not_heads(self):
        ocr = page(n=50, extra=[line("ZORBEL HEAD", 600, 60, 400)])
        for ln in ocr["lines"][:-1]:
            ln["box"][1] += ln["box"][1] * 0.08 - 80
        ocrfix.split_column_lines(ocr)
        _, pa = firsts(ocr)
        roles = {ocr["lines"][i]["text"].split()[0]: r for i, r in pa.roles.items()}
        self.assertEqual({roles[k] for k in ("left0", "right0", "left49", "right49")}, {"body"})
        self.assertNotEqual(roles["ZORBEL"], "body")

    def test_a_columns_first_lines_that_reach_into_the_gutter(self):
        """On a scan that leans, OCR's box for a line can start in the gutter: its lines are text all the same."""
        ocr = page(n=50, extra=[line("ZORBEL HEAD", 600, 60, 400)])
        for ln in ocr["lines"][:-1]:
            ln["box"][1] += ln["box"][1] * 0.08 - 80
        ocrfix.split_column_lines(ocr)
        second = next(ln for ln in ocr["lines"] if ln["text"].startswith("right1 "))
        second["box"] = [second["box"][0] - 70, second["box"][1], second["box"][2] + 70, LH]
        _, pa = firsts(ocr)
        roles = {ocr["lines"][i]["text"].split()[0]: r for i, r in pa.roles.items()}
        self.assertEqual({roles[k] for k in ("left0", "right0", "right1", "left49", "right49")}, {"body"})
        self.assertNotEqual(roles["ZORBEL"], "body")

    def test_a_columns_first_and_last_lines_beside_rows_in_pieces(self):
        """OCR gave the second and the next to last row in pieces, none of them long: a whole row stands there all the
        same, so the lines at the top and the foot of the column are text."""
        ocr = page(n=50, extra=[line("ZORBEL HEAD", 600, 60, 400)])
        for ln in ocr["lines"][:-1]:
            ln["box"][1] += ln["box"][1] * 0.08 - 80
        ocrfix.split_column_lines(ocr)
        for name in ("right1", "right48"):
            k = next(i for i, ln in enumerate(ocr["lines"]) if ln["text"].startswith(name + " "))
            y = ocr["lines"][k]["box"][1]
            ocr["lines"][k : k + 1] = [
                line(f"{name} yavel", RIGHT, y + 2, 220),
                line("plim tarrock", RIGHT + 240, y, 210),
                line("wem osk", RIGHT + 470, y + 1, 220),
            ]
        got, pa = firsts(ocr)
        roles = {ocr["lines"][i]["text"].split()[0]: r for i, r in pa.roles.items()}
        self.assertEqual({roles[k] for k in ("left0", "right0", "left49", "right49")}, {"body"})
        self.assertEqual(got[got.index("right48") :][:4], ["right48", "plim", "wem", "right49"])

    def test_a_short_line_that_reaches_over_the_gutter_beside_the_other_columns_line(self):
        """The left column has a line of its own in that row, so the box is too wide and the line isn't set across."""
        ocr = page()
        ocrfix.split_column_lines(ocr)
        short = next(ln for ln in ocr["lines"] if ln["text"].startswith("right7 "))
        short["box"] = [RIGHT - 58, short["box"][1], 280, LH]
        got = [t for t in firsts(ocr)[0] if t[-1].isdigit()]
        self.assertEqual(got, [f"left{k}" for k in range(16)] + [f"right{k}" for k in range(16)])
        # with nothing beside it, it is a heading set across both
        ocr["lines"] = [ln for ln in ocr["lines"] if not ln["text"].startswith("left7 ")]
        got = [t for t in firsts(ocr)[0] if t[-1].isdigit()]
        self.assertEqual(got[:9], [f"left{k}" for k in range(7)] + ["right0", "right1"])


class LoneCaptions(unittest.TestCase):
    def words(self, *texts, conf=1.0):
        return pdf_source.has_words({"lines": [{"text": t, "confidence": conf} for t in texts]})

    def test_words_make_a_page_not_blank(self):
        self.assertTrue(self.words("The old barn"))
        self.assertTrue(self.words("Frontispiece"))

    @needs_word_list
    def test_specks_and_show_through_do_not(self):
        self.assertFalse(self.words())
        self.assertFalse(self.words(". ,", "i1"))
        self.assertFalse(self.words("xqz vrk"))
        self.assertFalse(self.words("The old barn", conf=0.3))

    def test_without_a_word_list(self):
        with mock.patch("bookcap.ocrfix.wordlist.dictionary", return_value=set()):
            self.assertTrue(self.words("xqz vrk"))
            self.assertFalse(self.words("xqz"))


if __name__ == "__main__":
    unittest.main()
