"""12-03: words the reader's text has and OCR skipped go into a line only if they fit on it. A table row is
one line of the reader's text but separate cells to OCR; its other cells were pushed into the narrow cell
that holds the last number ("Fenwick 4.38 11.27 0.69" in a 64 px box)."""

import unittest

from bookcap import ocrfix
from tests.test_review_fixes import L

BODY = "the quick brown fox jumps over the lazy dog again and again"


class InsertFit(unittest.TestCase):
    def test_skipped_word_goes_into_a_body_line(self):
        ocr = {"lines": [L("the of our time is here", 100, 100, 690), L(BODY, 100, 140, 1800)]}
        ocrfix.correct_from_reader_text(ocr, ["the destiny of our time is here " + BODY])
        self.assertIn("destiny", " ".join(w["text"] for w in ocr["lines"][0]["words"]))

    def test_table_row_is_not_pushed_into_a_cell(self):
        ocr = {
            "lines": [
                L(BODY, 100, 50, 1800),
                L("Lindqvist", 100, 100, 160),
                L("0.69", 900, 140, 64),
                L("0.16", 900, 180, 64),
                L(BODY, 100, 240, 1800),
            ]
        }
        ocrfix.correct_from_reader_text(
            ocr, [BODY, "Lindqvist", "Fenwick 4.38 11.27 0.69", "Oberly 7.15 5.82 0.16", BODY]
        )
        self.assertEqual([w["text"] for w in ocr["lines"][2]["words"]], ["0.69"])


if __name__ == "__main__":
    unittest.main()
