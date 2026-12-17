"""Structure from a contents page without page numbers (bookcap/structure_text.py). Invented pages only."""

import random
import unittest

from bookcap import structure as S, structure_text as T

PROSE = (
    "The lantern keeper counted the ships each evening and wrote their names in a narrow book that "
    "nobody else was allowed to read, not even the harbour master himself."
)


def rows(lines, top=200, gap=80):
    """Rows (text, [x, y, w, h]) for one page, top to bottom."""
    return [(t, [140.0, float(top + i * gap), 900.0, 36.0]) for i, t in enumerate(lines)]


WORDS = PROSE.lower().replace(",", "").replace(".", "").split()


def body(n=6, k=[0]):  # noqa: B006  (k counts calls on purpose)
    """Prose lines, different on every call (no two pages begin alike)."""
    out = []
    for _j in range(n):
        k[0] += 1
        r = random.Random(k[0])
        out.append(" ".join(r.choice(WORDS) for _ in range(13)))
    return out


def page(i, lines, **kw):
    return {"index": i, "printed": None, "rows": rows(lines, **kw)}


def book(contents, openers, n=40, contents_page=3, extra=None):
    """A book: a contents page at `contents_page`, prose everywhere else, and opener lines at the top of
    the pages given in `openers` {page: [title lines]}."""
    pages = []
    for i in range(1, n + 1):
        if i == contents_page:
            pages.append(page(i, ["Contents"] + contents))
        elif i in openers:
            pages.append(page(i, openers[i] + body()))
        elif extra and i in extra:
            pages.append(page(i, extra[i]))
        else:
            pages.append(page(i, body()))
    return pages


def status(res):
    return {e["contents_title"]: (e["status"], e["pdf_page"]) for e in res["entries"]}


class TestNormalize(unittest.TestCase):
    def test_case_quotes_numbers_and_labels(self):
        self.assertEqual(T.norm("CHAPTER ONE: The “Real” Start"), T.norm('Chapter 1 — The "Real" Start'))
        self.assertEqual(T.norm("Part IV"), "part 4")
        self.assertEqual(T.norm("RULE TI"), "rule 2")  # OCR'd roman numeral after a label word
        self.assertEqual(T.norm("Épilogue"), "epilogue")
        self.assertTrue(T.is_label("Chapter 7"))
        self.assertTrue(T.is_label("Twelve"))
        self.assertFalse(T.is_label("Chapter 7: Tides"))
        self.assertEqual(T.split_label("Chapter Three: Tides and Moons"), ("chapter 3", "tides and moons"))

    def test_variants(self):
        forms = [v for v, _, _ in T.variants(["Foreword by Ada Quill"])]
        self.assertIn("foreword", forms)
        forms = [v for v, _, _ in T.variants(["Chapter 2"])]
        self.assertIn("2", forms)  # a bare label may open as its number
        forms = [v for v, _, _ in T.variants(["Chapter I Chapter II"])]
        self.assertNotIn("chapter 2", forms)  # two labels are never one entry


