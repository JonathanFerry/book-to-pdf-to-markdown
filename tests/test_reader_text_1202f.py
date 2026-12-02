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


class Round2(unittest.TestCase):
    """12-02 night, measuring misreads against the reader's text across the library."""

    def test_more_misreads(self):
        self.assertEqual(ocrfix.reader_word("(ames", "(James", True), "(James")
        self.assertEqual(ocrfix.reader_word("02", "62", True), "62")
        self.assertEqual(ocrfix.reader_word("9.", "19.", True), "19.")
        self.assertEqual(ocrfix.reader_word("talki", "talk.”", True), "talk.”")
        self.assertEqual(ocrfix.reader_word("Tve", "I’ve", True), "I’ve")
        self.assertEqual(ocrfix.reader_word("o", "a", True), "a")              # anchored either side
        self.assertIsNone(ocrfix.reader_word("o", "a"))

    def test_skipped_word_goes_back_in(self):
        ocr = {"lines": [line("the of nations was sealed")]}
        made = ocrfix.correct_from_reader_text(ocr, ["the destiny of nations was sealed"])
        self.assertEqual(made, [{"from": "", "to": "destiny"}])
        self.assertEqual(ocr["lines"][0]["text"], "the destiny of nations was sealed")

    def test_word_split_wrongly(self):
        ocr = {"lines": [line("so when Hater found it")]}
        ocrfix.correct_from_reader_text(ocr, ["so when I later found it"])
        self.assertEqual(ocr["lines"][0]["text"], "so when I later found it")

    def test_misread_inside_a_hyphenated_word(self):
        ocr = {"lines": [line("they were mutu-", 100), line("ally belpful. Then", 140)]}
        ocrfix.correct_from_reader_text(ocr, ["they were mutually helpful. Then"])
        self.assertEqual(ocr["lines"][0]["text"], "they were mutu-")
        self.assertEqual(ocr["lines"][1]["text"], "ally helpful. Then")


class TableTextKept(unittest.TestCase):
    def test_soft_line_in_the_readers_text_stays(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "p.png")
            Image.new("RGB", (1000, 400), "white").save(f)
            ocr = {"width": 1000, "height": 400,
                   "lines": [{"text": "[book text removed]", "box": [100, 100, 600, 30]},
                             {"text": "PASSION ENGINE LABEL", "box": [100, 200, 600, 30]}]}
            with mock.patch.object(ocrfix, "ink_softness", lambda *a: 99):
                moved = ocrfix.separate_figure_text(ocr, ["[book text removed]"], f)
        self.assertEqual(moved, 1)
        self.assertEqual([l["text"] for l in ocr["lines"]], ["[book text removed]"])
