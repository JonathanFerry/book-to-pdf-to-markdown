"""Photo books: where unnumbered photos (title and contents pages, chapter openers, unread folios) go, what
their flag says, and that pages with different printed numbers are never merged as duplicates. The page
candidates are invented dicts; no image is read."""

import unittest
from unittest import mock

from bookcap import native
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
    def dups(self, nums, texts, margin_reader=None):
        c = [{"image": f"i{k}", "printed_num": n, "blur": 10.0 - k} for k, n in enumerate(nums)]
        ocr = {x["image"]: {} for x in c}
        with mock.patch.object(photos.analysis, "page_text_key", side_effect=lambda _o, pa: pa):
            return photos.find_duplicates(c, ocr, texts, margin_reader)

    FORM = "name date signature of the applicant witness address and the office stamp " * 4

    def test_alike_pages_with_different_printed_numbers_are_both_kept(self):
        self.assertEqual(self.dups([10, 11], [self.FORM, self.FORM]), [])

    def test_a_reshot_page_is_still_dropped(self):
        self.assertEqual(self.dups([10, 10], [self.FORM, self.FORM]), [(0, 1)])
        self.assertEqual(self.dups([10, None], [self.FORM, self.FORM]), [(0, 1)])

    def test_alike_pages_with_one_number_unread_are_told_apart_by_a_margin_re_read(self):
        """Two alike pages (a form) where the first OCR pass missed one page's number: a magnified re-read of
        that page's margins finding another number keeps both; finding the same number, or none, still merges."""
        asked = []

        def reader(numbers):
            return lambda cand: asked.append(cand["image"]) or numbers

        self.assertEqual(self.dups([10, None], [self.FORM, self.FORM], reader({11})), [])
        self.assertEqual(asked, ["i1"])  # only the page whose number was not read
        self.assertEqual(self.dups([None, 11], [self.FORM, self.FORM], reader({10})), [])
        self.assertEqual(self.dups([10, None], [self.FORM, self.FORM], reader({10})), [(0, 1)])
        self.assertEqual(self.dups([10, None], [self.FORM, self.FORM], reader(set())), [(0, 1)])
        asked.clear()
        self.assertEqual(self.dups([None, None], [self.FORM, self.FORM], reader({3})), [(0, 1)])
        self.assertEqual(self.dups([10, 10], [self.FORM, self.FORM], reader({3})), [(0, 1)])
        self.assertEqual(asked, [])  # (both or neither read: the margins are not read again)


class OrderFile(unittest.TestCase):
    """An order file's names that match no photo, and photos it leaves out, are flagged; one that names none
    of the photos is refused."""

    def order(self, entries):
        c = [
            {"photo": f"IMG_{k}.jpg", "image": f"i{k}", "half": None, "exif_time": None, "filename_rank": k}
            for k in range(1, 5)
        ]
        pa = mock.Mock(printed=None, printed_num=None, printed_kind=None)
        with (
            mock.patch.object(photos.analysis, "analyze_page", return_value=pa),
            mock.patch.object(photos.analysis, "filter_to_folio_class"),
        ):
            inf = photos.infer_order(c, {x["image"]: {} for x in c}, entries)
        return [c[i]["photo"] for i in inf["order"]], [
            f["detail"] for f in inf["flags"] if f["kind"] == "order_file_mismatch"
        ]

    def test_complete_order_file_has_no_flag(self):
        order, flags = self.order(["IMG_4.jpg", "IMG_3.jpg", "IMG_2.jpg", "IMG_1.jpg"])
        self.assertEqual(order, ["IMG_4.jpg", "IMG_3.jpg", "IMG_2.jpg", "IMG_1.jpg"])
        self.assertEqual(flags, [])

    def test_misspelt_and_missing_names_are_flagged(self):
        order, flags = self.order(["IMG_2.jpg", "IMG_9999.jpg", "IMG_1.jpg"])
        self.assertEqual(order, ["IMG_2.jpg", "IMG_1.jpg", "IMG_3.jpg", "IMG_4.jpg"])  # unchanged: unlisted at the end
        self.assertEqual(
            flags,
            [
                "the order file names 1 photo(s) that are not in the folder (ignored): IMG_9999.jpg",
                "2 photo(s) are not in the order file and were put at the end: IMG_3.jpg, IMG_4.jpg",
            ],
        )

    def test_an_order_file_naming_no_photo_is_refused(self):
        from bookcap.util import BookcapError

        with self.assertRaises(BookcapError) as cm:
            self.order(["img_1.jpeg", "img_2.jpeg"])
        self.assertIn(
            "the order file names none of the 4 photos (first entries: img_1.jpeg, img_2.jpeg)", str(cm.exception)
        )

    def test_a_deleted_order_file_is_named(self):
        import tempfile
        from pathlib import Path

        from bookcap.util import BookcapError

        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "order.txt"
            f.write_text("IMG_2.jpg\n\n IMG_1.jpg \n")
            self.assertEqual(photos.read_order_file(f), ["IMG_2.jpg", "IMG_1.jpg"])
            f.unlink()
            with self.assertRaises(BookcapError) as cm:
                photos.read_order_file(f)
            self.assertIn(f"order file not found: {f}", str(cm.exception))

    def test_spread_halves_count_as_listed(self):
        unknown, unlisted = photos.order_file_mismatch(
            ["IMG_1.jpg#left", "IMG_1.jpg#right", "IMG_2.jpg"],
            [("IMG_1.jpg", "left"), ("IMG_1.jpg", "right"), ("IMG_2.jpg", None)],
        )
        self.assertEqual((unknown, unlisted), ([], []))


@unittest.skipUnless(native.is_macos(), "needs macOS Vision")
class MarginNumbers(unittest.TestCase):
    def test_a_standalone_folio_is_read_and_a_running_head_number_is_not(self):
        import tempfile
        from pathlib import Path

        from bookcap import ocrfix
        from tests.helpers import text_page, wrap

        lines = wrap("The orchard road wound past the mill where the ferryman kept his ledgers of grain. " * 6)
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "page.png"
            text_page(lines, number="17", header="Chapter 3 The Ferryman").save(img)
            self.assertEqual(ocrfix.margin_numbers(img, native.ensure_built()), {17})
            text_page(lines, header="Chapter 3 The Ferryman").save(img)
            self.assertEqual(ocrfix.margin_numbers(img, native.ensure_built()), set())


if __name__ == "__main__":
    unittest.main()
