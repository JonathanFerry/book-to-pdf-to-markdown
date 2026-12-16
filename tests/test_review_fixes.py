"""Fixes from the operator's page-by-page QA review of 2026-11-28 (invented pages, no book content)."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from bookcap import ocrfix, pdfbuild, qa


def L(text, x, y, w, h=30):
    ws = text.split()
    step = w / max(1, len(ws))
    return {
        "text": text,
        "box": [x, y, w, h],
        "words": [{"text": t, "box": [x + i * step, y, step - 6, h]} for i, t in enumerate(ws)],
    }


def run(fn, im, ocr, *a):
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "p.png"
        im.save(p)
        return fn(ocr, p, *a)


BODY = "one two three four five six seven eight nine ten"


class CaptionedFigures(unittest.TestCase):
    def test_figure_labels_leave_the_text_table_cells_stay(self):
        lines = [
            L(BODY, 100, 40, 1000),
            L("end of paragraph.", 100, 80, 300),
            L("Generation 0", 300, 200, 150),
            L("Success 1", 700, 260, 120),
            L("(a)", 250, 150, 40),
            L("FIGURE 2.4. Three sketches of a shape shown above.", 200, 400, 800),
            L(BODY, 100, 470, 1000),
            L("TABLE 6.2. Possibilities.", 100, 560, 400),
            L("Door Chose", 150, 620, 200),
            L("1 2 goat", 450, 620, 200),
            L("Total 13 47", 150, 680, 300),
            L(BODY, 100, 760, 1000),
            L(BODY, 100, 800, 1000),
        ]
        ocr = {"width": 1200, "height": 1000, "lines": lines}
        n = run(lambda o, p: ocrfix.figure_text_out(o, [], p, 1000), Image.new("L", (1200, 1000), 255), ocr)
        kept = [ln["text"] for ln in ocr["lines"]]
        self.assertEqual(n, 3)  # a table is typeset text: its cells stay (2026-12-06)
        self.assertIn("end of paragraph.", kept)
        self.assertTrue(any(t.startswith("FIGURE 2.4") for t in kept))
        self.assertTrue(any(t.startswith("TABLE 6.2") for t in kept))
        self.assertFalse(any(t in kept for t in ("Generation 0", "Success 1", "(a)")))
        self.assertTrue(all(t in kept for t in ("Door Chose", "1 2 goat", "Total 13 47")))

    def test_facing_page_of_a_facsimile_spread(self):
        left = {
            "width": 1200,
            "height": 1000,
            "lines": [
                L(t, 450, 100 + 60 * i, 300) for i, t in enumerate(["A", "SHORT", "ESSAY", "ON", "GARDEN", "WALLS"])
            ],
        }
        right = {
            "width": 1200,
            "height": 1000,
            "lines": [L("FIGURE 8.1. An old page.", 200, 700, 800), L(BODY, 100, 760, 1000)],
            "figure_lines": [L("old type", 450, 100, 300)],
            "picture_page": True,
        }
        self.assertEqual(ocrfix.facing_figure_out(left, right, 1000), 6)
        self.assertEqual(left["lines"], [])


class LineEdges(unittest.TestCase):
    def test_comma_dash_and_tick(self):
        im = Image.new("L", (1000, 400), 255)
        d = ImageDraw.Draw(im)
        for x in range(100, 400, 12):
            d.rectangle((x, 50, x + 8, 75), fill=0)  # "For example" letters, baseline 75
        d.rectangle((401, 70, 403, 82), fill=0)  # a comma: below the baseline
        d.rectangle((600, 160, 640, 163), fill=0)  # a dash before a source name
        d.rectangle((660, 145, 800, 170), fill=0)
        d.line((52, 270, 58, 278), fill=0, width=3)  # a tick: short arm down, long arm up
        d.line((58, 278, 72, 250), fill=0, width=3)
        d.rectangle((80, 252, 200, 278), fill=0)
        lines = [
            dict(L("For example", 100, 50, 300), baseline=75, x_height=14),
            dict(L("REVIEWER", 660, 140, 140), baseline=170, x_height=16),
            dict(L("- Gazette", 600, 200, 200), baseline=230, x_height=16),
            dict(L("/ FIELD NOTES", 50, 248, 150)),
        ]
        lines[0]["words"][-1]["box"][2] = 397 - lines[0]["words"][-1]["box"][0]  # OCR's box ends at the ink
        lines[3]["words"][0]["box"] = [50, 248, 25, 32]
        ocr = {"width": 1000, "height": 400, "lines": lines}
        run(ocrfix.fix_line_edges, im, ocr)
        self.assertEqual(
            [ln["text"] for ln in ocr["lines"]], ["For example,", "—REVIEWER", "—Gazette", "✓ FIELD NOTES"]
        )


class TextLayer(unittest.TestCase):
    def test_label_drawn_before_its_line_with_a_space(self):
        ocr = {
            "width": 600,
            "height": 800,
            "lines": [
                dict(L("sometimes get a feeling", 130, 400, 400, 20), baseline=416, x_height=8),
                dict(L("la:", 80, 401, 20, 18), baseline=416, x_height=7),
            ],
        }
        ops, _ = pdfbuild.text_layer_ops(ocr, 600, 800, level=True)
        self.assertLess(ops.index(pdfbuild._hex("la:")), ops.index(pdfbuild._hex("sometimes")))

    def test_tab_label_and_title_get_separate_bands(self):
        ocr = {
            "width": 600,
            "height": 800,
            "lines": [
                dict(L("PART 7", 40, 230, 120, 24), baseline=252, x_height=16),
                dict(L("A Walk in the Park", 200, 200, 300, 36), baseline=228, x_height=18),
            ]
            + [dict(L(BODY, 40, 300 + 30 * i, 500, 20), baseline=316 + 30 * i, x_height=8) for i in range(6)],
        }
        rows = []
        for ln in pdfbuild.text_layer_ops(ocr, 600, 800, level=True)[0].splitlines():
            if " Tm " in ln:
                f = ln.split()
                fs, oy = float(f[1]), float(f[8])
                rows.append((oy, fs))
        tab, title = rows[0], rows[1]  # emitted top row first
        lift = 0.2

        def bottom(r):
            return r[0] - lift * r[1]

        def top(r):
            return bottom(r) + r[1]

        self.assertLessEqual(min(top(tab), top(title)) - max(bottom(tab), bottom(title)), 0.01 * 36)

    def test_grid_keeps_each_line_on_its_letters_when_spacing_is_uneven(self):
        # notes set tighter within an entry (41) than between entries (49): one band height for all, each
        # band centred on its own line's letters, not on a fitted straight line
        ys, y = [], 100
        for i in range(10):
            ys.append(y)
            y += 49 if i % 2 else 41
        lines = [dict(L(BODY, 40, yy, 500, 30), baseline=yy + 24, x_height=12) for yy in ys]
        g = pdfbuild._paragraph_grid(lines, 30)
        self.assertGreaterEqual(len(g), 8)
        heights = {round(v[1], 3) for v in g.values()}
        self.assertEqual(len(heights), 1)
        for ln in lines:
            if id(ln) in g:
                top, band, _ = g[id(ln)]
                self.assertAlmostEqual(top + band / 2, pdfbuild._text_centre(ln), delta=0.5)


class SpreadEvidence(unittest.TestCase):
    def test_short_left_aligned_page_is_not_a_spread(self):
        import numpy as np

        from bookcap import imaging

        a = np.full((900, 700), 255, dtype=np.uint8)
        for i in range(3):
            a[100 + 40 * i : 120 + 40 * i, 60:280] = 0  # three short lines on the left, nothing right
        self.assertFalse(imaging.spread_evidence(a)["two_pages"])
        b = np.full((900, 700), 255, dtype=np.uint8)
        for i in range(12):
            b[100 + 40 * i : 120 + 40 * i, 420:660] = 0  # a blank left page facing a printed right page
        self.assertTrue(imaging.spread_evidence(b)["two_pages"])

    def test_single_page_with_a_right_aligned_title_is_not_a_spread(self):
        # a half-title page: one title line set right of centre, the rest blank (a single page that
        # looked like a spread with an empty left page)
        import numpy as np

        from bookcap import imaging

        a = np.full((1702, 1482), 255, dtype=np.uint8)
        a[255:300, 795:1345] = 0
        self.assertFalse(imaging.spread_evidence(a)["two_pages"])


class QAFalseFlags(unittest.TestCase):
    def test_hyphen_halves_and_reference_lists_are_not_garbled(self):
        im = Image.new("L", (800, 400), 255)
        sel = [
            {"x": 50, "y": 50, "w": 700, "h": 30, "text": "developed by a long line of sta-"},
            {
                "x": 50,
                "y": 85,
                "w": 700,
                "h": 30,
                "text": "tisticians qzxv for some (mmmm) words. For example, statisti-",
            },
        ]
        unknown = {"tisticians", "statisti", "qzxv", "mmmm"}
        r = qa.check_page(im, sel, 1.0, {"width": 800}, [], unknown)
        self.assertFalse([p for p in r["problems"] if p["kind"] == "garbled text"])
        refs = [
            {
                "x": 50,
                "y": 50 + 35 * i,
                "w": 700,
                "h": 30,
                "text": f"Qzxa, B. ({1990 + i}). Qzxv qzxw qzxy qzxz qzxq. Jrnl {i}.",
            }
            for i in range(4)
        ]
        r = qa.check_page(im, refs, 1.0, {"width": 800}, [], {"qzxv", "qzxw", "qzxy", "qzxz", "qzxq", "jrnl"})
        self.assertFalse([p for p in r["problems"] if p["kind"] == "garbled text"])

    def test_photo_page_has_no_missed_ink(self):
        im = Image.new("L", (800, 1000), 255)
        ImageDraw.Draw(im).rectangle((80, 60, 700, 900), fill=150)
        ImageDraw.Draw(im).rectangle((80, 450, 90, 520), fill=60)
        r = qa.check_page(im, [], 1.0, {"width": 800}, [], set())
        self.assertEqual(r["problems"], [])


if __name__ == "__main__":
    unittest.main()
