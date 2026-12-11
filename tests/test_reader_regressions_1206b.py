"""12-06 r13 audit (every reader-text book rebuilt with the reader's punctuation, pages whose letters or
digits changed read one by one): the new rules took too much in a few places. A note number OCR read
after a stop was kept from the reader ("2." / "2.18" refused as another number, "1975-" / "19752"); a
bracket put on a figure's label ("PRONUCLEUS" / "pronucleus)."); the reader's blank-image mark pasted in
("to￼;"); a speaker's label in the margin ("pist:") matched to the body beside it; and the reader's
note numbers run into a note's first word ("45Wikiquote") doubling the one OCR reads in the margin."""

import unittest

from bookcap.ocrfix import (_rows_left_to_right, _rt_benign, _rt_other_number, _rt_punctuated,
                            reconcile_lines)


def L(t, x=0, y=0, w=800, h=30):
    ws, at = [], x
    for word in t.split():
        ws.append({"text": word, "box": [at, y, 10 * len(word), h]})
        at += 10 * len(word) + 8
    return {"text": t, "box": [x, y, w, h], "words": ws}


class NoteNumbers(unittest.TestCase):
    def test_reader_note_number_taken(self):
        self.assertFalse(_rt_other_number("2.", "2.18"))
        self.assertFalse(_rt_other_number("1931.", "1931.8"))
        self.assertFalse(_rt_other_number("1975-", "19752"))

    def test_table_number_still_kept(self):
        self.assertTrue(_rt_other_number("28", "29"))
        self.assertTrue(_rt_other_number("84.7", "86.3"))

    def test_ocr_note_number_kept(self):
        self.assertTrue(_rt_benign("peace.30", "peace."))
        self.assertEqual(_rt_punctuated("peace.30", "peace."), "peace.30")

    def test_margin_note_number_not_doubled(self):
        o = {"lines": [L("45", x=0, y=0, w=20), L("Wikiquote, Tom Harlow, last modified", x=40, y=0)]}
        reconcile_lines(o, ["45Wikiquote, Tom Harlow, last modified"])
        self.assertEqual(o["lines"][1]["words"][0]["text"], "Wikiquote,")

    def test_note_number_without_margin_line_taken(self):
        o = {"lines": [L("La Brevonne 1982, 89.", y=0), L("Hallam 2011.", y=40)]}
        reconcile_lines(o, ["3La Brevonne 1982, 89. Hallam 2011."])
        self.assertEqual(o["lines"][0]["words"][0]["text"], "3La")


class NotTaken(unittest.TestCase):
    def test_no_bracket_on_a_label(self):
        self.assertEqual(_rt_punctuated("PRONUCLEUS", "pronucleus)."), "PRONUCLEUS")

    def test_no_blank_image_mark(self):
        self.assertEqual(_rt_punctuated("to", "to￼;"), "to")
        o = {"lines": [L('little owns nothing to -; he is weary."', y=0)]}
        reconcile_lines(o, ["little owns nothing to￼; he is weary.”"])
        self.assertNotIn("￼", " ".join(w["text"] for w in o["lines"][0]["words"]))

    def test_margin_label_keeps_ocr_order(self):
        lines = [L("for you in many ways.", x=200, y=0), L("pist:", x=0, y=2, w=60)]
        self.assertEqual([l["text"] for l in _rows_left_to_right(lines)], ["for you in many ways.", "pist:"])


if __name__ == "__main__":
    unittest.main()
