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
        r = book(first, ALL)
        self.assertEqual(r["status"], "verified", r)
        self.assertEqual(r["problems"], [])
        self.assertIn("printed numbers read on 10 page(s), 1–10", r["evidence"])
        self.assertIn("page count matches printed pages 1–10 (10)", r["evidence"])

    def test_a_number_filled_in_by_count_is_not_proof(self):
        """The count is right whether photo 1005 is page 3 or a picture beside a page 3 nobody photographed."""
        r = book({}, {i: n for i, n in ALL.items() if i != 5})
        self.assertEqual(r["status"], "heuristic", r)
        self.assertIn("page count matches printed pages 1–10 (10)", r["evidence"])
        self.assertEqual(len(r["problems"]), 1)
        self.assertIn(
            "1 photo(s) show no page number and were placed by count (page 3: IMG_1005.jpg)", r["problems"][0]
        )

    def test_front_pages_before_the_first_number_are_not_counted_as_page_one(self):
        """Cover and title page photographed, page 1 forgotten: the title page lands on number 1."""
        r = book({}, {i: i - 1 for i in range(3, 12)}, photos=11)
        self.assertEqual(r["status"], "heuristic", r)
        self.assertIn("(page 1: IMG_1002.jpg)", r["problems"][0])

    def test_a_photo_too_many(self):
        r = book({}, {i: i for i in range(1, 13)}, expected=(1, 12))
        self.assertEqual(r["status"], "verified")
        r = book({}, {i: min(i, 12) for i in range(1, 14)}, expected=(1, 12), photos=13)
        self.assertEqual(r["status"], "failed")
        self.assertIn("1 page(s) more than printed pages 1–12", r["problems"][0])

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
