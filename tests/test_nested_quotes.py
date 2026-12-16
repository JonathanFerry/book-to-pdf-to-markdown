"""A nested quote closing a line (single then double, with a no-break space before the outer one in the
reader's text) keeps its outer quote when the line takes the reader's words: the outer quote is a token of
its own, and a line whose end is open is not limited to the tokens OCR read there."""

import unittest

from bookcap.ocrfix import reconcile_lines


def L(t):
    return {"text": t, "box": [0, 0, 800, 30], "words": [{"text": w, "box": [0, 0, 10, 30]} for w in t.split()]}


class NestedCloseQuote(unittest.TestCase):
    def test_outer_quote_kept(self):
        o = {
            "lines": [
                L("the lanterns were lit along the narrow quay at dusk."),
                L('than wander alone across the moor in the dark."'),
                L("Orsolya stood at the far end of the bridge"),
            ]
        }
        reconcile_lines(
            o,
            [
                "the lanterns were lit along the narrow quay at dusk. than wander alone across "
                "the moor in the dark.’ ” Orsolya stood at the far end of the bridge"
            ],
        )
        self.assertTrue(o["lines"][1]["text"].endswith("dark.’ ”"))
        self.assertEqual(o["lines"][2]["words"][0]["text"], "Orsolya")

    def test_outer_quote_kept_after_word_fix(self):
        # the word itself already set to the reader's ('dark.’'), so only the outer quote is left over
        o = {
            "lines": [
                L("the lanterns were lit along the narrow quay at dusk."),
                L("than wander alone across the moor in the dark.\u2019"),
                L("Orsolya stood at the far end of the bridge"),
            ]
        }
        reconcile_lines(
            o,
            [
                "the lanterns were lit along the narrow quay at dusk. than wander alone across "
                "the moor in the dark.\u2019\u00a0\u201d Orsolya stood at the far end of the bridge"
            ],
        )
        self.assertTrue(o["lines"][1]["text"].endswith("dark.\u2019 \u201d"), o["lines"][1]["text"])
        self.assertEqual(o["lines"][2]["text"].split()[0], "Orsolya")

    def test_outer_quote_kept_before_a_new_quoted_paragraph(self):
        # the next paragraph opens with a quote OCR read straight: still this line's outer quote
        o = {
            "lines": [
                L("than wander alone across the moor in the dark.\u2019"),
                L('"Orsolya stood at the far end of the bridge'),
            ]
        }
        reconcile_lines(
            o,
            [
                "than wander alone across the moor in the dark.\u2019\u00a0\u201d \u201cOrsolya stood at the far end of the bridge"
            ],
        )
        self.assertTrue(o["lines"][0]["text"].endswith("dark.\u2019 \u201d"), o["lines"][0]["text"])

    def test_opening_quote_of_next_line_not_pulled_back(self):
        o = {
            "lines": [
                L("than wander alone across the moor in the dark."),
                L("“Orsolya stood at the far end of the bridge"),
            ]
        }
        reconcile_lines(
            o, ["than wander alone across the moor in the dark. “Orsolya stood at the far end of the bridge"]
        )
        self.assertEqual(o["lines"][0]["text"].split()[-1], "dark.")


if __name__ == "__main__":
    unittest.main()
