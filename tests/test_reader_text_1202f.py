"""12-02 evening: words OCR misread ("8" read as "L" in Book 10's index) corrected from the reader's own
text of the same screen, which Apple Books captures carry."""

import unittest

from bookcap import ocrfix


def line(text, y=100):
    words = [{"text": w, "box": [100 + 60 * k, y, 50, 30]} for k, w in enumerate(text.split())]
    return {"text": text, "box": [100, y, 600, 30], "words": words}


class ReaderWord(unittest.TestCase):
    def test_takes_the_readers_word_for_a_misread(self):
        self.assertEqual(ocrfix.reader_word("L", "8"), "8")
        self.assertEqual(ocrfix.reader_word("Fabrenheit", "Fahrenheit"), "Fahrenheit")
        self.assertEqual(ocrfix.reader_word("18-80,", "78–80,"), "78–80,")
        self.assertEqual(ocrfix.reader_word("life-Philosophy.", "life—Philosophy."), "life—Philosophy.")
        self.assertEqual(ocrfix.reader_word("It", "“It"), "“It")             # a dropped quote

    def test_leaves_what_ocr_read_right_or_the_page_sets_apart(self):
        self.assertIsNone(ocrfix.reader_word("love.", "love"))                  # never drops a stop
        self.assertIsNone(ocrfix.reader_word("Roy", "6Roy"))                    # a note number glued on
        self.assertIsNone(ocrfix.reader_word("nature.", "nature.3"))
        self.assertIsNone(ocrfix.reader_word("1.", "1.I"))                      # the next word glued on
        self.assertIsNone(ocrfix.reader_word("a", "e"))                         # one letter for another
        self.assertIsNone(ocrfix.reader_word("cat", "elephant"))                # another word altogether
        self.assertIsNone(ocrfix.reader_word("“He", '"He'))               # quote style only


class CorrectFromReaderText(unittest.TestCase):
    def test_index_number_at_the_end_of_the_page(self):
        ocr = {"lines": [line("Young Men and Fire (Maclean), 5", 100), line("Z", 140),
                         line("Zuckerberg, Mark, L", 180), line("ABCDEFGHIIKLMNOPQRSTUVWXYZ", 220)]}
        made = ocrfix.correct_from_reader_text(ocr, ["Y", "Young Men and Fire (Maclean), 5", "Z",
                                                     "Zuckerberg, Mark, 8"])
        self.assertEqual(made, [{"from": "L", "to": "8"}])
        self.assertEqual(ocr["lines"][2]["text"], "Zuckerberg, Mark, 8")
        self.assertEqual(ocr["lines"][2]["words"][2]["box"], [220, 180, 50, 30])     # the box is kept

    def test_only_where_the_text_either_side_matches(self):
        ocr = {"lines": [line("the tound cat sat on the mat")]}
        made = ocrfix.correct_from_reader_text(ocr, ["the found cat sat on the mat"])
        self.assertEqual(made, [{"from": "tound", "to": "found"}])
        ocr = {"lines": [line("completely different words here tound")]}
        self.assertEqual(ocrfix.correct_from_reader_text(ocr, ["nothing in common found"]), [])

    def test_no_reader_text(self):
        self.assertEqual(ocrfix.correct_from_reader_text({"lines": [line("a b c")]}, None), [])


if __name__ == "__main__":
    unittest.main()
