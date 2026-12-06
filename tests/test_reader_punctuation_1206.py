"""12-06 text-layer scorecard (every finished PDF read as Preview copies it, against Apple Books' own page
text): the commonest loss left was punctuation OCR dropped from a word it read right, above all a
sentence's stop or question mark before a closing quote ('Old age is a massacre"', "She can't get
online"). reconcile_lines took such words for the same word and kept OCR's. Now the reader's marks round
a word with the same letters are taken, only ever added (the reader's text drops the stop of a paragraph
carried over to the next page). A table's cells, which OCR lists out of order along a row, are matched
left to right, so each takes its own words (Book 06: "Jan Novak" no longer lost to "6 Michael")."""

import unittest

from bookcap.ocrfix import _rt_other_number, _rt_punctuated, reconcile_lines


def L(t, x=0, y=0, w=800, h=30):
    ws, at = [], x
    for word in t.split():
        ws.append({"text": word, "box": [at, y, 10 * len(word), h]})
        at += 10 * len(word) + 8
    return {"text": t, "box": [x, y, w, h], "words": ws}


class ReaderMarks(unittest.TestCase):
    def test_stop_and_question_mark_added(self):
        self.assertEqual(_rt_punctuated("online", "online."), "online.")
        self.assertEqual(_rt_punctuated('massacre"', "massacre.”"), "massacre.”")
        self.assertEqual(_rt_punctuated('doing"', "doing?”"), "doing?”")

    def test_never_taken_away(self):
        # a carried-over paragraph's last stop, which the reader's text leaves out
        self.assertEqual(_rt_punctuated("word.", "word"), "word.")

    def test_letters_stay_ocrs(self):
        self.assertEqual(_rt_punctuated("SOCIAL", "social."), "SOCIAL.")
        self.assertEqual(_rt_punctuated("event.", "event.79"), "event.")

    def test_broken_word_untouched(self):
        self.assertEqual(_rt_punctuated("prod-", "products."), "prod-")

    def test_guillemet_read_for_a_quote(self):
        self.assertEqual(_rt_punctuated('"And?»', "“And?”"), "\"And?”")

    def test_reconcile_takes_the_stop(self):
        o = {"lines": [L("How can I go on helping us? She", y=0), L("can't get online", y=40),
                       L("Then I'd wait for her to call", y=80)]}
        reconcile_lines(o, ["How can I go on [book text removed] for her to call"])
        self.assertEqual(o["lines"][1]["words"][-1]["text"], "online.")
        self.assertEqual(len(o["lines"][1]["words"]), 3)

    def test_reconcile_question_before_quote(self):
        o = {"lines": [L('minute. Jesus, how are', y=0), L('you doing" Jesus would say', y=40)]}
        reconcile_lines(o, ["[book text removed] say"])
        self.assertEqual(o["lines"][1]["words"][1]["text"], "doing?”")


class TableRows(unittest.TestCase):
    def test_cells_matched_left_to_right(self):
        # one row of a roster, OCR listing its cells date, position, number, name; the name misread
        o = {"lines": [L("Feb. 10, 1987", x=729, y=111, w=150), L("Defense", x=1064, y=112, w=90),
                       L("5", x=156, y=114, w=12), L("Jakub Kinell", x=300, y=113, w=120),
                       L("Feb. 17, 1989", x=729, y=161, w=150), L("Forward", x=1064, y=161, w=90),
                       L("Michael Frolik", x=301, y=164, w=140), L("6", x=157, y=165, w=12)]}
        reconcile_lines(o, ["5", "Jan Novak", "[book text removed]",
                            "Feb. 17, 1989", "Forward"])
        texts = [l["text"] for l in o["lines"]]
        self.assertIn("Jan Novak", texts)
        self.assertIn("Michael Frolik", texts)
        self.assertEqual(texts.count("Michael Frolik"), 1)

    def test_line_order_on_the_page_kept(self):
        o = {"lines": [L("Feb. 10, 1987", x=729, y=111, w=150), L("5", x=156, y=114, w=12)]}
        reconcile_lines(o, ["5", "Feb. 10, 1987"])
        self.assertEqual([l["text"] for l in o["lines"]], ["Feb. 10, 1987", "5"])


class NumbersKept(unittest.TestCase):
    def test_other_number_is_a_slip(self):
        self.assertTrue(_rt_other_number("26", "27"))
        self.assertTrue(_rt_other_number("84.7", "86.3"))
        self.assertFalse(_rt_other_number("1987", "1987."))
        self.assertFalse(_rt_other_number("L", "8"))

    def test_rank_not_moved_to_the_row_above(self):
        o = {"lines": [L("28 80.4 Germany", y=0), L("29 Moses Taylor 79.3", y=40)]}
        reconcile_lines(o, ["29 80.4 Germany 30 Moses Taylor 79.3"])
        self.assertEqual(o["lines"][0]["words"][0]["text"], "28")


if __name__ == "__main__":
    unittest.main()
