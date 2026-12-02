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


class ReconcileLines(unittest.TestCase):
    """12-02 night: each line set to the reader's words for it, prose measured at about 0.01% wrong."""

    def test_garbled_quotes_line(self):
        ocr = {"lines": [line("the words were", 100), line('"considerat!," "appreciat ," and kind', 140),
                         line("said the report", 180)]}
        F = ocrfix
        F.correct_from_reader_text(ocr, ["the words were “considerate,” “appreciate,” and kind said the report"])
        F.reconcile_lines(ocr, ["the words were “considerate,” “appreciate,” and kind said the report"])
        self.assertEqual(ocr["lines"][1]["text"], "“considerate,” “appreciate,” and kind")

    def test_page_start_word(self):
        ocr = {"lines": [line("Thiked [book text removed] the pass", 100), line("and the sun dropped", 140)]}
        rt = ["[book text removed] the pass and the sun dropped"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][0]["text"], "[book text removed] the pass")

    def test_neighbouring_lines_words_stay_put(self):
        ocr = {"lines": [line("• High Output Management, by Andrew Grove", 100),
                         line("• [book text removed], by Tedlow", 140)]}
        rt = ["• [book text removed] , by Richard S. Tedlow"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertTrue(ocr["lines"][1]["text"].startswith("• Andy Grove"))
        self.assertNotIn("High Output", ocr["lines"][1]["text"])

    def test_hyphen_break_kept_and_note_number_left_off(self):
        ocr = {"lines": [line("we found the spread-", 100), line("sheet. and more text here", 140)]}
        rt = ["we found the spreadsheet.26 and more text here"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][0]["text"], "we found the spread-")
        self.assertNotIn("26", ocr["lines"][1]["text"])

    def test_spaced_ellipsis_not_added(self):
        ocr = {"lines": [line("[book text removed] in", 100), line("the praying life now", 140)]}
        rt = ["[book text removed] in the praying life now"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][1]["text"], "the praying life now")


class WordsStayInPlace(unittest.TestCase):
    """12-02 night rebuild: Book 04 and Book 02 failed PDF checks after line correction."""

    def test_spaced_word_is_split_into_its_own_boxes(self):
        ln = {"text": "x", "box": [100, 100, 400, 30], "words": [{"text": "I later", "box": [100, 100, 70, 30]}]}
        ocrfix.split_spaced_words(ln)
        self.assertEqual([w["text"] for w in ln["words"]], ["I", "later"])
        self.assertLess(ln["words"][0]["box"][2], ln["words"][1]["box"][2])

    def test_reader_word_that_does_not_fit_is_not_put_in_the_box(self):
        ocr = {"lines": [line("see the site http://www.theologyweb.com/cam", 100), line("pus/showthread and more words", 140)]}
        rt = ["see the site [book text removed]=4321 and more words"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][0]["words"][-1]["text"], "http://www.theologyweb.com/cam")

    def test_text_that_says_something_else_does_not_overwrite_the_words(self):
        ln = line("[book text removed]", 140)
        ln["text"] = "[book text removed]"         # a slip of an earlier step, same word count
        ocr = {"lines": [ln]}
        ocrfix.correct_from_reader_text(ocr, ["[book text removed]"])
        self.assertEqual(ocr["lines"][0]["text"], "[book text removed]")
