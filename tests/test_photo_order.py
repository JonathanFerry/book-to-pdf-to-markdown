"""Photo books: where unnumbered photos (title and contents pages, chapter openers, unread folios) go, what
their flag says, and that pages with different printed numbers are never merged as duplicates. The page
candidates are invented dicts; no image is read."""

import unittest
from unittest import mock

from bookcap.routes import photos


def cands(spec):
    """'t c 1 2 _ 4' -> candidates in capture order: a number is a read folio, a letter or _ has none."""
    return [
        {"photo": f"IMG_{k:02d}-{tok}", "printed_num": int(tok) if tok.isdigit() else None, "half": None}
        for k, tok in enumerate(spec.split())
    ]


def place(spec, expected=None):
    c = cands(spec)
    order, flags = photos._place_unnumbered(c, list(range(len(c))), expected)
    return [c[i]["photo"].split("-", 1)[1] for i in order], [f["detail"].split(" has ", 1)[1] for f in flags], c


class UnnumberedPhotos(unittest.TestCase):
    def test_front_matter_shot_before_page_1_stays_before_it(self):
        order, flags, _ = place("t c d " + " ".join(map(str, range(1, 22))), (1, 21))
        self.assertEqual(order, ["t", "c", "d"] + [str(n) for n in range(1, 22)])
        self.assertEqual(
            flags,
            ["no readable page number and no missing page number fits it; placed by capture order before page 1"] * 3,
        )

    def test_front_matter_does_not_take_an_unread_folio_later_in_the_book(self):
        order, flags, c = place("t c d " + " ".join("_" if n == 9 else str(n) for n in range(1, 22)), (1, 21))
        self.assertEqual(order[:4], ["t", "c", "d", "1"])
        self.assertEqual(order[11:13], ["_", "10"])  # the photo between 8 and 10 is page 9
        self.assertEqual(c[11]["inferred_printed"], 9)
        self.assertTrue(all("before page 1" in f for f in flags))

    def test_unread_folios_just_before_the_first_read_number_are_filled_from_the_end(self):
        # title, contents, dedication, then pages 1-3 with no readable folio (chapter opener), then 4 on
        order, flags, c = place("t c d o p q 4 5 6 7 8", (1, 8))
        self.assertEqual(order, ["t", "c", "d", "o", "p", "q", "4", "5", "6", "7", "8"])
        self.assertEqual([c[i].get("inferred_printed") for i in range(6)], [None, None, None, 1, 2, 3])
        self.assertEqual(len(flags), 3)
        self.assertTrue(all("placed by capture order before page 1" in f for f in flags))

    def test_a_run_in_the_middle_fills_its_gap_and_keeps_capture_order(self):
        order, flags, c = place("1 2 a b 4 5", (1, 5))
        self.assertEqual(order, ["1", "2", "a", "b", "4", "5"])  # a is page 3; b (a plate) follows it
        self.assertEqual(c[2]["inferred_printed"], 3)
        self.assertEqual(
            flags, ["no readable page number and no missing page number fits it; placed by capture order after page 3"]
        )

    def test_pages_after_the_last_number(self):
        order, flags, c = place("1 2 3 a b", (1, 4))
        self.assertEqual(order, ["1", "2", "3", "a", "b"])
        self.assertEqual(c[3]["inferred_printed"], 4)
        self.assertEqual(
            flags, ["no readable page number and no missing page number fits it; placed by capture order after page 4"]
        )

    def test_numbered_book_without_gaps_is_unchanged(self):
        order, flags, _ = place("1 2 3 4 5")
        self.assertEqual((order, flags), (["1", "2", "3", "4", "5"], []))

    def test_photo_between_out_of_sequence_neighbours_takes_the_nearest_gap(self):
        order, flags, c = place("1 5 a 3 4 6", (1, 6))
        self.assertEqual(c[2]["inferred_printed"], 2)
        self.assertEqual(order, ["1", "a", "3", "4", "5", "6"])
        self.assertEqual(flags, ["no readable page number; placed at missing page 2"])

    def test_spread_halves_stay_together_out_of_sequence(self):
        c = [
            {"photo": "IMG_1", "printed_num": 2, "half": None},
            {"photo": "IMG_2", "printed_num": None, "half": "left"},
            {"photo": "IMG_2", "printed_num": None, "half": "right"},
            {"photo": "IMG_3", "printed_num": 1, "half": None},
            {"photo": "IMG_4", "printed_num": 5, "half": None},
        ]
        photos._place_unnumbered(c, list(range(len(c))), (1, 5))
        self.assertEqual((c[1]["inferred_printed"], c[2]["inferred_printed"]), (3, 4))


class Duplicates(unittest.TestCase):
    def dups(self, nums, texts):
        c = [{"image": f"i{k}", "printed_num": n, "blur": 10.0 - k} for k, n in enumerate(nums)]
        ocr = {x["image"]: {} for x in c}
        with mock.patch.object(photos.analysis, "page_text_key", side_effect=lambda _o, pa: pa):
            return photos.find_duplicates(c, ocr, texts)

    FORM = "name date signature of the applicant witness address and the office stamp " * 4

    def test_alike_pages_with_different_printed_numbers_are_both_kept(self):
        self.assertEqual(self.dups([10, 11], [self.FORM, self.FORM]), [])

    def test_a_reshot_page_is_still_dropped(self):
        self.assertEqual(self.dups([10, 10], [self.FORM, self.FORM]), [(0, 1)])
        self.assertEqual(self.dups([10, None], [self.FORM, self.FORM]), [(0, 1)])


if __name__ == "__main__":
    unittest.main()
