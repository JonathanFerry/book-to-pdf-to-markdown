"""12-06: two layout regressions found when three books were rebuilt on the 12-05 column code.

1. A table of percentiles (a header row "99th 95th ...", rows of a label and figures) under running text was
   split into two columns: its header lines ("95th") counted as lines starting with a small letter (the
   "th"), so the figures' side passed for running text. Rows must read across, as before.
2. A table's first heading, OCR'd level with the others but sorted after them, was taken for a word OCR
   never read: fill_gap_lines set it again, from the reader's text, on the table's top rule (a second copy
   of the word, boxed across the table).

Fixtures are invented words drawn at run time."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from bookcap import analysis, ocrfix

LH = 36.0
PROSE = [
    "torvel anquish meldrop sarvin oblique trenna",
    "wovel prandish cormant elvy saddow plenth",
    "quimber of the tallow rosk and fennick ovar",
    "dask morrow.",
]


def _percentile_page():
    """Running text, a table (labels, then a header row of ordinals and rows of figures), running text."""
    lines = []
    for k, t in enumerate(PROSE):
        lines.append(([136, 114 + 40 * k, 1209 if k < 3 else 277, 36], t.capitalize() if k == 0 else t))
    # the header row: the first two ordinals read alone, the rest as one line
    lines += [
        ([441, 312, 66, 28], "99th"),
        ([533, 311, 65, 30], "95th"),
        ([623, 312, 700, 28], "90th 85th 80th 75th 70th 65th 60th 55th"),
    ]
    for r, (label, w) in enumerate([("Vandor Coll.", 228), ("Pellis Univ.", 179), ("Other ones", 166)]):
        y = 357 + 45 * r
        lines.append(([142, y, w, 32], label))
        if r < 2:
            lines += [
                ([441, y, 54, 31], "2.94"),
                ([533, y, 54, 31], "1.72"),
                ([623, y, 695, 31], "0.77 0.58 0.31 0.21 0.14 0.09 0.06 0.04"),
            ]
        else:
            lines.append(([441, y, 880, 31], "1.12 0.36 0.14 0.07 0.05 0.03 0.02 0.01 0.01 0.00"))
    for k in range(14):
        t = PROSE[k % 3]
        lines.append(([136, 519 + 40 * k, 1208, 36], t.capitalize() if k % 4 == 0 else t))
    return lines


class PercentileTableReadsAcross(unittest.TestCase):
    def test_table_under_text_is_not_split_into_columns(self):
        lines = _percentile_page()
        got = analysis.column_blocks([b for b, _ in lines], LH, 1918, [t for _, t in lines])
        self.assertIsNone(got)

    def test_reading_order_keeps_each_row_whole(self):
        lines = _percentile_page()
        ocr = [{"text": t, "box": b, "words": [{"text": t, "box": b}]} for b, t in lines]
        order, cols = analysis.reading_order(ocr, 1482, 1918, {})
        texts = [ocr[i]["text"] for i in order]
        k = texts.index("99th")
        self.assertEqual(texts[k : k + 3], ["99th", "95th", "90th 85th 80th 75th 70th 65th 60th 55th"])
        k = texts.index("Vandor Coll.")
        self.assertEqual(texts[k + 1], "2.94")
        self.assertEqual(cols, 1)

    def test_figure_endings_are_not_small_letters_but_numbered_items_are(self):
        # two columns of numbered items in lower case still read as columns (a worksheet's lists)
        left = [([100, 100 + 40 * k, 420, 30], f"{k + 1}. lorem vintal opsa mirren") for k in range(8)]
        right = [([700, 100 + 40 * k, 420, 30], f"{k + 1}. trovic dalmen ospry quell") for k in range(8)]
        lines = left + right
        got = analysis.column_blocks([b for b, _ in lines], LH, 1918, [t for _, t in lines])
        self.assertIsNotNone(got)
        # the same with every line an ordinal's row ("12th 13th ..."): figures, not running text
        left = [([100, 100 + 40 * k, 420, 30], f"{k + 11}th {k + 12}th {k + 13}th") for k in range(8)]
        right = [([700, 100 + 40 * k, 420, 30], f"{k + 21}st {k + 22}nd {k + 23}rd") for k in range(8)]
        lines = left + right
        self.assertIsNone(analysis.column_blocks([b for b, _ in lines], LH, 1918, [t for _, t in lines]))


def _words(text, x, y, h, gap=10, cw=15):
    out, cx = [], x
    for t in text.split():
        out.append({"text": t, "box": [cx, y, cw * len(t), h]})
        cx += cw * len(t) + gap
    return out


def _line(text, x, y, h=36):
    ws = _words(text, x, y, h)
    x1 = ws[-1]["box"][0] + ws[-1]["box"][2]
    return {"text": text, "box": [x, y, x1 - x, h], "words": ws}


class TableHeadingReadOutOfOrder(unittest.TestCase):
    PARA = [
        "Torvel anquish meldrop sarvin oblique trenna wovel",
        "prandish cormant elvy saddow plenth quimber",
        "of the tallow rosk and fennick ovar dask",
        "morrow lindle:",
    ]
    AFTER = ["Wendrop the sallow kinnet barrow selvin", "trossel and the minnick orrow dale."]

    def _page(self, d, ocr_lines, rule=True):
        im = Image.new("L", (1482, 1918), 255)
        dr = ImageDraw.Draw(im)
        for ln in ocr_lines:
            for w in ln["words"]:
                x, y, ww, h = w["box"]
                dr.rectangle([x, y + 8, x + ww, y + h - 8], fill=0)
        if rule:
            dr.rectangle([135, 582, 1172, 594], fill=0)  # the table's top rule
        f = Path(d, "p.png")
        im.save(f)
        return f

    def _ocr(self, heading=True):
        lines = [_line(t, 173, 387 + 44 * k) for k, t in enumerate(self.PARA)]
        # the table's heading row: OCR's boxes put the first cell a few units lower than the other two
        lines += [_line("Gamut levels of tessel", 271, 600), _line("Fennets, orrows, if any", 753, 602)]
        if heading:
            lines.append(_line("Hollin", 152, 604, 30))
        lines += [_line(t, 176, 1068 + 48 * k) for k, t in enumerate(self.AFTER)]
        return {"width": 1482, "height": 1918, "lines": lines}

    READER = [" ".join(PARA), "Hollin", "Gamut levels of tessel", "Fennets, orrows, if any", " ".join(AFTER)]

    def test_heading_read_level_with_the_row_is_not_set_again(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = self._ocr()
            img = self._page(d, ocr["lines"])
            n = ocrfix.fill_gap_lines(ocr, self.READER, img)
        self.assertEqual(n, 0)
        self.assertEqual(sum(1 for ln in ocr["lines"] if ln["text"] == "Hollin"), 1)
        self.assertFalse(any(ln.get("from_reader_text") for ln in ocr["lines"]))

    def test_heading_ocr_never_read_is_still_set(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = self._ocr(heading=False)
            img = self._page(d, ocr["lines"])
            n = ocrfix.fill_gap_lines(ocr, self.READER, img)
        self.assertEqual(n, 1)
        self.assertEqual([ln["text"] for ln in ocr["lines"] if ln.get("from_reader_text")], ["Hollin"])


if __name__ == "__main__":
    unittest.main()
