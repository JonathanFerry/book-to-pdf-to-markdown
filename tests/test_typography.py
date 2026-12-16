"""12-03: OCR reads an em dash as a hyphen; the reader's text has the printed dash and the PDF's text takes
it where the words otherwise match. Quotes stay straight, so Preview's search finds what a keyboard types."""

import unittest

from bookcap import ocrfix
from tests.test_review_fixes import L


class Typography(unittest.TestCase):
    def test_dashes_from_the_reader_quotes_stay_straight(self):
        ocr = {
            "lines": [
                L("\"Tim is here. I've gone", 100, 100, 600),
                L('style to a new level-listen to him!"', 100, 140, 700),
                L("-ALBERT POPE, specialist", 100, 180, 600),
            ]
        }
        n = ocrfix.reader_typography(
            ocr, ["“Tim is here. I’ve gone style to a new level—listen to him!”", "—ALBERT POPE, specialist"]
        )
        self.assertEqual(n, 2)
        self.assertEqual(ocr["lines"][0]["text"], "\"Tim is here. I've gone")
        self.assertEqual([w["text"] for w in ocr["lines"][1]["words"]][-3:], ["level—listen", "to", 'him!"'])
        self.assertEqual(ocr["lines"][2]["text"], "—ALBERT POPE, specialist")

    def test_other_differences_are_left_alone(self):
        ocr = {"lines": [L("a quick-brown fox", 100, 100, 600)]}
        self.assertEqual(ocrfix.reader_typography(ocr, ["a quick—brown dog"]), 1)
        self.assertEqual(ocr["lines"][0]["text"], "a quick—brown fox")
        ocr = {"lines": [L("well -- done", 100, 100, 600)]}
        self.assertEqual(ocrfix.reader_typography(ocr, ["well—done"]), 0)


if __name__ == "__main__":
    unittest.main()
