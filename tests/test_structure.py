"""Chapter structure from a printed contents page (bookcap/structure.py). Synthetic pages only."""

import unittest

from bookcap import structure as S


def page(i, printed, lines, top=None):
    return {"index": i, "printed": printed, "lines": lines, "top": top or lines[:6]}


class TestContents(unittest.TestCase):
    def test_parse_dotted_leaders_wrapped_titles_and_roman(self):
        lines = [
            "Contents",
            "Preface ..................... ix",
            "Introduction.......... 1",
            "1 Small Steps: How Habits Start",
            "and Why They Stick ........ 5",
            "2 Big Leaps........ 17",
            "Appendix: The Method ....... 31",
            "Index ...... 40",
        ]
        es = S.parse_contents_lines(lines)
        self.assertEqual([e["printed"] for e in es], ["ix", "1", "5", "17", "31", "40"])
        self.assertEqual(es[2]["raw_title"], "1 Small Steps: How Habits Start and Why They Stick")

    def test_joined_contents_paragraph_is_split(self):
        text = "Introduction.......... 1 1 Small Steps........ 5 2 Big Leaps........ 17 Notes ...... 40"
        self.assertEqual(len(S.parse_contents_lines(S.split_joined_entries(text))), 4)

    def test_canonical_titles(self):
        self.assertEqual(S.canonical_title("3 Rivers and Roads")[0], "Chapter 3: Rivers and Roads")
        self.assertEqual(S.canonical_title("Chapter Two: Leaps")[0], "Chapter Two: Leaps")
        self.assertEqual(S.canonical_title("Acknowledgments")[1], "back")
        self.assertEqual(S.canonical_title("Part II: Practice")[1], "part")

    def _book(self):
        pages = [
            page(1, None, ["Cover"]),
            page(
                2,
                "i",
                ["Contents", "Introduction..... 1", "1 Small Steps..... 3", "2 Big Leaps..... 5", "Notes..... 7"],
            ),
        ]
        pages += [
            page(3, "1", ["Introduction", "Text"]),
            page(4, "2", ["more"]),
            page(5, "3", ["1", "Small Steps", "body"]),
            page(6, "4", ["x"]),
            page(7, "5", ["Chapter title page"]),
            page(8, "6", ["2", "Big Leaps", "body"]),
            page(9, "7", ["Notes", "n"]),
        ]
        return pages

    def test_resolve_confirms_titles_and_finds_neighbour(self):
        pages = self._book()
        cp, es = S.find_contents(pages)
        self.assertEqual(cp, [2])
        divs = S.resolve(es, pages)
        by = {d["title"]: d for d in divs}
        self.assertEqual(by["Chapter 1: Small Steps"]["pdf_page"], 5)
        self.assertEqual(by["Chapter 1: Small Steps"]["confirmation"], "confirmed")
        # printed 5 is a title page; the chapter text starts on the next page
        self.assertEqual(by["Chapter 2: Big Leaps"]["pdf_page"], 8)
        self.assertEqual(by["Chapter 2: Big Leaps"]["confirmation"], "confirmed_neighbour")
        res = S.assemble(divs, len(pages), cp)
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(res["divisions"][0]["title"], "Front matter")

    def test_misread_page_number_is_found_by_title(self):
        pages = self._book()
        es = S.parse_contents_lines(
            ["Introduction..... 1", "1 Small Steps..... 7", "2 Big Leaps..... 5", "Notes..... 7"]
        )
        by = {d["title"]: d for d in S.resolve(es, pages)}
        self.assertEqual(by["Chapter 1: Small Steps"]["pdf_page"], 5)
        self.assertEqual(by["Chapter 1: Small Steps"]["confirmation"], "confirmed_by_title")

    def test_a_title_of_one_chinese_character_has_a_telling_word(self):
        from bookcap import textexport

        for sig in (S.sig, textexport.sig):
            with self.subTest(sig.__module__):
                self.assertEqual(sig("海"), {"海"})
                self.assertEqual(sig("第三章 粮仓"), {"第三", "三章", "粮仓"})
                self.assertEqual(sig("A Sea of Reeds"), {"sea", "reeds"})

    def test_unconfirmed_or_missing_pages_are_problems(self):
        pages = self._book()
        es = S.parse_contents_lines(
            [
                "Introduction..... 1",
                "1 Small Steps..... 3",
                "2 Missing Chapter..... 99",
                "3 Nowhere..... 4",
                "4 Also nowhere..... 6",
            ]
        )
        res = S.assemble(S.resolve(es, pages), len(pages), [2])
        self.assertFalse(res["ok"])
        self.assertTrue(any("not found" in p for p in res["problems"]))
        self.assertTrue(any("confirmed" in p for p in res["problems"]))


