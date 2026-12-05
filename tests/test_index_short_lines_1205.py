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
ENTRIES = [("Alder Vanta", 100, 160), ("ombril and", 130, 140), ("plinth", 130, 80), ("quaver", 130, 90),
           ("Bramble Coss", 100, 170), ("tessil from", 130, 150), ("wombat", 130, 95), ("yarrow", 130, 85),
           ("Corvid Lume", 100, 160), ("drennet of", 130, 140), ("Dunlin Moss", 100, 170)]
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
        texts = [l["text"] for l in sorted(ocr["lines"], key=lambda l: l["box"][1])]
        self.assertEqual(texts, READER)
        got = {l["text"]: l for l in ocr["lines"] if l.get("from_reader_text")}
        for k, (t, x, w) in enumerate(ENTRIES):
            if t in UNREAD:
                bx = got[t]["box"]
                self.assertEqual(bx[1], 100 + STEP * k)
                # boxed to the row's own ink, not the width of the entries around it
                self.assertAlmostEqual(bx[0], x, delta=2)
                self.assertAlmostEqual(bx[2], w + 1, delta=2)

    def test_skipped_word_is_not_glued_onto_the_next_entry(self):
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"wombat"})
            ocrfix.correct_from_reader_text(ocr, READER, page(d, ink()))
        self.assertNotIn("wombat", " ".join(l["text"] for l in ocr["lines"]))

    def test_no_ink_in_the_row_no_line(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [r for r, (t, _, _) in zip(ink(), ENTRIES) if t not in UNREAD]
            ocr = ocr_without()
            img = page(d, rows)
            n = ocrfix.fill_gap_lines(ocr, READER, img)
        self.assertEqual(n, 0)

    def test_a_speck_in_the_row_is_not_a_line(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [r for r, (t, _, _) in zip(ink(), ENTRIES) if t != "wombat"]
            ocr = ocr_without({"wombat"})
            img = page(d, rows)
            with Image.open(img) as im:
                dr = ImageDraw.Draw(im)
                y = 100 + STEP * 6
                dr.rectangle([140, y + 12, 143, y + 14], fill=0)     # a speck where the row would be
                im.save(img)
            n = ocrfix.fill_gap_lines(ocr, READER, img)
        self.assertEqual(n, 0)

    def test_one_word_line_read_with_a_stray_comma_still_anchors(self):
        # OCR read "yarrow," where the reader's text has "yarrow": the word after the gap still anchors it
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"wombat"}, texts={"yarrow": "yarrow,"})
            n = ocrfix.fill_gap_lines(ocr, READER, page(d, ink()))
        self.assertEqual(n, 1)
        self.assertIn("wombat", [l["text"] for l in ocr["lines"]])

    def test_short_fill_needs_both_lines_read_exactly(self):
        # the line above ends in a misread word: one or two reader words between loose anchors could be that
        # word's, so nothing is set
        with tempfile.TemporaryDirectory() as d:
            ocr = ocr_without({"wombat"}, texts={"tessil from": "tessil frqm"})
            n = ocrfix.fill_gap_lines(ocr, READER, page(d, ink()))
        self.assertEqual(n, 0)


if __name__ == "__main__":
    unittest.main()
