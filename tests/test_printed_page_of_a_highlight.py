"""A captured screen can start part way through a printed page, and Apple Books saves the exact printed page with newer
highlights (contrib/library/pageref.py, contrib/library/build_library.py, contrib/highlights/print_pages.py)."""

import importlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "contrib" / "library"))
sys.path.insert(0, str(REPO / "contrib" / "highlights"))
import print_pages  # noqa: E402
from pageref import continued_labels, holds, resolve  # noqa: E402

LONG = "The lanterns by the river were lit before the first boats came in, and nobody on the quay said a word. " * 2


def screens(*labels, tops=None):
    return [{"page": i, "label": x, "paras": (tops or {}).get(i, []) + [LONG]} for i, x in enumerate(labels, 1)]


def labels(*given, tops=None, titles=None):
    return list(continued_labels(screens(*given, tops=tops), titles or {}).values())


class ContinuedLabels(unittest.TestCase):
    def test_a_screen_that_starts_within_a_page_names_that_page_too(self):
        self.assertEqual(labels("1-2", "3", "4-5"), ["1-2", "2-3", "3-5"])

    def test_a_page_already_named_is_not_named_twice(self):
        self.assertEqual(labels("8-9", "9", "9"), ["8-9", "9", "9"])

    def test_a_section_title_on_top_starts_a_page(self):
        tops, titles = {2: ["CHAPTER 2", "The Quay"]}, {2: ["Chapter 2: The Quay"]}
        self.assertEqual(labels("1-2", "3", "4", tops=tops, titles=titles), ["1-2", "3", "3-4"])

    def test_a_section_title_further_down_does_not(self):
        pages = screens("1-2", "3")
        pages[1]["paras"] = [LONG, "The Quay", LONG]
        self.assertEqual(continued_labels(pages, {2: ["The Quay"]})[2], "2-3")

    def test_a_blank_page_between_is_covered_and_a_jump_is_left_alone(self):
        self.assertEqual(labels("1-2", "4", "9"), ["1-2", "2-4", "9"])

    def test_roman_pages_and_the_change_to_arabic(self):
        self.assertEqual(labels("ix-x", "xi", "1-2"), ["ix-x", "x-xi", "1-2"])

    def test_after_a_screen_without_a_number_nothing_is_known(self):
        self.assertEqual(labels("1-2", "", "4"), ["1-2", "", "4"])

    def test_a_book_with_one_printed_page_per_screen_is_left_alone(self):
        self.assertEqual(labels("1", "2", "3"), ["1", "2", "3"])

    def test_a_title_that_is_a_picture_starts_a_page_where_a_sentence_does(self):
        pages = screens("1-2", "3", "4")
        titles = {2: ["The Quay"], 3: ["The Harbour"]}
        self.assertEqual(continued_labels(pages, titles), {1: "1-2", 2: "3", 3: "4"})
        pages[1]["paras"] = ["and went on along the wall."]
        self.assertEqual(continued_labels(pages, titles)[2], "2-3")

    def test_labels_of_chapter_and_page_leave_the_book_alone(self):
        self.assertEqual(labels("3-1", "3-2", "3-3"), ["3-1", "3-2", "3-3"])

    def test_one_odd_label_does_not_stop_the_rest(self):
        many = [f"{n}-{n + 1}" for n in range(1, 60, 2)]
        got = labels("cover", *many, "64-63", "65", "66")
        self.assertEqual(got[:3] + got[-3:], ["cover", "1-2", "2-4", "64-63", "65", "65-66"])
        self.assertEqual(labels("ix-x", "xi-2", "3", "4"), ["ix-x", "x-2", "2-3", "3-4"])

    def test_a_page_is_found_although_one_label_is_misread(self):
        book = {n: f"{n}-{n + 1}" for n in range(1, 40)} | {40: "299-297"}
        self.assertEqual(resolve("5", book), [4, 5])

    def test_holds(self):
        self.assertTrue(holds("41-42", "41"))
        self.assertTrue(holds("x-xi", "xi"))
        self.assertFalse(holds("41-42", "43"))
        self.assertFalse(holds("x-xi", "10"))
        self.assertFalse(holds("", "10"))


