"""Figure text found from the figures on the page image (bookcap/figures.py, 2026-12-06): labels drawn
crisp in a chart or diagram leave the text layer; captions, body text and tables stay; corrections can
put a line back ("keep")."""

import unittest

import numpy as np
from PIL import Image, ImageDraw

from bookcap import figures, ocrfix
from bookcap.cli import valid_corrections

W, H = 1200, 1600


def line(text, x, y, w, h=30):
    return {"text": text, "box": [x, y, w, h], "words": [{"text": text, "box": [x, y, w, h]}]}


def page_with_chart():
    """Body text above, a line chart (axes and a zig-zag) in the middle, a caption under it."""
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    lines = []
    y = 80
    for _k in range(8):  # a paragraph of body text
        lines.append(line("Body text of the page runs across the column here.", 100, y, 1000))
        d.rectangle([100, y + 8, 1100, y + 24], fill="black")
        y += 40
    # the chart: frame, axes and a dense zig-zag
    d.rectangle([250, 500, 950, 1000], outline="black", width=3)
    pts = [(260 + i * 14, 980 - (i * 37 % 420)) for i in range(49)]
    d.polygon([(260, 990)] + pts + [(946, 990)], fill=(170, 170, 170))  # shaded area under the curve
    d.line(pts, fill="black", width=4)
    for gx in range(260, 950, 60):
        d.line([(gx, 990), (gx, 1000)], fill="black", width=2)
    # labels inside the chart (crisp), a soft one already moved by the softness test
    lab_in = line("Sales", 600, 560, 90)
    lab_beside = line("Profit", 950, 700, 100)
    for ln in (lab_in, lab_beside):
        x, yy, w, h = ln["box"]
        d.rectangle([x, yy + 8, x + w, yy + 22], fill="black")
    soft = line("Costs", 400, 620, 90)
    caption = line("Figure 3. Sales and profit over ten years.", 250, 1030, 700)
    d.rectangle([250, 1038, 950, 1052], fill="black")
    after = line("More body text follows the figure on this page as usual.", 100, 1200, 1000)
    d.rectangle([100, 1208, 1100, 1224], fill="black")
    ocr = {"width": W, "height": H, "lines": lines + [lab_in, lab_beside, caption, after], "figure_lines": [soft]}
    return im, ocr, lab_in, lab_beside, caption


class FigureRegions(unittest.TestCase):
    def test_chart_found(self):
        im, ocr, *_ = page_with_chart()
        kinds = [r["kind"] for r in figures.find_regions(im, ocr)]
        self.assertIn("drawing", kinds)

    def test_labels_move_caption_and_body_stay(self):
        im, ocr, lab_in, lab_beside, caption = page_with_chart()
        moved = figures.figure_lines_to_move(ocr, im)
        texts = {ln["text"] for ln in moved}
        self.assertIn("Sales", texts)
        self.assertIn("Profit", texts)
        self.assertNotIn(caption["text"], texts)
        self.assertFalse(any(t.startswith("Body text") or t.startswith("More body") for t in texts))

    def test_no_figure_no_change(self):
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        ls = []
        for k in range(20):
            ls.append(line("Plain text line of a page without any figure.", 100, 80 + 50 * k, 1000))
            d.rectangle([100, 88 + 50 * k, 1100, 104 + 50 * k], fill="black")
        self.assertEqual(figures.figure_lines_to_move({"width": W, "height": H, "lines": ls}, im), [])

    def test_caption_like(self):
        self.assertTrue(figures.caption_like("Figure 7", 2, 1.0))
        self.assertTrue(figures.caption_like("© TOM VICTOR", 3, 1.0))
        self.assertTrue(figures.caption_like("Ada Byrne, 1971.", 3, 1.0))
        self.assertTrue(figures.caption_like("PART ONE", 2, 1.0))
        self.assertTrue(figures.caption_like("Big banner", 2, 1.6))
        self.assertFalse(figures.caption_like("Household", 1, 1.0))
        self.assertFalse(figures.caption_like("NUMBER OF INDIVIDUALS WITH", 4, 1.0))

    def test_separate_and_keep(self):
        import os
        import tempfile

        im, ocr, *_ = page_with_chart()
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "p.png")
            im.save(p)
            n = ocrfix.separate_figure_regions(ocr, p)
            self.assertGreaterEqual(n, 2)
            self.assertTrue(all(ln.get("in_figure") for ln in ocr["figure_lines"] if ln["text"] in ("Sales", "Profit")))
            self.assertNotIn("Sales", [ln["text"] for ln in ocr["lines"]])
            done = ocrfix.apply_corrections(ocr, p, 5, [{"page": 5, "keep": "Profit", "at": [940, 690, 120, 50]}])
            self.assertEqual(len(done), 1)
            self.assertIn("Profit", [ln["text"] for ln in ocr["lines"]])
            self.assertNotIn("Profit", [ln["text"] for ln in ocr["figure_lines"]])

    def test_keep_validates(self):
        self.assertTrue(valid_corrections([{"page": 3, "keep": "Situation"}]))


