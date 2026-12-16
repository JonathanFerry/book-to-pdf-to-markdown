"""Second round of 12-02 triage fixes: a contents entry whose first letter OCR dropped, a chapter opener
OCR broke into pieces, a diagram's labels that repeat the contents entries, a sentence-case figure caption
with its dot lost, and notes paired chapter by chapter."""

import unittest

import pikepdf

from bookcap import pdfbuild


def page(*lines, links=(), figure=()):
    o = {
        "width": 850,
        "height": 1100,
        "lines": [{"text": t, "box": [100, 100 + 40 * i, 300, 30]} for i, t in enumerate(lines)],
        "figure_lines": [{"text": t, "box": [400, 300 + 40 * i, 120, 30]} for i, t in enumerate(figure)],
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


class ContentsEntries(unittest.TestCase):
    def test_entry_missing_its_first_letter(self):
        toc = (
            "Contents",
            "Chapter 1: Fragility",
            "Chapter 2: Reasoning",
            "Conclusion",
            "Acknowledgments,",
            "ppendix 1: How to Practise",
            "Appendix 2: The Harbour Charter",
        )
        pages = [
            page(*toc, links=toc[1:]),
            page("CHAPTER 1", "FRAGILITY", "body"),
            page("CHAPTER 2", "REASONING", "body"),
            page("CONCLUSION", "body"),
            page("ACKNOWLEDGMENTS", "thanks"),
            page("APPENDIX 1", "How to Practise", "steps"),
            page("APPENDIX 2", "The Harbour Charter", "text"),
        ]
        got = placed(pages)
        self.assertEqual(got[(1, "Acknowledgments,")], 5)
        self.assertEqual(got[(1, "ppendix 1: How to Practise")], 6)

    def test_opener_broken_into_pieces(self):
        names = ["One", "Two", "Three", "Four", "Five"]
        titles = ["Carthage", "Fairbanks", "Annandale", "Chesapeake Beach", "Detrital Wash"]
        toc = ("Contents", *[f"Chapter {n}: {t}" for n, t in zip(names, titles, strict=False)], "Epilogue")
        openers = [page(f"CHAPTER {n.upper()}", t.upper(), "body") for n, t in zip(names, titles, strict=False)]
        # "CHAPTER FOUR" read as "TER FOUR" over "CHAP", above the title
        openers[3] = page("TER FOUR", "CHAP", "CHESAPEAKE BEACH", "body")
        pages = [page(*toc, links=toc[1:]), *openers, page("Epilogue", "body")]
        got = placed(pages)
        self.assertEqual(got[(1, "Chapter Four: Chesapeake Beach")], 5)

    def test_heading_in_text_beats_a_diagram_label(self):
        cats = ["Home", "Friends", "Doubts/Worries", "Progress", "Safety", "Posture"]
        toc = ("Contents", "The six areas", *cats)
        diagram = page("The six areas", "intro", "more intro", "body", figure=[c.upper() for c in cats])
        sections = [page("text of the section before", "more of it", "and more", c.upper(), "body") for c in cats]
        pages = [page(*toc, links=toc[1:]), diagram, *sections]
        got = placed(pages)
        for k, c in enumerate(cats):
            self.assertEqual(got[(1, c)], k + 3, c)


class SentenceCaseCaption(unittest.TestCase):
    def test_caption_with_lost_dot(self):
        pages = [
            page("Figure 7.1 The egg after fertilisation"),
            page("Figure 72 A summary of the outcomes"),
            page("Figure 4.2 is an example of the form"),
        ]
        caps = pdfbuild.caption_pages(pages)
        self.assertEqual(caps[("figure", "72")][0], 1)
        self.assertNotIn(("figure", "4.2"), caps)
        pending = [[5, [100, 100, 120, 30], "Figure 7.2,", None, "Figure 7.2,"]]
        pdfbuild.label_targets(pending, caps)
        self.assertEqual(pending[0][3][:2], ("page", 1))


class NotesByChapter(unittest.TestCase):
    def test_missed_reference_and_missed_restart(self):
        # chapter 1 on pages 0-1, chapter 2 on pages 2-3, notes on page 4. OCR missed chapter 1's
        # reference 2, and its notes 3-4 and chapter 2's notes 1-2, so the numbering never restarts.
        lines = ["Chapter 1", "1. a", "2. b", "Chapter 2", "3. c", "4. d"]
        pages = [page("body"), page("body"), page("body"), page("body"), page(*lines)]
        notes = [
            {"page": 4, "line": 1, "n": 1},
            {"page": 4, "line": 2, "n": 2},
            {"page": 4, "line": 4, "n": 3},
            {"page": 4, "line": 5, "n": 4},
        ]
        refs = [
            {"page": 0, "line": 0, "n": 1},
            {"page": 1, "line": 0, "n": 3},
            {"page": 1, "line": 1, "n": 4},
            {"page": 2, "line": 0, "n": 1},
            {"page": 2, "line": 1, "n": 2},
            {"page": 3, "line": 0, "n": 3},
            {"page": 3, "line": 1, "n": 4},
        ]
        pairs = pdfbuild.pair_notes_by_chapter(notes, refs, pages, {1: 0, 2: 2})
        self.assertEqual(pairs[0], 0)  # chapter 1 note 1
        self.assertNotIn(1, pairs)  # chapter 1 note 2: its reference was missed
        self.assertEqual(pairs[2], 5)  # chapter 2 note 3: on chapter 2's page, not chapter 1's
        self.assertEqual(pairs[3], 6)

    def test_no_chapter_headings_pairs_as_before(self):
        pages = [page("body"), page("1. a", "2. b")]
        notes = [{"page": 1, "line": 0, "n": 1}, {"page": 1, "line": 1, "n": 2}]
        refs = [{"page": 0, "line": 0, "n": 1}, {"page": 0, "line": 1, "n": 2}]
        self.assertEqual(
            pdfbuild.pair_notes_by_chapter(notes, refs, pages, {1: 0, 2: 0}), pdfbuild.pair_notes(notes, refs)
        )


if __name__ == "__main__":
    unittest.main()


class CheckerMidPageHeading(unittest.TestCase):
    def test_section_heading_mid_page_passes(self):
        from bookcap.linkaudit import audit

        toc = ("Contents", "You", "Others", "Fear/Worries", "Achievement", "Security")
        pages = [
            page(*toc, links=toc[1:]),
            page(*[f"text of the section before, line {i}" for i in range(12)], "FEARS/WORRIES", "body"),
            page("unrelated text here", "more of it", "and more", "nothing to see"),
        ]
        good = [{"page": 1, "text": t, "target": 3} for t in toc[1:] if t != "Fear/Worries"]
        ok = audit(good + [{"page": 1, "text": "Fear/Worries", "target": 2}], pages)["problems"]
        self.assertFalse([p for p in ok if "Fear" in p])
        wrong = audit(good + [{"page": 1, "text": "Fear/Worries", "target": 3}], pages)["problems"]
        wrong = [p for p in wrong if "Fear" in p]
        self.assertTrue(wrong)
