"""12-02 evening: words OCR misread ("8" read as "L" in an index) corrected from the reader's own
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
        self.assertEqual(ocrfix.reader_word("It", "“It"), "“It")  # a dropped quote

    def test_leaves_what_ocr_read_right_or_the_page_sets_apart(self):
        self.assertIsNone(ocrfix.reader_word("love.", "love"))  # never drops a stop
        self.assertIsNone(ocrfix.reader_word("Roy", "6Roy"))  # a note number glued on
        self.assertIsNone(ocrfix.reader_word("nature.", "nature.3"))
        self.assertIsNone(ocrfix.reader_word("1.", "1.I"))  # the next word glued on
        self.assertIsNone(ocrfix.reader_word("a", "e"))  # one letter for another
        self.assertIsNone(ocrfix.reader_word("cat", "elephant"))  # another word altogether
        self.assertIsNone(ocrfix.reader_word("“He", '"He'))  # quote style only


class CorrectFromReaderText(unittest.TestCase):
    def test_index_number_at_the_end_of_the_page(self):
        ocr = {
            "lines": [
                line("Yellow Rooms at Dusk (Marlow), 5", 100),
                line("Z", 140),
                line("Zander, Peter, L", 180),
                line("ABCDEFGHIIKLMNOPQRSTUVWXYZ", 220),
            ]
        }
        made = ocrfix.correct_from_reader_text(ocr, ["Y", "Yellow Rooms at Dusk (Marlow), 5", "Z", "Zander, Peter, 8"])
        self.assertEqual(made, [{"from": "L", "to": "8"}])
        self.assertEqual(ocr["lines"][2]["text"], "Zander, Peter, 8")
        self.assertEqual(ocr["lines"][2]["words"][2]["box"], [220, 180, 50, 30])  # the box is kept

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
        self.assertEqual(ocrfix.reader_word("o", "a", True), "a")  # anchored either side
        self.assertIsNone(ocrfix.reader_word("o", "a"))

    def test_skipped_word_goes_back_in(self):
        ocr = {"lines": [line("the of shops was absent")]}
        made = ocrfix.correct_from_reader_text(ocr, ["the owner of shops was absent"])
        self.assertEqual(made, [{"from": "", "to": "owner"}])
        self.assertEqual(ocr["lines"][0]["text"], "the owner of shops was absent")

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
            ocr = {
                "width": 1000,
                "height": 400,
                "lines": [
                    {"text": "18 Daniel Corder 6'3\" Mar. 4, 1990", "box": [100, 100, 600, 30]},
                    {"text": "SAMPLE PANEL LABEL", "box": [100, 200, 600, 30]},
                ],
            }
            with mock.patch.object(ocrfix.lines, "ink_softness", lambda *a: 99):
                moved = ocrfix.separate_figure_text(ocr, ["18 Daniel Corder 6’3” Mar. 4, 1990"], f)
        self.assertEqual(moved, 1)
        self.assertEqual([ln["text"] for ln in ocr["lines"]], ["18 Daniel Corder 6'3\" Mar. 4, 1990"])


class ReconcileLines(unittest.TestCase):
    """12-02 night: each line set to the reader's words for it, prose measured at about 0.01% wrong."""

    def test_garbled_quotes_line(self):
        ocr = {
            "lines": [
                line("the words were", 100),
                line('"considerat!," "appreciat ," and kind', 140),
                line("said the report", 180),
            ]
        }
        F = ocrfix
        F.correct_from_reader_text(ocr, ["the words were “considerate,” “appreciate,” and kind said the report"])
        F.reconcile_lines(ocr, ["the words were “considerate,” “appreciate,” and kind said the report"])
        self.assertEqual(ocr["lines"][1]["text"], "“considerate,” “appreciate,” and kind")

    def test_page_start_word(self):
        ocr = {
            "lines": [
                line("Thauled the entire twelve-pound pack up to the ridge", 100),
                line("and the rain started", 140),
            ]
        }
        rt = ["I hauled the entire twelve-pound pack up to the ridge and the rain started"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][0]["text"], "I hauled the entire twelve-pound pack up to the ridge")

    def test_neighbouring_lines_words_stay_put(self):
        ocr = {
            "lines": [
                line("• Quiet Field Notes, by Harold Penn", 100),
                line("• Harold Penn: The Long Years Ahead, by Dorsey", 140),
            ]
        }
        rt = ["• Quiet Field Notes , by Harold J. Penn • Harold Penn: The Long Years Ahead , by Walter T. Dorsey"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertTrue(ocr["lines"][1]["text"].startswith("• Harold Penn"))
        self.assertNotIn("Quiet Field", ocr["lines"][1]["text"])

    def test_hyphen_break_kept_and_note_number_left_off(self):
        ocr = {"lines": [line("we found the spread-", 100), line("sheet. and more text here", 140)]}
        rt = ["we found the spreadsheet.26 and more text here"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][0]["text"], "we found the spread-")
        self.assertNotIn("26", ocr["lines"][1]["text"])

    def test_spaced_ellipsis_not_added(self):
        ocr = {"lines": [line("you start to settle in there... to stay with", 100), line("the quiet work now", 140)]}
        rt = ["you start to settle in there . . . to stay with the quiet work now"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][1]["text"], "the quiet work now")


class WordsStayInPlace(unittest.TestCase):
    """12-02 night rebuild: two books failed PDF checks after line correction."""

    def test_spaced_word_is_split_into_its_own_boxes(self):
        ln = {"text": "x", "box": [100, 100, 400, 30], "words": [{"text": "I later", "box": [100, 100, 70, 30]}]}
        ocrfix.split_spaced_words(ln)
        self.assertEqual([w["text"] for w in ln["words"]], ["I", "later"])
        self.assertLess(ln["words"][0]["box"][2], ln["words"][1]["box"][2])

    def test_reader_word_that_does_not_fit_is_not_put_in_the_box(self):
        ocr = {
            "lines": [
                line("see the site http://www.sampleforum.com/cam", 100),
                line("pus/showthread and more words", 140),
            ]
        }
        rt = ["see the site http://www.sampleforum.com/campus/showthread.php?t=4321 and more words"]
        ocrfix.correct_from_reader_text(ocr, rt)
        ocrfix.reconcile_lines(ocr, rt)
        self.assertEqual(ocr["lines"][0]["words"][-1]["text"], "http://www.sampleforum.com/cam")

    def test_text_that_says_something_else_does_not_overwrite_the_words(self):
        ln = line("the kettle would whistle on the stove", 140)
        ln["text"] = "a note we left behind it"  # a slip of an earlier step, same word count
        ocr = {"lines": [ln]}
        ocrfix.correct_from_reader_text(ocr, ["the kettle would whistle on the stove"])
        self.assertEqual(ocr["lines"][0]["text"], "the kettle would whistle on the stove")
