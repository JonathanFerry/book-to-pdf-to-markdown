"""A box set into both columns of a scanned page, with the text running round it. Fixtures are made at run time with
invented words."""

import unittest

from bookcap import analysis, ocrfix
from bookcap.ocrfix import columns, insets
from tests.test_dense_columns import GUTTER, LEFT, LH, RIGHT, STEP, WIDTH, drawn, line

NARROW = 340  # the width of a column's lines beside the box
TOP, BOTTOM = 10, 24  # the box stands beside these rows
BOX_X, BOX_W = 480, 640


def y_of(k):
    return 200 + k * STEP


def side_line(k, right=False, indent=0):
    """Line `k` of a column: narrow beside the box. Lines run on in small letters; an indented one starts a paragraph."""
    name = ("right" if right else "left") + str(k)
    beside = TOP <= k < BOTTOM
    w = NARROW if beside else WIDTH
    x = (RIGHT + WIDTH - w if right else LEFT) + indent
    text = f"{name} zorbel quindle" if beside else f"{name} zorbel quindle fasp morrow tarn"
    return line(text.capitalize() if indent else text, x, y_of(k), w - indent)


def box_line(n):
    return line(f"box{n} plim tarrock wem osk", BOX_X, y_of(TOP) + 30 + n * 34, BOX_W, 26)


def boxed_page(n=40, rows=11, paragraphs=((True, 12), (False, 16))):
    lines = []
    for k in range(n):
        lines += [side_line(k, right, 40 if (right, k) in paragraphs else 0) for right in (False, True)]
    return {"width": 1600, "height": 2400, "lines": [*lines, *(box_line(i) for i in range(rows))]}


def firsts(ocr):
    return [ocr["lines"][i]["text"].split()[0].lower() for i in analysis.analyze_page(1, ocr).order]


def column_text(n=40):
    return [f"{side}{k}" for side in ("left", "right") for k in range(n)]


BOX = [f"box{i}" for i in range(11)]


class BoxInColumns(unittest.TestCase):
    def test_the_columns_run_round_the_box(self):
        ocr = boxed_page()
        self.assertEqual(ocrfix.split_column_lines(ocr), 0)
        got = firsts(ocr)
        self.assertEqual([t for t in got if t not in BOX], column_text())
        # the box is read in one piece, before the paragraph that starts nearest its top
        self.assertEqual(got[got.index("box0") :][: len(BOX) + 1], [*BOX, "right12"])

    def test_a_page_mostly_beside_the_box_is_still_two_columns(self):
        """Few lines start where the columns do."""
        ocr = boxed_page(n=31)
        ocr["lines"] = [
            ln for ln in ocr["lines"] if ln["text"].split()[0].lower()[-2:] not in {str(k) for k in range(25, 31)}
        ]
        self.assertIsNotNone(ocrfix.find_gutter(ocr))

    def test_no_paragraph_beside_the_box(self):
        """Nothing says where it belongs: after the text, so that it breaks no sentence."""
        ocr = boxed_page(paragraphs=())
        ocrfix.split_column_lines(ocr)
        self.assertEqual(firsts(ocr), column_text() + BOX)

    def test_a_speck_in_the_margin_does_not_move_the_box(self):
        ocr = boxed_page()
        ocr["lines"].append(line("zz", 20, y_of(33) + 8, 14, 14))
        ocrfix.split_column_lines(ocr)
        got = firsts(ocr)
        self.assertEqual(got[got.index("box0") :][: len(BOX) + 1], [*BOX, "right12"])

    def test_a_line_read_on_into_the_box_is_cut(self):
        ocr = boxed_page()
        own = next(ln for ln in ocr["lines"] if ln["text"].startswith("left14 "))
        its = next(ln for ln in ocr["lines"] if ln["text"].startswith("box4 "))
        words = own["words"] + its["words"]
        joined = {
            "text": f"{own['text']} {its['text']}",
            "confidence": 1.0,
            "box": [LEFT, own["box"][1], BOX_X + BOX_W - LEFT, LH],
            "words": words,
        }
        ocr["lines"] = [joined if ln is own else ln for ln in ocr["lines"] if ln is not its]
        with drawn(ocr, rule=False) as image:
            self.assertEqual(ocrfix.split_column_lines(ocr, image), 1)
        got = firsts(ocr)
        self.assertEqual([t for t in got if t not in BOX], column_text())
        self.assertEqual([t for t in got if t in BOX], BOX)

    def test_the_box_is_not_cut_at_the_gutter(self):
        """Its lines have a word space over the gutter, and the columns' lines close above and below them."""
        ocr = boxed_page()
        with drawn(ocr, rule=False) as image:
            self.assertEqual(ocrfix.split_column_lines(ocr, image), 0)
            self.assertFalse(ocrfix.mark_read_across(ocr, image))

    def test_the_last_line_above_the_box_stays_in_its_column(self):
        """A short piece of it stands over the box."""
        ocr = boxed_page()
        k = next(i for i, ln in enumerate(ocr["lines"]) if ln["text"].startswith("left9 "))
        y = y_of(9)
        ocr["lines"][k : k + 1] = [line("left9 zorbel fasp", LEFT, y, 400), line("tail morrow", 560, y, 230)]
        ocrfix.split_column_lines(ocr)
        got = firsts(ocr)
        self.assertEqual(got[got.index("left9") :][:3], ["left9", "tail", "left10"])

    def test_pieces_of_a_row_are_read_from_left_to_right(self):
        ocr = boxed_page()
        k = next(i for i, ln in enumerate(ocr["lines"]) if ln["text"].startswith("left3 "))
        ocr["lines"][k : k + 1] = [
            line("left3 zorbel fasp", LEFT, y_of(3) + 3, 400),
            line("tail morrow", 560, y_of(3), 230),
        ]
        ocrfix.split_column_lines(ocr)
        got = firsts(ocr)
        self.assertEqual(got[got.index("left3") :][:3], ["left3", "tail", "left4"])

    def test_a_page_with_no_full_lines_is_for_a_person(self):
        """Nothing shows where the columns are, so their order isn't settled: the page is flagged."""
        ocr = boxed_page()
        ocr["lines"] = [ln for ln in ocr["lines"] if y_of(TOP) <= ln["box"][1] < y_of(BOTTOM)]
        with drawn(ocr, rule=False) as image:
            ocrfix.split_column_lines(ocr, image)
            self.assertIsNone(ocr.get("gutter"))
            self.assertTrue(ocrfix.mark_read_across(ocr, image))
        page = analysis.analyze_page(1, ocr)
        self.assertEqual(page.columns, 2)  # by the older rule, which reads the box into the columns
        self.assertIn("columns_read_across", [f["kind"] for f in page.flags])