class TestMatch(unittest.TestCase):
    def test_resolves_titles_in_order_with_evidence(self):
        pages = book(
            [
                "Cover",
                "Title Page",
                "Introduction",
                "1. The Salt Road",
                "2. Lanterns",
                "3. A Harbour in Winter",
                "Acknowledgments",
            ],
            {
                5: ["Introduction"],
                9: ["1", "The Salt Road"],
                17: ["CHAPTER TWO", "LANTERNS"],
                26: ["3", "A Harbour in", "Winter"],
                38: ["Acknowledgments"],
            },
        )
        res = T.match_contents(pages)
        self.assertEqual(res["contents_pages"], [3])
        st = status(res)
        self.assertEqual(st["Introduction"], ("resolved", 5))
        self.assertEqual(st["1. The Salt Road"], ("resolved", 9))
        self.assertEqual(st["2. Lanterns"], ("resolved", 17))
        self.assertEqual(st["3. A Harbour in Winter"], ("resolved", 26))
        self.assertEqual(st["Cover"][0], "skipped_navigation")
        self.assertFalse(any(e["blocking"] for e in res["entries"]))
        ev = next(e for e in res["entries"] if e["contents_title"] == "3. A Harbour in Winter")["evidence"]
        self.assertEqual((ev["first_line"], ev["last_line"]), (0, 2))
        self.assertTrue(ev["top"])

    def test_wrapped_contents_line_is_joined(self):
        pages = book(
            ["1. The Long Argument About", "the Weather", "2. Lanterns"],
            {8: ["1", "The Long Argument About the Weather"], 20: ["2", "Lanterns"]},
        )
        st = status(T.match_contents(pages))
        self.assertEqual(st["1. The Long Argument About the Weather"], ("resolved", 8))

    def test_title_also_used_as_a_later_heading_is_placed_by_order(self):
        # 'Tides' is a chapter and later a section heading inside chapter 3: the order decides
        pages = book(
            ["1. Tides", "2. Lanterns", "3. Winter"],
            {6: ["1", "Tides"], 15: ["2", "Lanterns"], 22: ["3", "Winter"], 30: ["Tides"]},
        )
        st = status(T.match_contents(pages))
        self.assertEqual(st["1. Tides"], ("resolved", 6))

    def test_two_possible_openers_stay_ambiguous(self):
        pages = book(
            ["Prologue", "Lanterns", "Epilogue"],
            {6: ["Prologue"], 12: ["Lanterns"], 18: ["Lanterns"], 30: ["Epilogue"]},
        )
        res = T.match_contents(pages)
        st = status(res)
        self.assertEqual(st["Lanterns"], ("ambiguous", None))
        self.assertTrue(next(e for e in res["entries"] if e["contents_title"] == "Lanterns")["blocking"])

    def test_missing_opener_is_not_resolved(self):
        res = T.match_contents(book(["Prologue", "The Lost Chapter", "Epilogue"], {6: ["Prologue"], 30: ["Epilogue"]}))
        e = next(e for e in res["entries"] if e["contents_title"] == "The Lost Chapter")
        self.assertEqual((e["status"], e["blocking"]), ("none", True))

    def test_opener_out_of_order_is_rejected(self):
        res = T.match_contents(
            book(
                ["1. Tides", "2. Lanterns", "3. Winter"],
                {6: ["1", "Tides"], 4: ["2", "Lanterns"], 22: ["3", "Winter"]},
                contents_page=2,
            )
        )
        self.assertEqual(status(res)["2. Lanterns"][0], "out_of_order")

    def test_title_lower_on_a_page_is_not_an_opener(self):
        pages = book(
            ["1. Tides", "2. Lanterns"],
            {6: ["1", "Tides"], 20: ["2", "Lanterns"]},
            extra={12: [PROSE[:70], PROSE[70:140], "Lanterns"] + body()},
        )
        self.assertEqual(status(T.match_contents(pages))["2. Lanterns"], ("resolved", 20))

    def test_chapter_end_summary_does_not_compete_with_the_opener(self):
        pages = book(
            ["Chapter 1 - Tides and Moons", "Chapter 2 - Lanterns at Dusk"],
            {
                6: ["Chapter 1", "Tides and Moons"],
                14: ["Chapter Summary", "Tides and Moons"],
                16: ["Chapter 2", "Lanterns at Dusk"],
            },
        )
        self.assertEqual(status(T.match_contents(pages))["Chapter 1 - Tides and Moons"], ("resolved", 6))

    def test_running_head_counts_once(self):
        openers = {6: ["Tides"], 20: ["Lanterns"]}
        extra = {i: ["Tides"] + body() for i in range(7, 12)}
        st = status(T.match_contents(book(["Tides", "Lanterns"], openers, extra=extra)))
        self.assertEqual(st["Tides"], ("resolved", 6))

    def test_subtitle_on_the_same_opener_joins_its_chapter(self):
        pages = book(
            ["1 Good Harbours", "Why ships come home", "2 Lanterns", "How light travels"],
            {6: ["1", "Good Harbours", "Why ships come home"], 20: ["2", "Lanterns", "How light travels"]},
        )
        res = T.match_contents(pages)
        self.assertFalse(any(e["blocking"] for e in res["entries"]))
        div = S.from_contents_titles(res, pages)
        self.assertTrue(div["ok"], div["problems"])
        self.assertEqual([d["pdf_page"] for d in div["divisions"] if d["kind"] != "front_matter"], [6, 20])

    def test_taglines_between_numbered_chapters_do_not_block(self):
        pages = book(
            ["1 Good Harbours", "A story told by the keeper.", "2 Lanterns", "Another story."],
            {6: ["1", "Good Harbours"], 20: ["2", "Lanterns"]},
        )
        res = T.match_contents(pages)
        tag = next(e for e in res["entries"] if e["contents_title"] == "A story told by the keeper.")
        self.assertEqual(tag["status"], "none")
        self.assertFalse(tag["blocking"])
        self.assertIn("description", tag["note"])

    def test_part_page_without_text_does_not_block(self):
        res = T.match_contents(
            book(["Part One: Sea", "1. Tides", "2. Lanterns"], {6: ["1", "Tides"], 20: ["2", "Lanterns"]})
        )
        part = next(e for e in res["entries"] if e["contents_title"] == "Part One: Sea")
        self.assertEqual((part["status"], part["blocking"]), ("none", False))

    def test_contents_at_the_back_of_the_book(self):
        n = 40
        pages = book(
            ["1. Tides", "2. Lanterns", "3. Winter"],
            {4: ["1", "Tides"], 12: ["2", "Lanterns"], 25: ["3", "Winter"]},
            n=n,
            contents_page=39,
        )
        self.assertEqual(status(T.match_contents(pages))["3. Winter"], ("resolved", 25))

    def test_navigation_page_naming_the_contents_is_not_the_contents(self):
        pages = book(
            ["1. Tides", "2. Lanterns"],
            {6: ["1", "Tides"], 20: ["2", "Lanterns"]},
            extra={2: ["Begin Reading", "Table of Contents", "Copyright Page"]},
        )
        self.assertEqual(T.match_contents(pages)["contents_pages"], [3])

    def test_continuation_page_needs_found_entries(self):
        # page 4 continues the list (its entries open later); page 5 is a dedication, not contents
        pages = book(
            ["1. Tides", "2. Lanterns"],
            {8: ["1", "Tides"], 14: ["2", "Lanterns"], 22: ["3", "Winter"], 30: ["Notes"]},
            extra={4: ["3. Winter", "Notes"], 5: ["For the keeper", "who counted ships"]},
        )
        res = T.match_contents(pages)
        self.assertEqual(res["contents_pages"], [3, 4])
        self.assertEqual(status(res)["Notes"], ("resolved", 30))

    def test_no_contents_page(self):
        self.assertIsNone(T.match_contents(book([], {}, contents_page=0)))


