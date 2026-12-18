"""Page names in the library files: written, read back and looked up (contrib/library/pageref.py)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contrib" / "library"))
from pageref import PAGE_RE, is_page, marker, marker_page, printed_range, resolve

LABELS = {1: "", 2: "ix-x", 3: "1-2", 4: "3", 5: "3", 6: "", 7: "4–6"}
PLAIN = {1: "", 2: "", 3: ""}


class PageRef(unittest.TestCase):
    def test_markers_read_back(self):
        for unit in ("PDF", "file page"):
            for page, label in LABELS.items():
                m = PAGE_RE.match(marker(page, label, True, unit) + "\n")
                self.assertEqual(marker_page(m), (page, label))
        self.assertEqual(marker(3, "", False), "[p. 3]")
        self.assertEqual(marker_page(PAGE_RE.match("[p. 3]\n")), (3, ""))

    def test_markers_of_older_files_still_read(self):
        self.assertEqual(marker_page(PAGE_RE.match("[p. 93 · printed 104-105]\n")), (93, "104-105"))

    def test_is_page(self):
        for text in ("105", "p. 105", "xi", "IX-x", "1–2", "PDF93", "pdf 93", "file page 4", "PDF 3–5"):
            self.assertTrue(is_page(text), text)
        for text in ("", "twelve", "1-", "PDF", "a quote"):
            self.assertFalse(is_page(text), text)

    def test_resolve(self):
        cases = {"1": [3], "p. 2": [3], "1-2": [3], "1–2": [3], "3": [4, 5], "5": [7], "x": [2], "IX": [2]}
        cases |= {"PDF 3": [3], "pdf6": [6], "file page 1": [1], "9": [], "PDF 9": [], "v": [], "": [], "¹": []}
        for text, pages in cases.items():
            with self.subTest(text=text):
                self.assertEqual(resolve(text, LABELS), pages)

    def test_resolve_a_range(self):
        cases = {
            "2-3": [3, 4, 5],
            "3–5": [4, 5, 7],
            "pp. 1–6": [3, 4, 5, 7],
            "ix–3": [2, 3, 4, 5],
            "PDF 3–5": [3, 4, 5],
        }
        cases |= {"7-9": [], "5-2": []}
        for text, pages in cases.items():
            with self.subTest(text=text):
                self.assertEqual(resolve(text, LABELS), pages)
        self.assertEqual(resolve("pp. 2–3", PLAIN), [2, 3])

    def test_what_printed_range_writes_is_found(self):
        for first, last in ((3, 7), (2, 4), (4, 5), (3, 3), (6, 6)):
            with self.subTest(pages=(first, last)):
                got = resolve(printed_range(first, last, LABELS), LABELS)
                self.assertLessEqual({p for p in range(first, last + 1) if LABELS[p]}, set(got) | {6})
                self.assertIn(first, got)

    def test_other_labels_are_found_word_for_word(self):
        labels = {1: "cover", 2: "a1", 3: "3-1", 4: "3-12", 5: "4-7", 6: "12a"}
        for text, pages in {"Cover": [1], "p. a1": [2], "3-12": [4], "12a": [6], "5": [], "back": []}.items():
            with self.subTest(text=text):
                self.assertEqual(resolve(text, labels), pages)

    def test_resolve_without_printed_numbers(self):
        for text, pages in {"2": [2], "p. 2": [2], "PDF2": [2], "9": [], "xi": []}.items():
            with self.subTest(text=text):
                self.assertEqual(resolve(text, PLAIN), pages)
        self.assertEqual(resolve("2", {}), [])

    def test_printed_range(self):
        cases = {
            (3, 7): "pp. 1–6",
            (2, 4): "pp. ix–3",
            (4, 5): "p. 3",
            (5, 6): "p. 3",
            (6, 6): "PDF 6",
            (3, 3): "pp. 1–2",
        }
        for (a, b), want in cases.items():
            with self.subTest(pages=(a, b)):
                self.assertEqual(printed_range(a, b, LABELS), want)
        self.assertEqual(printed_range(1, 3, PLAIN), "pp. 1–3")
        self.assertEqual(printed_range(2, 2, {}), "p. 2")


if __name__ == "__main__":
    unittest.main()