class PictureThatFillsAColumn(unittest.TestCase):
    """It reaches into the other column, whose text runs on beside it. Its caption stands across both."""

    def page(self, caption):
        lines = [ln for ln in boxed_page(n=40, rows=0)["lines"]]
        lines = [ln for ln in lines if not (ln["box"][0] < GUTTER and y_of(TOP) <= ln["box"][1] < y_of(BOTTOM))]
        lines.append(line("left9 zorbel", LEFT + 40, y_of(9), WIDTH - 40))
        lines = [ln for ln in lines if ln["text"] != "left9 zorbel quindle fasp morrow tarn"]
        return {"width": 1600, "height": 2400, "lines": lines + caption}

    def test_the_caption_ends_neither_column(self):
        rows = [line(f"cap{n} plim tarrock wem osk", LEFT + 20, y_of(BOTTOM - 2) + 4 + 30 * n, 900, 24) for n in (0, 1)]
        ocr = self.page(rows)
        ocrfix.split_column_lines(ocr)
        got = firsts(ocr)
        text = [t for t in column_text() if not (t.startswith("left") and TOP <= int(t[4:]) < BOTTOM)]
        self.assertEqual([t for t in got if not t.startswith("cap")], text)
        self.assertEqual(got[got.index("cap0") :][:3], ["cap0", "cap1", "left9"])  # with the paragraph it breaks

    def test_a_caption_in_pieces_is_no_column(self):
        """Under a picture across the page: its own pieces stand to the left and right of its second line."""
        lines = [ln for ln in boxed_page(n=40, rows=0)["lines"] if not y_of(TOP) <= ln["box"][1] < y_of(BOTTOM)]
        y = y_of(BOTTOM - 2)
        lines += [line("cap0 plim tarrock", LEFT, y, 280, 24), line("wem osk", RIGHT + 350, y, 290, 24)]
        lines += [line("cap1 fasp morrow zorbel", 480, y + 10, 640, 24)]
        self.assertEqual(columns._run_past(lines, list(range(len(lines))), GUTTER, LH), [])


class NoBox(unittest.TestCase):
    def found(self, lines):
        return insets.find_insets(lines, list(range(len(lines))), GUTTER, LH)

    def test_plain_columns(self):
        self.assertEqual(self.found(boxed_page(n=10, rows=0)["lines"]), [])

    def test_short_lines_in_both_columns(self):
        """Dialogue: short lines that end anywhere, with full ones between them."""
        lines = []
        for k in range(40):
            for right in (False, True):
                x, w = (RIGHT if right else LEFT), WIDTH if k % 3 == 0 else 200 + (k * 97 + 31 * right) % 380
                lines.append(line(f"zorbel{k} quindle fasp", x, y_of(k), w))
        self.assertEqual(self.found(lines), [])

    def test_one_narrow_column(self):
        """A picture set into one column only."""
        lines = [side_line(k, right) for k in range(40) for right in (False, True)]
        lines = [line(ln["text"], RIGHT, ln["box"][1], WIDTH) if ln["text"].startswith("right") else ln for ln in lines]
        self.assertEqual(self.found(lines), [])
        body = list(range(len(lines)))
        got = [lines[i]["text"].split()[0] for i in columns.column_order(lines, body, GUTTER)]
        self.assertEqual(got, column_text())


if __name__ == "__main__":
    unittest.main()
