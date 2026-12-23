"""The pronoun "I" that OCR read as the digit "1", in scans (bookcap/ocrfix/pronoun.py). Sentences are invented."""

import copy
import unittest

from bookcap import ocrfix
from bookcap.ocrfix.pronoun import is_pronoun

FIRST_PERSON = ["When I came down I found that I was late."]


def page(*texts, alternatives=None):
    """A page of lines one under the other; `alternatives` are OCR's other readings of the last line."""
    lines = []
    for k, text in enumerate(texts):
        words = [{"text": w, "box": [100 + 60 * i, 200 + 40 * k, 50, 30]} for i, w in enumerate(text.split())]
        lines.append({"text": text, "box": [100, 200 + 40 * k, 1200, 30], "words": words})
    if alternatives:
        lines[-1]["alternatives"] = [{"text": t} for t in alternatives]
    return {"width": 1600, "height": 2400, "lines": lines}


def fixed(*texts, alternatives=None, before=FIRST_PERSON):
    """The lines of `texts` after the repair, on a page that follows one written in the first person."""
    first, ocr = page(*before), page(*texts, alternatives=alternatives)
    ocrfix.fix_pronoun([first, ocr])
    return [ln["text"] for ln in ocr["lines"]]


class Pronoun(unittest.TestCase):
    def test_before_a_verb_where_a_clause_can_start(self):
        for text, want in (
            ("It was cold, so 1 made a fire.", "It was cold, so I made a fire."),
            ("The door opened. 1 rose from my chair.", "The door opened. I rose from my chair."),
            ("He asked me; and, 1 believe, meant it.", "He asked me; and, I believe, meant it."),
            ('She said "1 never saw it."', 'She said "I never saw it."'),
            ("\u00ab 1 shall not always be here.", "\u00ab I shall not always be here."),
            ("He knew that 1'll come, and 1\u2019ve said so.", "He knew that I'll come, and I\u2019ve said so."),
            ("It hurt my feet. 1 stopped there.", "It hurt my feet. I stopped there."),
        ):
            self.assertEqual(fixed(text), [want])

    def test_across_the_end_of_a_line(self):
        self.assertEqual(
            fixed("He is a rough fellow, 1", "admit. And when he left,", "1 shut the door."),
            ["He is a rough fellow, I", "admit. And when he left,", "I shut the door."],
        )

    def test_a_number_stays(self):
        for text in (
            "Add 1 cup of milk and 1 egg, then 1 more.",
            "Chapter 1 was short. Of these, 1 was lost.",
            "Five were black and 1 was white.",
            "The lamps burned until 1 am and went out.",
            "The lodge at Camp No. 1 had burned.",
            "On Jan. 1 came the news. On day 1 came more.",
            "At 1 went the bell; the 1 left was 1.5 long.",
            "1. Boil the water. 2. When 1 is done, stop.",
            "Verse 3, 1 found in both; see (1) and p. 1, as above.",
            "It took from 1 to 3 days, or 1 hour, but 1 person came.",
            "In room 1, did you see it? Of 1, had he one?",
        ):
            for other in (None, [text.replace("No. 1", "No. I")]):
                self.assertEqual(fixed(text, alternatives=other), [text])

    def test_words_that_follow_a_number_too_need_ocrs_second_reading(self):
        text = "He was out, and 1 can wait here."
        self.assertEqual(fixed(text), [text])
        self.assertEqual(fixed(text, alternatives=[text.replace("1", "I")]), [text.replace("1", "I")])
        text = "But why, thought 1, did he go?"
        self.assertEqual(fixed(text), [text])
        self.assertEqual(fixed(text, alternatives=[text.replace("1", "I")]), [text.replace("1", "I")])
        self.assertFalse(is_pronoun("chapter", "1,", "we", second=True))
        self.assertFalse(is_pronoun("number", "1", "feared", second=True))

    def test_a_book_without_the_pronoun_is_left_alone(self):
        text = "It was cold, so 1 made a fire."
        self.assertEqual(fixed(text, before=["The men came down and found the hall empty."]), [text])

    def test_the_words_change_with_the_line_and_the_change_is_noted(self):
        ocr = page(*FIRST_PERSON, "Then, as 1 moved, it fell.")
        self.assertEqual(ocrfix.fix_pronoun([ocr]), 1)
        ln = ocr["lines"][1]
        self.assertEqual([w["text"] for w in ln["words"]], ln["text"].split())
        self.assertEqual(ln["repairs"], [{"kind": "pronoun", "before": "Then, as 1 moved, it fell."}])

    def test_words_that_do_not_match_the_line_leave_it_alone(self):
        ocr = page(*FIRST_PERSON, "Then, as 1 moved, it fell.")
        ocr["lines"][1]["words"].pop()
        was = copy.deepcopy(ocr)
        self.assertEqual(ocrfix.fix_pronoun([ocr]), 0)
        self.assertEqual(ocr, was)

    def test_the_other_column_is_not_the_next_line(self):
        ocr = page(*FIRST_PERSON, "He is a rough fellow, 1")
        ocr["lines"][1]["box"] = [100, 240, 600, 30]
        ocr["lines"].append({"text": "admit it", "box": [800, 280, 600, 30]})
        self.assertEqual(ocrfix.fix_pronoun([ocr]), 0)


if __name__ == "__main__":
    unittest.main()
