"""Links carried into a captured book's PDF: address-shaped text becomes a web/email link, a
contents entry links to the page with the matching heading, anything else is left unlinked."""

import tempfile
import unittest
from pathlib import Path

import pikepdf
from PIL import Image

from bookcap import pdfbuild


def ocr(*lines):
    return {
        "width": 850,
        "height": 1100,
        "lines": [{"text": t, "box": [100, 100 + 40 * i, 300, 30]} for i, t in enumerate(lines)],
    }


class Links(unittest.TestCase):
    def test_targets(self):
        lines = [{"contents", "sit quietly", "wonder"}, {"sit quietly", "body text"}, {"wonder", "more"}]
        T = pdfbuild.link_target
        self.assertEqual(T("http://www.Example.com", "", 0, lines), ("uri", "http://www.Example.com"))
        self.assertEqual(T("www.example.com", "", 0, lines), ("uri", "http://www.example.com"))
        self.assertEqual(T("tai@example.com", "", 0, lines), ("uri", "mailto:tai@example.com"))
        self.assertEqual(T("Wonder", "", 0, lines), ("page", 2))
        self.assertEqual(T("Sit Quietly", "", 0, lines), ("page", 1))
        self.assertIsNone(T("Tell a friend about this book", "", 0, lines))

    def test_annotations_written(self):
        with tempfile.TemporaryDirectory() as d:
            imgs = []
            for i in range(3):
                f = Path(d, f"p{i}.png")
                Image.new("RGB", (850, 1100), "white").save(f)
                imgs.append(f)
            pages = [
                {
                    "image": imgs[0],
                    "dpi": 100,
                    "ocr": ocr("Contents", "Chapter Two", "Tell a friend", "http://example.com/more"),
                    "links": [
                        {"text": "Chapter Two", "url": "", "box": [100, 140, 300, 30]},
                        {"text": "Tell a friend", "url": "", "box": [100, 180, 300, 30]},
                        {"text": "http://example.com", "url": "", "box": [260, 222, 300, 30]},
                    ],
                },  # offset sideways
                {"image": imgs[1], "dpi": 100, "ocr": ocr("Chapter One")},
                {"image": imgs[2], "dpi": 100, "ocr": ocr("Chapter Two")},
            ]
            out = Path(d, "o.pdf")
            rep = pdfbuild.build_searchable_pdf(out, pages, "T", "A")
            lk = rep["links"]
            self.assertEqual(
                (lk["web"], lk["internal"], lk["unresolved"], lk["unplaced"]), (1, 1, ["Tell a friend"], [])
            )
            # the reader cut the address short; the OCR line completes it
            self.assertIn(
                {
                    "page": 1,
                    "text": "http://example.com",
                    "target": "http://example.com/more",
                    "meaning": "http://example.com/more",
                },
                lk["placed"],
            )
            self.assertEqual(pdfbuild.verify_links(out, lk), [])
            with pikepdf.open(out) as pdf:
                annots = pdf.pages[0].obj.Annots
                self.assertEqual(len(annots), 2)
                dest = [a for a in annots if "/Dest" in a][0].Dest
                self.assertEqual(dest[0].objgen, pdf.pages[2].obj.objgen)
                rect = [float(v) for v in annots[0].Rect]
                self.assertAlmostEqual(rect[0], (100 - 2) * 0.72, places=1)  # snapped to the OCR word box
                self.assertAlmostEqual(rect[3], 792 - (140 - 2) * 0.72, places=1)


def words_line(y, *ws, h=30):
    x, words = 100, []
    for t in ws:
        hh = h if not t.startswith("^") else 14  # ^ marks a small (superscript) word
        t = t.lstrip("^")
        words.append({"text": t, "box": [x, y, 20 * len(t), hh]})
        x += 20 * len(t) + 10
    return {"text": " ".join(w["text"] for w in words), "box": [100, y, x - 110, h], "words": words}


