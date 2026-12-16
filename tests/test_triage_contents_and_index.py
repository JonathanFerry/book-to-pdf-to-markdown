"""Fixes from the 12-02 triage of flagged books: contents entries open the page a heading opens (not a page
that mentions it), letter-spaced and spelled-out chapter openers, OCR look-alike letters, epigraphs listed
in a contents page, indexes that cite sections, notes taken for an index, and note links the checker took
for wrong ones."""

import unittest

import pikepdf

from bookcap import pdfbuild
from bookcap.linkaudit import audit


def page(*lines, links=(), widths=None, W=850):
    o = {
        "width": W,
        "height": 1100,
        "lines": [{"text": t, "box": [100, 100 + 40 * i, (widths or {}).get(t, 300), 30]} for i, t in enumerate(lines)],
    }
    return {
        "image": "/nonexistent.png",
        "dpi": 100,
        "ocr": o,
        "links": [{"text": t, "url": "", "box": [100, 100 + 40 * lines.index(t), 300, 30]} for t in links],
    }


def placed(pages):
    pdf = pikepdf.new()
    for _ in pages:
        pdf.add_blank_page(page_size=(612, 792))
    rep = pdfbuild.add_links(pdf, pages)
    return {(e["page"], e["text"]): e["target"] for e in rep["placed"]}


class ContentsTargets(unittest.TestCase):
    def test_opener_beats_a_page_that_mentions_the_title_first(self):
        toc = (
            "Contents",
            "Introduction",
            "PART I: WALKING THROUGH THE HARBORLAND",
            "CHAPTER 1 Outgrow the Habits",
            "CHAPTER 2 Question the Shoulds",
            "CHAPTER 3 Practice Gardening",
            "Acknowledgments",
        )
        overview = page(
            "These sections follow a slow widening of the rooms you notice around the house",
            "1. OUTGROW THE HABITS. We'll sort the cluttered drawers of the harborland and more",
            "This section walks along the docks we visit often",
            "and the lamps that we carry there",
            "Part I. Walking through the Harborland",
            "This section walks along the docks we visit often",
            widths={
                "These sections follow a slow widening of the rooms you notice around the house": 700,
                "1. OUTGROW THE HABITS. We'll sort the cluttered drawers of the harborland and more": 700,
                "This section walks along the docks we visit often": 700,
                "and the lamps that we carry there": 700,
            },
        )
        pages = [
            page(*toc, links=toc[1:]),
            page("Introduction", "body"),
            overview,
            page("PART I", "WALKING THROUGH THE HARBORLAND"),
            page("CHAPTER 1", "OUTGROW THE HABITS", "body"),
            page("CHAPTER 2", "QUESTION THE SHOULDS", "body"),
            page("CHAPTER 3", "PRACTICE GARDENING", "body"),
            page("Acknowledgments", "thanks"),
        ]
        got = placed(pages)
        self.assertEqual(got[(1, "PART I: WALKING THROUGH THE HARBORLAND")], 4)
        self.assertEqual(got[(1, "CHAPTER 1 Outgrow the Habits")], 5)

    def test_letter_spaced_and_spelled_out_openers(self):
        names = ["One", "Two", "Three", "Four", "Five", "Six"]
        titles = ["Westmoor", "Kettlebay", "Pinecross", "Oakhollow", "Marble Point", "Gravel Flats"]
        toc = ("Contents", *[f"Chapter {n}: {t}" for n, t in zip(names, titles, strict=False)], "Epilogue")
        openers = [
            page(f"CHAPTER{n.upper()}" if k % 2 else f"CHAPTER {n.upper()}", t.upper(), "body")
            for k, (n, t) in enumerate(zip(names, titles, strict=False))
        ]
        pages = [page(*toc, links=toc[1:]), *openers, page("Epilogue", "body")]
        got = placed(pages)
        for k, (n, t) in enumerate(zip(names, titles, strict=False)):
            self.assertEqual(got[(1, f"Chapter {n}: {t}")], k + 2)

    def test_ocr_lookalike_letters_match(self):
        self.assertEqual(pdfbuild._norm_words("Pairıng"), "pairing")
        self.assertEqual(pdfbuild._norm_words("Désiré Lacombé"), "desire lacombe")
        self.assertEqual(pdfbuild._norm_words("CHAPTERSEVEN"), "chapter seven")
        self.assertEqual(pdfbuild._norm_words("chapters six"), "chapters six")

    def test_a_chapters_epigraph_listed_in_the_contents_opens_the_chapter(self):
        toc = (
            "Contents",
            "Introduction",
            "ONE",
            "The Lantern Rule",
            '"For every lamp that burns shall be fed oil"',
            "TWO",
            "The Ledger",
            "THREE",
            "The Harbor",
        )
        pages = [
            page(*toc, links=toc[1:]),
            page("INTRODUCTION", "body"),
            page("ONE", "The Lantern Rule", '"For every lamp that burns shall be fed oil"'),
            page("more text", '"For every lamp that burns shall be fed oil"', "body"),
            page("TWO", "The Ledger", "body"),
            page("THREE", "The Harbor", "body"),
        ]
        got = placed(pages)
        self.assertEqual(got[(1, '"For every lamp that burns shall be fed oil"')], got[(1, "The Lantern Rule")])


class IndexPages(unittest.TestCase):
    def test_an_index_that_cites_sections_is_an_index_without_page_links(self):
        lines = [
            "habits and, 20.1, 21.1, 21.2",
            "balance, itr. 1, 3.1, 10.1",
            "Calloway, Rena, 5.1",
            "working on, fm1.1, 5.1",
            "limbic system of, 5.1, 7.1, 17.1",
            "zen, 14.1, 14.2",
            "yoga, fm1.1, 17.1",
        ]
        p = page(*lines, W=1482)
        self.assertEqual(pdfbuild.index_pages([p]), {0})
        self.assertTrue(pdfbuild.section_index(p))

    def test_notes_ending_in_page_numbers_are_not_an_index(self):
        lines = [f'Author {k}, "A study." Psychological Bulletin, 1{k}0, 1205-1259.' for k in range(8)]
        p = page(*lines, widths={t: 1100 for t in lines}, W=1482)
        self.assertEqual(pdfbuild.index_pages([p]), set())


class AuditNotes(unittest.TestCase):
    def test_a_note_link_whose_note_links_back_passes(self):
        pages = [
            {"ocr": {"lines": [{"text": t} for t in ls]}}
            for ls in (
                ["Contents"],
                ["the cart rolled on two hundred yards."],
                ["more text"],
                ["1 Yards in the old ledgers ..."],
            )
        ]
        placed = [{"page": 2, "text": "yards.'", "target": 4}, {"page": 4, "text": "1", "target": 2}]
        self.assertEqual(audit(placed, pages)["problems"], [])


if __name__ == "__main__":
    unittest.main()