class SetPrinted(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = Path(tmp.name)
        (ws / "books").mkdir()
        (ws / "library.toml").write_text(f'cache = "{ws}/cache"\nowner = "Tester"\n', encoding="utf-8")
        old = os.environ.get("BOOKCAP_HOME")
        os.environ["BOOKCAP_HOME"] = str(ws)

        def restore():
            os.environ.pop("BOOKCAP_HOME") if old is None else os.environ.update(BOOKCAP_HOME=old)
            for m in ("settings", "build_library"):
                sys.modules.pop(m, None)

        self.addCleanup(restore)
        for m in ("settings", "build_library"):
            sys.modules.pop(m, None)
        self.bl = importlib.import_module("build_library")

    @staticmethod
    def hl(text, page=1):
        return {"kind": "text", "chapter": "", "text": text, "page": page}

    def test_the_saved_page_is_cited(self):
        h = [self.hl("The lanterns by the river")]
        saved = [{"text": "The lanterns, by the river.", "page": "41"}]
        self.assertEqual(self.bl.set_printed(h, saved, {1: "41-42"}), 1)
        self.assertIn("- (p. 41) The lanterns", self.bl.highlights_section(h, {1: "41-42"}))

    def test_without_a_saved_page_both_are_named(self):
        h = [self.hl("The lanterns by the river")]
        self.assertEqual(self.bl.set_printed(h, [], {1: "41-42"}), 0)
        self.assertIn("- (p. 41-42) The lanterns", self.bl.highlights_section(h, {1: "41-42"}))

    def test_the_same_words_on_two_pages_take_the_one_that_fits(self):
        h = [self.hl("Lanterns"), self.hl("Lanterns", 2)]
        saved = [{"text": "Lanterns", "page": "41"}, {"text": "Lanterns", "page": "43"}]
        self.bl.set_printed(h, saved, {1: "41-42", 2: "43"})
        self.assertEqual([x["printed"] for x in h], ["41", "43"])
        h = [self.hl("Lanterns")]
        self.bl.set_printed(h, saved, {1: "41-43"})  # either: say neither
        self.assertNotIn("printed", h[0])

    def test_another_editions_numbers_are_not_used(self):
        names = ["alpha", "bravo", "charlie", "delta"]
        h = [self.hl(n) for n in names]
        saved = [{"text": n, "page": p} for n, p in zip(names, ("41", "60", "61", "62"), strict=True)]
        self.assertEqual(self.bl.set_printed(h, saved, {1: "41-42"}), 0)

    def test_the_file_is_optional(self):
        self.assertEqual(self.bl.printed_pages("The Glass Orchard.md"), [])


class PrintPages(unittest.TestCase):
    def test_pages_are_listed_by_note(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.execute(
            "create table ZAEANNOTATION (Z_PK integer primary key, ZANNOTATIONASSETID, ZANNOTATIONSELECTEDTEXT, "
            "ZFUTUREPROOFING1, ZANNOTATIONTYPE, ZANNOTATIONDELETED)"
        )
        rows = [("A", "Lanterns", "41", 2, 0), ("A", "River", None, 2, 0), ("A", "Gone", "42", 2, 1)]
        rows += [("A", "A bookmark", "43", 1, 0), ("B", "Quay", "xi", 2, 0), ("C", "Not a note", "9", 2, 0)]
        con.executemany(
            "insert into ZAEANNOTATION (ZANNOTATIONASSETID, ZANNOTATIONSELECTEDTEXT, ZFUTUREPROOFING1, "
            "ZANNOTATIONTYPE, ZANNOTATIONDELETED) values (?,?,?,?,?)",
            rows,
        )
        files = [{"file": "a.md", "asset_id": "A"}, {"file": "b.md", "asset_id": "B"}, {"file": "typed.md"}]
        self.assertEqual(
            print_pages.collect(con, files),
            {"a.md": [{"text": "Lanterns", "page": "41"}], "b.md": [{"text": "Quay", "page": "xi"}]},
        )
        json.dumps(print_pages.collect(con, files))


if __name__ == "__main__":
    unittest.main()