class Notes(unittest.TestCase):
    def test_references_found_in_order(self):
        pages = [
            {
                "lines": [
                    words_line(100, "Version", "2.0", "shipped"),
                    words_line(140, "says", "it", "all.1", "Then"),
                    words_line(180, "three", "years", "later", "^2"),
                ]
            },
            {"lines": [words_line(100, "a", "claim.³"), words_line(140, "and", "more.4")]},
        ]
        refs = pdfbuild._ref_candidates([{"ocr": p} for p in pages])
        self.assertEqual([(r["page"], r["n"]) for r in refs], [(0, 1), (0, 2), (1, 3), (1, 4)])
        notes = [{"page": 2, "line": i, "n": n} for i, n in enumerate([1, 2, 3, 4])]
        self.assertEqual(pdfbuild.pair_notes(notes, refs), {0: 0, 1: 1, 2: 2, 3: 3})

    def test_references_from_reader_text_when_ocr_drops_them(self):
        """OCR reads "all." (superscript lost); the reader's text has "all.1": placed after "all."."""
        pages = [
            {
                "ocr": {
                    "lines": [
                        words_line(100, "tally", "fairly", "well", "covers"),
                        words_line(140, "all.", "Consider", "this."),
                    ]
                },
                "page_text": ["The tally fairly well covers all.1 Consider this. Version 2.5 shipped."],
            },
            {
                "ocr": {"lines": [words_line(100, "between", "120,000", "and", "340,000.")]},
                "page_text": ["between 120,000 and 340,000.5 Then"],
            },
        ]
        refs = pdfbuild._ax_ref_candidates(pages)
        self.assertEqual([(r["n"], r["word"]) for r in refs], [(1, "all."), (5, "340,000.")])

    def test_references_after_the_same_words_stay_apart(self):
        pages = [
            {
                "ocr": {
                    "lines": [
                        words_line(100, "which", "I", "am", "quite", "settled."),
                        words_line(140, "you", "I", "am", "quite", "settled."),
                    ]
                },
                "page_text": ["in which I am quite settled.\u20194 Or take with you I am quite settled.\u20195"],
            }
        ]
        refs = pdfbuild._ax_ref_candidates(pages)
        self.assertEqual([(r["n"], r["line"]) for r in refs], [(4, 0), (5, 1)])

    def test_numbering_restarts_each_chapter(self):
        refs = [{"page": 0, "line": 0, "n": 1}, {"page": 0, "line": 1, "n": 2}, {"page": 1, "line": 0, "n": 1}]
        notes = [{"page": 5, "line": 0, "n": 1}, {"page": 5, "line": 1, "n": 2}, {"page": 5, "line": 2, "n": 1}]
        self.assertEqual(pdfbuild.pair_notes(notes, refs), {0: 0, 1: 1, 2: 2})

    def test_missing_reference_is_unmatched_not_guessed(self):
        refs = [{"page": 0, "line": 0, "n": 1}, {"page": 1, "line": 0, "n": 3}]
        notes = [{"page": 5, "line": i, "n": n} for i, n in enumerate([1, 2, 3])]
        self.assertEqual(pdfbuild.pair_notes(notes, refs), {0: 0, 2: 1})

    def test_notes_linked_both_ways_in_pdf(self):
        with tempfile.TemporaryDirectory() as d:
            imgs = []
            for i in range(2):
                f = Path(d, f"p{i}.png")
                Image.new("RGB", (850, 1100), "white").save(f)
                imgs.append(f)
            body = {"width": 850, "height": 1100, "lines": [words_line(100, "says", "it", "all.1", "Then")]}
            notes = {
                "width": 850,
                "height": 1100,
                "lines": [words_line(100, "Notes"), words_line(160, "1.", "Census", "data")],
            }
            pages = [
                {"image": imgs[0], "dpi": 100, "ocr": body},
                {
                    "image": imgs[1],
                    "dpi": 100,
                    "ocr": notes,
                    "links": [{"text": "1", "url": "", "box": [400, 160, 20, 30]}],
                },
            ]
            out = Path(d, "n.pdf")
            rep = pdfbuild.build_searchable_pdf(out, pages, "T", "A")
            self.assertEqual(rep["links"]["notes"], {"found": 1, "linked": 1, "unmatched": []})
            with pikepdf.open(out) as pdf:
                ref = pdf.pages[0].obj.Annots[0]
                back = pdf.pages[1].obj.Annots[0]
                self.assertEqual(ref.Dest[0].objgen, pdf.pages[1].obj.objgen)
                self.assertEqual(back.Dest[0].objgen, pdf.pages[0].obj.objgen)
            self.assertEqual(pdfbuild.verify_links(out, rep["links"]), [])