class TestStructureIntegration(unittest.TestCase):
    def test_unresolved_entry_makes_structure_not_ok(self):
        pages = book(
            ["Prologue", "Lanterns", "Epilogue"],
            {6: ["Prologue"], 12: ["Lanterns"], 18: ["Lanterns"], 30: ["Epilogue"]},
        )
        res = S.from_contents_titles(T.match_contents(pages), pages)
        self.assertFalse(res["ok"])
        self.assertTrue(any("Lanterns" in p and "more than one page" in p for p in res["problems"]))
        self.assertEqual(res["method"], "contents_titles")

    def test_resolved_structure_records_evidence(self):
        pages = book(
            ["Introduction", "1. Tides", "2. Lanterns"], {5: ["Introduction"], 9: ["1", "Tides"], 20: ["2", "Lanterns"]}
        )
        res = S.from_contents_titles(T.match_contents(pages), pages)
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(res["divisions"][0]["title"], "Front matter")
        d = next(d for d in res["divisions"] if d["pdf_page"] == 9)
        self.assertEqual(d["title"], "Chapter 1: Tides")
        self.assertEqual(d["confirmation"], "confirmed_by_opener_title")
        self.assertEqual(d["evidence"]["contents_page"], 3)
        self.assertEqual(d["evidence"]["matched"], "1 tides")

    def test_dot_leaders_and_page_numbers_are_not_part_of_the_title(self):
        """A short contents page (fewer than 3 entries, so not read as a numbered one) printing dot leaders: the
        titles kept '. . . 1' before (in structure.json, the Markdown and the library file)."""
        pages = book(
            ["One The Mill . . . 1", "Two The Marsh .... 6"], {6: ["One", "The Mill"], 20: ["Two", "The Marsh"]}
        )
        res = S.from_contents_titles(T.match_contents(pages), pages)
        self.assertTrue(res["ok"], res["problems"])
        titles = [d["title"] for d in res["divisions"] if d["pdf_page"] in (6, 20)]
        self.assertEqual(titles, ["One The Mill", "Two The Marsh"])
        self.assertEqual(res["divisions"][1]["contents_title"], "One The Mill . . . 1")  # the evidence stays as printed

    def test_without_leader(self):
        self.assertEqual(T.without_leader("The Mill . . . 1"), "The Mill")
        self.assertEqual(T.without_leader("Notes …… xii"), "Notes")
        self.assertEqual(T.without_leader("Catch 22"), "Catch 22")  # no leader: the number may be the title's
        self.assertEqual(T.without_leader(". . . 4"), ". . . 4")


if __name__ == "__main__":
    unittest.main()
