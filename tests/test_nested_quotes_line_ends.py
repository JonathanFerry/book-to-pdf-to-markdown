"""12-05 (r4 audit): the outer quote of a nested close ('end.’ ”') still went missing in three places: on
the page's last line (nothing after it bounded its share of the reader's text), before the next
paragraph's opening quote that OCR read as a mark of its own ("«"), and on a line holding only the rest of
a word broken at the line before ("resched-" / "ule.’")."""

import unittest

from bookcap.ocrfix import reconcile_lines


def L(t):
    return {"text": t, "box": [0, 0, 800, 30], "words": [{"text": w, "box": [0, 0, 10, 30]} for w in t.split()]}


class NestedCloseAtLineEnds(unittest.TestCase):
    def test_last_line_of_page(self):
        o = {
            "lines": [
                L("the lanterns were lit along the narrow quay at dusk and"),
                L("she said, 'Wander alone across the moor in the dark.’"),
            ]
        }
        reconcile_lines(
            o,
            [
                "the lanterns were lit along the narrow quay at dusk and she said, ‘Wander alone "
                "across the moor in the dark.’ ”"
            ],
        )
        self.assertTrue(o["lines"][1]["text"].endswith("dark.’ ”"), o["lines"][1]["text"])

    def test_last_line_of_page_without_outer_quote(self):
        o = {
            "lines": [
                L("the lanterns were lit along the narrow quay at dusk and"),
                L("she said, 'Wander alone across the moor in the dark.’"),
            ]
        }
        reconcile_lines(
            o,
            [
                "the lanterns were lit along the narrow quay at dusk and she said, ‘Wander alone "
                "across the moor in the dark.’"
            ],
        )
        self.assertTrue(o["lines"][1]["text"].endswith("dark.’"), o["lines"][1]["text"])

    def test_last_line_ending_on_unmatched_word_left_alone(self):
        o = {
            "lines": [
                L("the lanterns were lit along the narrow quay at dusk and"),
                L("she said, 'Wander alone across the moor in the qxzv"),
            ]
        }
        reconcile_lines(
            o,
            [
                "the lanterns were lit along the narrow quay at dusk and she said, ‘Wander alone "
                "across the moor in the dark.’ ”"
            ],
        )
        self.assertNotIn("”", o["lines"][1]["text"])

    def test_before_next_opening_quote_read_as_mark(self):
        o = {
            "lines": [
                L("I tell myself, 'Wander alone across the moor in the dark.’"),
                L("« 'Orsolya stood at the far end of the bridge"),
            ]
        }
        reconcile_lines(
            o,
            [
                "I tell myself, ‘Wander alone across the moor in the dark.’ ” "
                "“ ‘Orsolya stood at the far end of the bridge"
            ],
        )
        self.assertTrue(o["lines"][0]["text"].endswith("dark.’ ”"), o["lines"][0]["text"])
        self.assertNotIn("“", o["lines"][0]["text"])

    def test_opening_quote_alone_not_pulled_back(self):
        o = {
            "lines": [
                L("I tell myself, 'Wander alone across the moor in the dark.’"),
                L("« 'Orsolya stood at the far end of the bridge"),
            ]
        }
        reconcile_lines(
            o,
            [
                "I tell myself, ‘Wander alone across the moor in the dark.’ "
                "“ ‘Orsolya stood at the far end of the bridge"
            ],
        )
        self.assertTrue(o["lines"][0]["text"].endswith("dark.’"), o["lines"][0]["text"])

    def test_rest_of_broken_word_line(self):
        o = {
            "lines": [
                L("we walk to the old mill at dawn and if it rains we resched-"),
                L("ule.’"),
                L('"Orsolya stood at the far end of the bridge'),
            ]
        }
        reconcile_lines(
            o,
            [
                "we walk to the old mill at dawn and if it rains we reschedule.’ ” "
                "“Orsolya stood at the far end of the bridge"
            ],
        )
        self.assertEqual(o["lines"][1]["text"], "ule.’ ”")
        self.assertTrue(o["lines"][2]["text"].startswith('"Orsolya'), o["lines"][2]["text"])

    def test_rest_of_broken_word_line_without_quote(self):
        o = {
            "lines": [
                L("we walk to the old mill at dawn and if it rains we resched-"),
                L("ule.’"),
                L('"Orsolya stood at the far end of the bridge'),
            ]
        }
        reconcile_lines(
            o,
            [
                "we walk to the old mill at dawn and if it rains we reschedule.’ "
                "“Orsolya stood at the far end of the bridge"
            ],
        )
        self.assertEqual(o["lines"][1]["text"], "ule.’")


if __name__ == "__main__":
    unittest.main()