class PrintLabels(unittest.TestCase):
    def test_pages_beginning_on_each_screen(self):
        from bookcap.textexport import print_label_starts

        self.assertEqual(
            print_label_starts(["5", "7-8", "8", "9-10", None, "11"]),
            [["5"], ["6", "7", "8"], [], ["9", "10"], [], ["11"]],
        )
        self.assertEqual(print_label_starts(["iii", "iv", "iv", "1"]), [["iii"], ["iv"], [], ["1"]])
        # a label that goes backwards (the screen's own number misread as its print label) is dropped
        self.assertEqual(
            print_label_starts(["128-129", "63", "134"]), [["128", "129"], ["130", "131", "132", "133"], ["134"]]
        )
        # unlabelled back-matter screens take the pages skipped between the labels
        self.assertEqual(
            print_label_starts(["200-201", None, None, None, "207"]),
            [["200", "201"], ["202"], ["203"], ["204", "205", "206"], ["207"]],
        )

    def test_literal_pdf_page_labels(self):
        with tempfile.TemporaryDirectory() as d:
            imgs = []
            for i in range(3):
                f = Path(d, f"p{i}.png")
                Image.new("RGB", (85, 110), "white").save(f)
                imgs.append(f)
            out = Path(d, "l.pdf")
            labels = pdfbuild.page_labels_from_print_labels(["7-8", None, "9"])
            pdfbuild.build_searchable_pdf(out, [{"image": f, "dpi": 10} for f in imgs], "T", "A", page_labels=labels)
            with pikepdf.open(out) as pdf:
                self.assertEqual([str(pikepdf.Page(p).label) for p in pdf.pages], ["7\u20138", "8", "9"])


if __name__ == "__main__":
    unittest.main()


class Index(unittest.TestCase):
    def idx_page(self):
        lines = (
            [("Index", None)]
            + [(f"term{k}, {10 + k}, {20 + k}–{22 + k}", None) for k in range(7)]
            + [("zeal, 999", None)]
        )
        out = []
        for i, (t, _) in enumerate(lines):
            x, words = 100, []
            for wtxt in t.split(" "):
                words.append({"text": wtxt, "box": [x, 100 + 40 * i, 20 * len(wtxt), 30]})
                x += 20 * len(wtxt) + 10
            out.append({"text": t, "box": [100, 100 + 40 * i, x - 110, 30], "words": words})
        return {"width": 850, "height": 1100, "lines": out}

    def test_detection(self):
        notes = {"lines": [{"text": f"{k}. Smith, Book Title (Publisher, 2004), 12."} for k in range(1, 10)]}
        pages = [{"ocr": self.idx_page()}, {"ocr": notes}]
        self.assertEqual(pdfbuild.index_pages(pages), {0})

    def test_numbers_link_to_the_screens_where_pages_begin(self):
        labels = ["9-12", "13-17", "18-22", "23-26", "27-30"]  # five screens of print pages 9-30
        where = pdfbuild.print_page_screens(labels)
        links = pdfbuild.index_links({"ocr": self.idx_page()}, where)
        got = {(ln["text"], ln["target"]) for ln in links}
        self.assertIn(("10", 0), got)  # term0, 10
        self.assertIn(("20", 2), got)  # 20-22: first end
        self.assertIn(("22", 2), got)  # second end
        self.assertIn(("27", 4), got)  # term6, ..., 26-28 -> 28 on screen 4
        self.assertIn(("999", None), got)  # beyond the book: not linked

    def test_index_pages_build_links_not_notes(self):
        with tempfile.TemporaryDirectory() as d:
            imgs = []
            for i in range(3):
                f = Path(d, f"p{i}.png")
                Image.new("RGB", (850, 1100), "white").save(f)
                imgs.append(f)
            pages = [
                {"image": imgs[0], "dpi": 100, "ocr": ocr("Chapter text"), "print_label": "9-20"},
                {"image": imgs[1], "dpi": 100, "ocr": ocr("More text"), "print_label": "21-30"},
                {
                    "image": imgs[2],
                    "dpi": 100,
                    "ocr": self.idx_page(),
                    "print_label": "31",
                    "links": [{"text": "10", "url": "", "box": [300, 140, 40, 30]}],
                },
            ]
            out = Path(d, "i.pdf")
            rep = pdfbuild.build_searchable_pdf(out, pages, "T", "A")
            lk = rep["links"]
            self.assertEqual(lk["notes"]["found"], 0)
            self.assertEqual(lk["index"]["pages"], 1)
            self.assertEqual(lk["index"]["unlinked_numbers"], 1)  # 999
            self.assertTrue(all(e["target"] in (1, 2) for e in lk["placed"] if e["page"] == 3))
            self.assertEqual(pdfbuild.verify_links(out, lk), [])
