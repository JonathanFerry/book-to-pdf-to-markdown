"""12-05: an index page's one-word entries OCR never read ("problem", "sickest" under a heading) are set as
lines of their own from the reader's text, in the rows the page prints them, not glued onto a neighbouring
entry and not dropped for being short. Fixtures are invented words drawn at run time."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from bookcap import ocrfix

STEP = 40


def line(text, y, x=100, w=None):
    toks = text.split()
    w = w or 70 * len(toks)
    words = [{"text": t, "box": [x + 70 * k, y, 60, 26]} for k, t in enumerate(toks)]
    return {"text": text, "box": [x, y, w, 26], "words": words}


def page(d, rows):
    """rows: (y, x, width) bars of ink, one per printed line."""
    im = Image.new("L", (900, 900), 255)
    dr = ImageDraw.Draw(im)
    for y, x, w in rows:
        dr.rectangle([x, y + 6, x + w, y + 20], fill=0)
    f = Path(d, "idx.png")
    im.save(f)
    return f


# an index column: headings at x=100, sub-entries at x=130; rows every STEP
ENTRIES = [
    ("Alder Vanta", 100, 160),
    ("ombril and", 130, 140),
    ("plinth", 130, 80),
    ("quaver", 130, 90),
    ("Bramble Coss", 100, 170),
    ("tessil from", 130, 150),
    ("wombat", 130, 95),
    ("yarrow", 130, 85),
    ("Corvid Lume", 100, 160),
    ("drennet of", 130, 140),
    ("Dunlin Moss", 100, 170),
]
UNREAD = {"plinth", "quaver", "wombat"}
READER = [t for t, _, _ in ENTRIES]


def ocr_without(unread=UNREAD, texts=None):
    lines = []
    for k, (t, x, w) in enumerate(ENTRIES):
        if t in unread:
            continue
        lines.append(line((texts or {}).get(t, t), 100 + STEP * k, x, w))
    return {"width": 900, "height": 900, "lines": lines}


def ink():
    return [(100 + STEP * k, x, w) for k, (t, x, w) in enumerate(ENTRIES)]


def run(ocr, img, reader=READER):
    ocrfix.correct_from_reader_text(ocr, reader, img)
    ocrfix.reconcile_lines(ocr, reader)
    return ocrfix.fill_gap_lines(ocr, reader, img)


class IndexOneWordLines(unittest.TestCase):
    def test_unread_one_word_entries_are_set_in_their_own_rows(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without()
            n = run(ocr, page(d, ink()))
        self.assertEqual(n, 3)
        texts = [ln["text"] for ln in sorted(ocr["lines"], key=lambda ln: ln["box"][1])]
        self.assertEqual(texts, READER)
        got = {ln["text"]: ln for ln in ocr["lines"] if ln.get("from_reader_text")}
        for k, (t, x, w) in enumerate(ENTRIES):
            if t in UNREAD:
                bx = got[t]["box"]
                self.assertAlmostEqual(bx[1], 100 + STEP * k, delta=2)
                # boxed to the row's own ink, not the width of the entries around it
                self.assertAlmostEqual(bx[0], x, delta=2)
                self.assertAlmostEqual(bx[2], w + 1, delta=2)

    def test_skipped_word_is_not_glued_onto_the_next_entry(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"wombat"})
            ocrfix.correct_from_reader_text(ocr, READER, page(d, ink()))
        self.assertNotIn("wombat", " ".join(ln["text"] for ln in ocr["lines"]))

    def test_no_ink_in_the_row_no_line(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [r for r, (t, _, _) in zip(ink(), ENTRIES, strict=False) if t not in UNREAD]
            ocr = ocr_without()
            img = page(d, rows)
            n = ocrfix.fill_gap_lines(ocr, READER, img)
        self.assertEqual(n, 0)

    def test_a_speck_in_the_row_is_not_a_line(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [r for r, (t, _, _) in zip(ink(), ENTRIES, strict=False) if t != "wombat"]
            ocr = ocr_without({"wombat"})
            img = page(d, rows)
            with Image.open(img) as im:
                dr = ImageDraw.Draw(im)
                y = 100 + STEP * 6
                dr.rectangle([140, y + 12, 143, y + 14], fill=0)  # a speck where the row would be
                im.save(img)
            n = ocrfix.fill_gap_lines(ocr, READER, img)
        self.assertEqual(n, 0)

    def test_one_word_line_read_with_a_stray_comma_still_anchors(self):
        # OCR read "yarrow," where the reader's text has "yarrow": the word after the gap still anchors it
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"wombat"}, texts={"yarrow": "yarrow,"})
            n = ocrfix.fill_gap_lines(ocr, READER, page(d, ink()))
        self.assertEqual(n, 1)
        self.assertIn("wombat", [ln["text"] for ln in ocr["lines"]])

    def test_a_short_last_line_in_a_paragraph_gap_is_set_where_its_ink_is(self):
        # a paragraph's last line ("plinthal.") above extra space before the next paragraph: two rows of room,
        # one line of ink; the word goes where the ink is
        texts = ["Alder Vanta ombril", "tessil from", "yarrow quill", "Corvid Lume drennet", "Dunlin Moss"]
        ys = [100, 140, 180, 300, 340]
        ocr = {"width": 900, "height": 900, "lines": [line(t, y) for t, y in zip(texts, ys, strict=False)]}
        reader = ["Alder Vanta ombril tessil from yarrow quill plinthal.", "Corvid Lume drennet Dunlin Moss"]
        with tempfile.TemporaryDirectory() as d:
            n = ocrfix.fill_gap_lines(ocr, reader, page(d, [(y, 100, 150) for y in ys] + [(220, 100, 70)]))
        self.assertEqual(n, 1)
        got = [ln for ln in ocr["lines"] if ln.get("from_reader_text")][0]
        self.assertEqual(got["text"], "plinthal.")
        self.assertAlmostEqual(got["box"][1], 220, delta=2)

    def test_a_drop_cap_under_a_title_still_goes_onto_its_line(self):
        # a chapter's first line with its drop cap "I" unread, a folio far above at the right and a title's
        # ink between: not a skipped line of its own, so the "I" still starts the line
        lines = [
            line("Nine", 40, x=700, w=50),
            line("remember the zorbit quill vantage ombril", 300, w=600),
            line("tessil from yarrow plinth quaver drennet", 340, w=600),
        ]
        ocr = {"width": 900, "height": 900, "lines": lines}
        reader = ["Nine", "I remember the zorbit quill vantage ombril tessil from yarrow plinth quaver drennet"]
        with tempfile.TemporaryDirectory() as d:
            ocrfix.correct_from_reader_text(
                ocr, reader, page(d, [(40, 700, 50), (150, 200, 400), (300, 100, 600), (340, 100, 600)])
            )
        self.assertTrue(ocr["lines"][1]["text"].startswith("I remember"))

    def test_a_word_beside_a_drop_cap_still_goes_onto_its_line(self):
        # a paragraph's one-word second line beside a drop cap OCR read as a line of its own reaching into
        # the room: not a line fill_gap_lines can set, so the word stays beside its neighbour
        lines = [
            line("Alder Vanta ombril quill", 100, w=600),
            line("tessil from yarrow plinth", 180, w=600),
            {"text": "Q", "box": [40, 100, 50, 100], "words": [{"text": "Q", "box": [40, 100, 50, 100]}]},
        ]
        ocr = {"width": 900, "height": 900, "lines": lines}
        reader = ["Alder Vanta ombril quill wombat tessil from yarrow plinth"]
        with tempfile.TemporaryDirectory() as d:
            ocrfix.correct_from_reader_text(ocr, reader, page(d, [(100, 100, 600), (140, 100, 90), (180, 100, 600)]))
        self.assertIn("wombat", " ".join(ln["text"] for ln in ocr["lines"]))

    def test_ink_mid_page_is_not_a_skipped_word(self):
        # an ornament centred in the gap, not at the column's edge: nothing is set there
        with tempfile.TemporaryDirectory() as d:
            rows = [r for r, (t, _, _) in zip(ink(), ENTRIES, strict=False) if t != "wombat"] + [
                (100 + STEP * 6, 500, 60)
            ]
            ocr = ocr_without({"wombat"})
            n = ocrfix.fill_gap_lines(ocr, READER, page(d, rows))
        self.assertEqual(n, 0)

    def test_first_and_last_entries_ocr_skipped_are_set_at_the_page_edges(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"Alder Vanta", "Dunlin Moss"})
            ocrfix.fill_gap_lines(ocr, READER, page(d, ink()))
        texts = [ln["text"] for ln in sorted(ocr["lines"], key=lambda ln: ln["box"][1])]
        self.assertEqual(texts[0], "Alder Vanta")
        self.assertEqual(texts[-1], "Dunlin Moss")
        self.assertAlmostEqual(
            sorted(ocr["lines"], key=lambda ln: ln["box"][1])[-1]["box"][1], 100 + STEP * 10, delta=2
        )

    def test_no_ink_below_the_last_line_no_edge_line(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"Dunlin Moss"})
            n = ocrfix.fill_gap_lines(ocr, READER, page(d, ink()[:-1]))
        self.assertEqual(n, 0)
        self.assertNotIn("Dunlin Moss", [ln["text"] for ln in ocr["lines"]])

    def test_short_heading_over_an_indented_entry_is_one_column(self):
        # a one-word heading barely overlapping the indented entry below it is still the same column
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"ombril and"})
            for ln in ocr["lines"]:
                if ln["text"] == "Alder Vanta":
                    ln["box"][2] = 40
            n = ocrfix.fill_gap_lines(ocr, READER, page(d, ink()))
        self.assertEqual(n, 1)

    def test_short_fill_needs_both_lines_read_exactly(self):
        # the line above ends in a misread word: one or two reader words between loose anchors could be that
        # word's, so nothing is set
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"wombat"}, texts={"tessil from": "tessil frqm"})
            n = ocrfix.fill_gap_lines(ocr, READER, page(d, ink()))
        self.assertEqual(n, 0)


if __name__ == "__main__":
    unittest.main()
