"""Each book judged against Apple Books' own text, and decisions that stay decided.

- readercheck: a run of the reader's words missing from a page's PDF text (and the pages around it) fails
  the page; an index's A-Z bar, hyphen-joined lists, a table's numbers and a picture's words don't.
- Rough signals cleared by the reader's text: low OCR confidence on a page whose text matches, ink without
  words where the reader shows none either, a page the reader shows twice.
- A problem accepted once stays accepted on a rebuild (by key, or by the text of an earlier accepted stop).
- fill_lost_runs: a line OCR never read beside a drop cap under a heading, or a page's last line, is set on
  its own line of ink from the reader's words.
- regress: a changed page is a regression only when it is worse against the reader's text."""

import tempfile
import unittest
from pathlib import Path

from bookcap import readercheck as rc, regress
from bookcap.validate import _accepted_texts

LINE1 = "The first line of the page runs on here with plenty of words"
LINE2 = "and this whole second line was never read by the OCR engine at all"
LINE3 = "while the third line closes the paragraph with a full stop."


class LostRuns(unittest.TestCase):
    def test_missing_line_is_lost(self):
        n, runs = rc.lost_runs(" ".join([LINE1, LINE2, LINE3]), ["", " ".join([LINE1, LINE3]), ""], 1)
        self.assertEqual(len(runs), 1)
        self.assertIn("second line was never read", runs[0])

    def test_line_on_next_page_is_not_lost(self):
        n, runs = rc.lost_runs(" ".join([LINE1, LINE2, LINE3]), [" ".join([LINE1, LINE3]), LINE2 + " more"], 0)
        self.assertEqual(runs, [])

    def test_alphabet_bar_and_hyphen_lists(self):
        reader = "Index A | B | C | D | E | F | G | H Abbot, 12 Brenda: patient-careful-cheerful-stubborn-curious"
        pdf = "Index ABCDEFGH Abbot, 12 Brenda: patient-careful-cheerful- stubborn-curious"
        self.assertEqual(rc.lost_runs(reader, [pdf], 0)[1], [])

    def test_numbers_and_picture_words_not_lost(self):
        reader = LINE1 + " 1 2 3 4 5 6 7 Stem petal leaf root seed bud " + LINE3
        pdf = LINE1 + " " + LINE3
        runs = rc.lost_runs(reader, [pdf], 0, skip={"stem", "petal", "leaf", "root", "seed", "bud"})[1]
        self.assertEqual(runs, [])

    def test_table_read_across_is_not_lost(self):
        # PDFKit splices a two-column table mid-word; pdftotext reads it whole: the words are there
        reader = "Works with steady patient attention depends mostly on shared routines to progress"
        pdf = "Member column Shows constant attenfocus tion whatever the week requires"
        alt = "Works with steady, patient attention; depends mostly on shared routines to progress"
        self.assertTrue(rc.lost_runs(reader, [pdf], 0)[1])
        self.assertEqual(rc.lost_runs(reader, [pdf], 0, alt_pages=[alt])[1], [])


