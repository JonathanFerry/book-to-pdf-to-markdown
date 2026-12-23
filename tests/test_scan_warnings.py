"""Scans the converter can't read in order, or can't cite right, are sent to a person. Invented words."""

import unittest

from bookcap import analysis, ocrfix, validate
from tests.test_dense_columns import STEP, drawn, left, line, nudged, page, right, wide_page


def kinds(ocr):
    return [f["kind"] for f in analysis.analyze_page(1, ocr, scan=True).flags]


def flagged(ocr, rule=False):
    with drawn(ocr, rule) as image:
        ocrfix.mark_read_across(ocr, image)
    return "columns_read_across" in kinds(ocr)


class TestReadAcross(unittest.TestCase):
    def test_a_page_whose_lines_all_run_across_the_gutter(self):
        self.assertTrue(flagged(nudged(wide_page(range(16)))))
        self.assertTrue(flagged(nudged(wide_page(range(16))), rule=True))

    def test_lines_left_across_a_gutter_that_was_found(self):
        ocr = wide_page(range(16))
        ocr["gutter"] = 792.0
        self.assertTrue(flagged(ocr))

    def test_columns_that_were_cut_are_fine(self):
        ocr = nudged(wide_page(range(16)))
        with drawn(ocr, False) as image:
            self.assertEqual(ocrfix.split_column_lines(ocr, image), 16)
        self.assertFalse(flagged(ocr))

    def test_columns_the_analysis_finds_itself_are_fine(self):
        ocr = page()
        with drawn(ocr, False) as image:
            self.assertTrue(ocrfix.mark_read_across(ocr, image))
        self.assertNotIn("columns_read_across", kinds(ocr))

    def test_a_paragraph_across_the_top_of_two_columns(self):
        ocr = page()
        top = [line("zorbel quindle fasp morrow tarn wem yavel osk plim", 100, 60 + k * STEP, 1400) for k in range(3)]
        ocr["lines"] = [*top, *ocr["lines"]]
        ocr["gutter"] = 800.0
        self.assertFalse(flagged(ocr))

    def test_one_line_left_whole_in_the_middle_of_the_columns(self):
        """It cuts both columns in two there, so the order is lost."""
        ocr = page()
        ocr["gutter"] = 800.0
        self.assertFalse(flagged(ocr))
        ocr["lines"][16:18] = [line("zorbel quindle fasp morrow tarn wem yavel osk plim", 350, 200 + 8 * STEP, 900)]
        self.assertTrue(flagged(ocr))

    def test_a_heading_across_the_middle_of_the_columns(self):
        ocr = page()
        for ln in ocr["lines"][16:]:
            ln["box"][1] += 3 * STEP
        ocr["gutter"] = 800.0
        ocr["lines"].append(line("ZORBEL OF THE QUINDLE", 500, 200 + 9 * STEP, 600))
        self.assertFalse(flagged(ocr))

    def test_one_column(self):
        lines = [line(f"zorbel{k} quindle fasp morrow tarn", 100, 200 + k * STEP, 690) for k in range(20)]
        self.assertFalse(flagged({"width": 900, "height": 1400, "lines": lines}))

    def test_an_old_mark_goes(self):
        ocr = {"width": 900, "height": 1400, "lines": [left(0), right(0)], "read_across": True}
        self.assertFalse(flagged(ocr))
        self.assertNotIn("read_across", ocr)

    def test_the_flag_stops_the_book(self):
        self.assertIn("columns_read_across", validate.BLOCKING)


def spread(*numbers, width=2000, height=1300, y=1230):
    """An image of two facing pages with the given numbers at its foot (None: OCR didn't read it)."""
    body = [line("zorbel quindle fasp morrow tarn", x, 100 + k * STEP, 800) for k in range(25) for x in (100, 1100)]
    feet = [line(str(n), x, y, 40) for n, x in zip(numbers, (480, 1480), strict=False) if n]
    return {"width": width, "height": height, "lines": body + feet}


def book_flags(ocrs, route="pdf"):
    pages = [(o, analysis.analyze_page(k, o, scan=True)) for k, o in enumerate(ocrs, 1)]
    return [f for f in analysis.analyze_book(pages, route)["flags"] if f["kind"] == "facing_pages"]


class TestFacingPages(unittest.TestCase):
    def test_two_numbers_to_an_image(self):
        flags = book_flags([spread(10, 11), spread(12, None), spread(14, 15)])
        self.assertEqual([f["pages"] for f in flags], [[1, 3]])
        self.assertIn("facing_pages", validate.BLOCKING)

    def test_one_number_to_an_image(self):
        self.assertEqual(book_flags([spread(None, n) for n in (10, 11, 12, 13)]), [])

    def test_a_single_image_or_a_portrait_page_is_chance(self):
        self.assertEqual(book_flags([spread(10, 11), spread(None, 12), spread(None, 13)]), [])
        self.assertEqual(book_flags([spread(n, n + 1, width=2000, height=2600, y=2500) for n in (10, 12, 14)]), [])

    def test_numbers_that_do_not_follow_each_other(self):
        self.assertEqual(book_flags([spread(10, 40), spread(11, 41), spread(12, 42)]), [])

    def test_an_apps_screens_have_their_own_rules(self):
        self.assertEqual(book_flags([spread(10, 11), spread(12, 13)], "capture"), [])


if __name__ == "__main__":
    unittest.main()
