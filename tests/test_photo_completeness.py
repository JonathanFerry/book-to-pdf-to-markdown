"""Photo completeness counts the page numbers the OCR stage read (analysis.json), which recovers folio lines the
first OCR pass at acquire missed. Before, a complete photo set whose small folios the first pass mostly missed
was reported as "5 page(s) missing" while its own evidence line counted the later numbers. The page index and
analysis are invented dicts; no image is read."""

import unittest
from types import SimpleNamespace

from bookcap import validate


def book(read_first_pass, read_by_ocr_stage, expected=(1, 10), photos=12):
    """`photos` photos: front pages, then the printed pages. read_*: page index -> number read."""
    pages = [
        {
            "index": i,
            "printed": str(read_first_pass[i]) if i in read_first_pass else None,
            "inferred_printed": None,
            "source_ref": {"photo": f"IMG_{1000 + i}.jpg", "half": None},
        }
        for i in range(1, photos + 1)
    ]
    ana = {
        "book": {"printed_sequence": {"gaps": [], "repeats": 0, "backwards": 0}},
        "pages": [
            {
                "page": i,
                "printed_kind": "arabic" if i in read_by_ocr_stage else None,
                "printed_num": read_by_ocr_stage.get(i),
            }
            for i in range(1, photos + 1)
        ],
    }
    opts = {"expected_printed_range": list(expected)} if expected else {}
    pl = SimpleNamespace(
        book=SimpleNamespace(m={"options": opts}), pages_index=lambda: {"route": "photos", "pages": pages}
    )
    return validate.photo_completeness(pl, ana)


ALL = {i: i - 2 for i in range(3, 13)}  # every folio, pages 3-12 = printed 1-10


class PhotoCompleteness(unittest.TestCase):
    def test_complete_set_with_folios_the_first_pass_missed(self):
        first = {i: ALL[i] for i in (3, 6, 7, 8, 12)}  # the first pass read 5 of 10
        later = {i: n for i, n in ALL.items() if i != 5}  # the OCR stage read 9 (printed 3 still unread)
        r = book(first, later)
        self.assertEqual(r["status"], "verified", r)
        self.assertEqual(r["problems"], [])
        self.assertIn("printed numbers read on 9 page(s), 1–10", r["evidence"])
        self.assertIn("1 unnumbered page(s) placed into gaps of the sequence (inferred, not read)", r["evidence"])
        self.assertIn("page count matches printed pages 1–10 (10)", r["evidence"])

    def test_a_missing_page_is_still_caught(self):
        later = {i: i - 2 for i in range(3, 9)} | {9: 8, 10: 9, 11: 10}  # 11 photos: printed 7's is not there
        r = book({}, later, photos=11)
        self.assertEqual(r["status"], "failed", r)
        self.assertEqual(r["problems"], ["1 page(s) missing: 9 photographed pages for printed pages 1–10 (10)"])

    def test_unchanged_when_both_passes_read_every_folio(self):
        r = book(ALL, ALL)
        self.assertEqual(r["status"], "verified")
        self.assertEqual(
            r["evidence"], ["printed numbers read on 10 page(s), 1–10", "page count matches printed pages 1–10 (10)"]
        )

    def test_no_numbers_read_and_no_range(self):
        self.assertEqual(book({}, {})["status"], "heuristic")
        r = book(ALL, ALL, expected=None)
        self.assertEqual(r["status"], "heuristic")
        self.assertIn("ends of the book unproven", r["problems"][0])


if __name__ == "__main__":
    unittest.main()