class AzBar(unittest.TestCase):
    def test_index_bar_dropped(self):
        self.assertNotIn("Q", rc._no_az_bar("Zorn, Edith, 361 | A B C D E F G H I J K L M N O P Q R S T U V W X Y Z"))
        self.assertNotIn("Q", rc._no_az_bar("Zorn, Edith, 361 ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        self.assertIn("NASA", rc._no_az_bar("the NASA team"))


class TrimRun(unittest.TestCase):
    def test_trims(self):
        import re

        from bookcap import ocrfix

        def flat(t):
            return re.sub(r"[\W_]", "", t).lower()

        run = ["47(9):", "p.", "2214-9.", "51.Halvorsen,"]
        self.assertEqual(ocrfix._trim_run(run, None, {"text": "51. Halvorsen, K., et al."}, flat), run[:3])
        self.assertEqual(
            ocrfix._trim_run(["Studies,", "2011.", "33(4):"], {"text": "the evening routine. Rev Stud-"}, None, flat),
            ["ies,", "2011.", "33(4):"],
        )
        self.assertEqual(
            ocrfix._trim_run(["routine.", "Rev", "Studies"], {"text": "of the evening routine."}, None, flat),
            ["Rev", "Studies"],
        )


class Clears(unittest.TestCase):
    def setUp(self):
        self.rc = {
            "available": True,
            "failed_pages": [3],
            "pages": {
                1: {"words": 200, "letters": 1.0, "lost": []},
                2: {"words": 0, "letters": 1.0, "lost": []},
                3: {"words": 150, "letters": 1.0, "lost": ["x y z w v"]},
                4: {"words": 40, "letters": 1.0, "lost": []},
            },
        }
        self.pages = [
            {"page_text": "a"},
            {"page_text": ""},
            {"page_text": "b"},
            {"page_text": "Order form send cash now to the publisher"},
        ]

    def test_low_confidence_cleared_when_text_matches(self):
        self.assertTrue(rc.clears({"kind": "low_confidence_page", "page": 1}, self.rc, self.pages))
        self.assertIsNone(rc.clears({"kind": "low_confidence_page", "page": 3}, self.rc, self.pages))

    def test_ink_without_words_on_a_picture(self):
        self.assertIn("picture", rc.clears({"kind": "near_empty_ocr", "page": 2}, self.rc, self.pages))

    def test_duplicate_page_the_reader_shows_twice(self):
        pages = self.pages + [{"page_text": "Order form send cash now to the publisher"}]
        self.rc["pages"][5] = {"words": 40, "letters": 1.0, "lost": []}
        why = rc.clears({"kind": "duplicate_page", "page": 5, "detail": "same text as page 4"}, self.rc, pages)
        self.assertIn("prints it twice", why)
        self.assertIsNone(
            rc.clears({"kind": "duplicate_page", "page": 4, "detail": "same text as page 1"}, self.rc, pages)
        )

    def test_no_reader_text_clears_nothing(self):
        self.assertIsNone(rc.clears({"kind": "low_confidence_page", "page": 1}, {"available": False}, self.pages))


class AcceptedTexts(unittest.TestCase):
    def test_stop_followed_by_acceptance(self):
        h = [
            {"state": "NEEDS_REVIEW", "reason": "9 page(s) with low OCR confidence (first: [232, 253])"},
            {"state": "VALIDATING", "reason": "operator accepted: ok"},
            {"state": "NEEDS_REVIEW", "reason": "duplicate_page (page 9): same text as page 3"},
            {"state": "OCR", "reason": "operator redo from stage ocr"},
        ]
        t = _accepted_texts(h)
        self.assertIn("9 page(s) with low OCR confidence (first: [232, 253])", t)
        self.assertNotIn("duplicate_page (page 9): same text as page 3", t)

    def test_joined_stop_split_into_its_problems(self):
        r = "near_empty_ocr (page 4): only 3 characters; duplicate_page (page 9): same text as page 3"
        t = _accepted_texts(
            [{"state": "NEEDS_REVIEW", "reason": r}, {"state": "VALIDATING", "reason": "operator accepted: x"}]
        )
        self.assertIn("duplicate_page (page 9): same text as page 3", t)


class PagesDiff(unittest.TestCase):
    def test_worse_better_same(self):
        exp = {
            "page_text": ["a", "b", "c", "d"],
            "reader": {"pages": {"1": [0, 1.0], "2": [1, 0.99], "3": [0, 1.0], "4": [0, 1.0]}},
        }
        got = {
            "page_text": ["a", "B", "C", "D"],
            "reader": {"pages": {"1": [0, 1.0], "2": [0, 1.0], "3": [1, 1.0], "4": [0, 1.0]}},
        }
        diffs, changes = regress._pages_diff(exp, got)
        self.assertEqual(diffs, ["pages worse against Apple Books' text: [3]"])
        self.assertIn("pages better against Apple Books' text: [2]", changes)

    def test_no_reader_text_every_change_is_a_difference(self):
        diffs, _ = regress._pages_diff({"page_text": ["a", "b"]}, {"page_text": ["a", "x"]})
        self.assertTrue(diffs and "[2]" in diffs[0])


class SourceFromPdfDiff(unittest.TestCase):
    def snap(self, **source):
        return {"pages": 3, "source_from_pdf": {"state": "SUMMARY_PENDING", **source}}

    def test_more_full_text_failures_are_a_difference(self):
        diffs = regress._diff(self.snap(fulltext_fails=2), self.snap(fulltext_fails=5))
        self.assertEqual(diffs, ["source from PDF: full-text check fails 5 times (was 2)"])
        diffs = regress._diff(self.snap(), self.snap(fulltext_fails=1))  # an answer key from before the count
        self.assertEqual(diffs, ["source from PDF: full-text check fails 1 times (was 0)"])

    def test_the_same_or_fewer_failures_are_not(self):
        for exp, got in ((3, 3), (3, 1), (0, 0), (None, None), (0, None)):
            with self.subTest(exp=exp, got=got):
                self.assertEqual(regress._diff(self.snap(fulltext_fails=exp), self.snap(fulltext_fails=got)), [])


class FillLostRuns(unittest.TestCase):
    def _page(self, rows):
        from PIL import Image, ImageDraw

        im = Image.new("L", (1000, 700), 255)
        d = ImageDraw.Draw(im)
        for x0, y0, x1 in rows:
            for x in range(x0, x1, 14):  # letters as small blocks of ink
                d.rectangle([x, y0, x + 9, y0 + 22], fill=0)
        f = Path(self.td.name) / "p.png"
        im.save(f)
        return f

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.td.cleanup()

    def _line(self, text, x, y, w):
        words = text.split()
        unit = w / max(1, len(text))
        out, at = [], x
        for t in words:
            out.append({"text": t, "box": [at, y, unit * len(t), 24]})
            at += unit * (len(t) + 1)
        return {"text": text, "box": [x, y, w, 24], "words": out}

    def test_line_under_heading_beside_drop_cap(self):
        from bookcap import ocrfix

        img = self._page(
            [(450, 60, 560), (60, 160, 110), (130, 160, 900), (60, 190, 110), (130, 200, 900), (60, 240, 900)]
        )
        ocr = {
            "width": 1000,
            "height": 700,
            "lines": [
                self._line("DEDICATION", 450, 60, 110),
                self._line(LINE1, 130, 200, 770),
                self._line(LINE3, 60, 240, 840),
            ],
        }
        n = ocrfix.fill_lost_runs(ocr, ["DEDICATION " + LINE2 + " " + LINE1 + " " + LINE3], img)
        self.assertEqual(n, 1)
        new = [ln for ln in ocr["lines"] if ln.get("lost_run")][0]
        self.assertEqual(new["text"], LINE2)
        self.assertAlmostEqual(new["box"][1], 160, delta=8)
        self.assertGreaterEqual(new["box"][0], 125)  # beside the drop cap, not over it

    def test_last_line_of_page(self):
        from bookcap import ocrfix

        img = self._page([(60, 100, 900), (60, 140, 900), (60, 180, 500)])
        ocr = {
            "width": 1000,
            "height": 700,
            "lines": [self._line(LINE1, 60, 100, 840), self._line(LINE3, 60, 140, 840)],
        }
        n = ocrfix.fill_lost_runs(ocr, [LINE1 + " " + LINE3 + " result under one would count as a miss."], img)
        self.assertEqual(n, 1)
        self.assertIn("count as a miss", ocr["lines"][-1]["text"])

    def test_no_free_ink_sets_nothing(self):
        from bookcap import ocrfix

        img = self._page([(60, 100, 900), (60, 140, 900)])
        ocr = {
            "width": 1000,
            "height": 700,
            "lines": [self._line(LINE1, 60, 100, 840), self._line(LINE3, 60, 140, 840)],
        }
        self.assertEqual(ocrfix.fill_lost_runs(ocr, [LINE1 + " " + LINE2 + " " + LINE3], img), 0)


if __name__ == "__main__":
    unittest.main()