if __name__ == "__main__":
    unittest.main()


class TestCaptureHelpers(unittest.TestCase):
    def test_number_column_is_paired_by_height(self):
        lines = [
            ("Contents", [100, 50, 200, 40]),
            ("Introduction.", [100, 100, 150, 20]),
            ("1 Small Steps: How", [90, 140, 300, 20]),
            ("Habits Start..", [100, 170, 250, 20]),
            ("2 Big Leaps", [90, 210, 200, 20]),
            ("... 1", [600, 102, 30, 18]),
            (".. 5", [600, 171, 30, 18]),
            ("17", [600, 211, 30, 18]),
        ]
        es = S.parse_contents_lines(S.pair_number_column(lines))
        self.assertEqual(
            [(e["raw_title"], e["printed"]) for e in es],
            [("Introduction", "1"), ("1 Small Steps: How Habits Start", "5"), ("2 Big Leaps", "17")],
        )

    def test_printed_numbers_inferred_only_where_consistent(self):
        labels = [None, "ii", None, None, None, "4", None, "6", None, None, "12", None]
        out, n = S.infer_printed(labels)
        self.assertEqual(out[2:8], ["1", "2", "3", "4", "5", "6"])  # backwards to 1, and between 4 and 6
        self.assertEqual(out[8:10], [None, None])  # 6 → 12 over 3 pages: a real gap stays
        self.assertEqual(out[1], "ii")
        self.assertEqual(out[11], None)  # no consistent final pair: no extension
        self.assertEqual(n, 4)
        out2, _ = S.infer_printed(["1", "2", None, "4", "5", None, None])
        self.assertEqual(out2[2], "3")
        self.assertEqual(out2[5:], ["6", "7"])  # forwards from a consistent final pair


class DoubtsTest(unittest.TestCase):
    def res(self, divs, n):
        return {"pages": n, "divisions": [{"title": t, "pdf_page": p, "kind": k} for t, p, k in divs]}

    def test_clean_structure_has_no_doubts(self):
        r = self.res(
            [
                ("Front matter", 1, "front_matter"),
                ("Chapter 1: A", 10, "chapter"),
                ("Chapter 2: B", 40, "chapter"),
                ("Notes", 80, "back"),
                ("Index", 95, "back"),
            ],
            110,
        )
        self.assertEqual(S.doubts(r), [])

    def test_contents_read_in_part(self):
        r = self.res(
            [
                ("Chapter 1: A", 10, "chapter"),
                ("Chapter 8: B", 111, "chapter"),
                ("Chapter 9: Keeping the Ledger", 136, "chapter"),
            ],
            366,
        )
        d = S.doubts(r)  # ch. 1 (101 pp.) is under the 30% bar; ch. 9 runs to the end
        self.assertEqual(len(d), 1)
        self.assertIn("spans 231 of 366", d[0])

    def test_labels_paired_wrongly(self):
        for t in ("Chapter Two: Chapter Three Where the Old Road Ends", "QUIET UNDER THE STAIRS CHAPTER"):
            r = self.res([("Chapter 1", 5, "chapter"), (t, 30, "chapter"), ("Notes", 60, "back")], 70)
            self.assertTrue(any("garbled" in d for d in S.doubts(r)), t)
        r = self.res([("Chapter 21: The Gardening Chapter", 5, "chapter"), ("Notes", 30, "back")], 40)
        self.assertEqual(S.doubts(r), [])

    def test_long_index_may_hide_other_material(self):
        r = self.res(
            [("Chapter 1", 5, "chapter"), ("Chapter 2", 60, "chapter"), ("Notes", 160, "back"), ("Index", 200, "back")],
            248,
        )
        self.assertTrue(any("index spans 49" in d for d in S.doubts(r)))