class GridOps(unittest.TestCase):
    def test_fill_holes_and_label(self):
        m = np.zeros((7, 7), bool)
        m[1:6, 1] = m[1:6, 5] = m[1, 1:6] = m[5, 1:6] = True
        self.assertTrue(figures._fill_holes(m)[3, 3])
        lab, n = figures._label(m)
        self.assertEqual(n, 1)

    def test_runs(self):
        m = np.zeros((3, 20), bool)
        m[1, 2:15] = True
        m[2, 0:3] = True
        r = figures._runs_at_least(m, 5, 1)
        self.assertTrue(r[1, 2:15].all())
        self.assertFalse(r[2].any())

    def test_distance(self):
        m = np.zeros((10, 10), bool)
        m[5, 5] = True
        d = figures._distance_within(m, 4)
        self.assertEqual(d[5, 5], 0)
        self.assertAlmostEqual(d[5, 8], 3)
        self.assertEqual(d[0, 0], 5)


if __name__ == "__main__":
    unittest.main()


class KeepSurvivesWholePageRule(unittest.TestCase):
    """An ad page at the back of a book: a book-cover picture with its lettering
    dropped, and a short blurb set under it that is no running text. figure_text_out's whole-page rule
    takes every line on such a page; a line a "keep" correction put back must stay (2026-12-06)."""

    def page(self, tmp):
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        d.rectangle([600, 200, 1000, 900], fill=(60, 60, 60))  # the cover picture
        cover = [
            line(t, 650, 300 + 60 * k, 300) for k, t in enumerate(["COMPANION BOOKLET", "2ND EDITION", "A. Author"])
        ]
        for ln in cover:
            ln["dropped"] = True
        blurb = line("A Companion Booklet walks members page by page", 150, 1000, 700)
        ad = line("AVAILABLE AT EXAMPLE.NET", 300, 1200, 450)
        for ln in (blurb, ad):
            x, y, w, h = ln["box"]
            d.rectangle([x, y + 8, x + w, y + 22], fill="black")
        path = f"{tmp}/p.png"
        im.save(path)
        moved_by_rule = [dict(blurb), dict(ad)]
        return path, {"width": W, "height": H, "lines": [], "figure_lines": cover + moved_by_rule}

    def test_kept_line_stays_through_figure_text_out(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path, ocr = self.page(tmp)
            done = ocrfix.apply_corrections(
                ocr,
                path,
                243,
                [{"page": 243, "keep": "A Companion Booklet walks members page by page", "at": [150, 990, 700, 50]}],
            )
            self.assertEqual(len(done), 1)
            self.assertEqual([ln["text"] for ln in ocr["lines"]], ["A Companion Booklet walks members page by page"])
            ocrfix.figure_text_out(ocr, [], path, 1000.0, None)
            self.assertEqual([ln["text"] for ln in ocr["lines"]], ["A Companion Booklet walks members page by page"])

    def test_without_keep_the_whole_page_goes(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path, ocr = self.page(tmp)
            ln = ocr["figure_lines"].pop()  # the ad line, back in the text layer by hand
            ocr["lines"].append(ln)
            ocrfix.figure_text_out(ocr, [], path, 1000.0, None)
            self.assertEqual(ocr["lines"], [])

    def test_keep_on_a_line_still_in_the_text(self):
        """At correction time the blurb is still in the text layer; figure_text_out takes it out later."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path, ocr = self.page(tmp)
            ocr["lines"] = [ocr["figure_lines"].pop(), ocr["figure_lines"].pop()]
            done = ocrfix.apply_corrections(
                ocr,
                path,
                243,
                [{"page": 243, "keep": "A Companion Booklet walks members page by page", "at": [150, 990, 700, 50]}],
            )
            self.assertEqual(len(done), 1)
            ocrfix.figure_text_out(ocr, [], path, 1000.0, None)
            self.assertEqual([ln["text"] for ln in ocr["lines"]], ["A Companion Booklet walks members page by page"])

    def test_reader_text_lines_counts_kept(self):
        a, b = line("one two three", 0, 0, 100), line("four five six", 0, 40, 100)
        b["kept"] = True
        self.assertEqual(ocrfix.reader_text_lines([a, b], None), {id(b)})
