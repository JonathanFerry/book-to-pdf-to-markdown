"""12-03: 1948's title page read "1948" in the OCR line but "I948" in the PDF: repair_glyphs fixed the line's
text and left its words, which the text layer is drawn from."""

import unittest

from bookcap.ocrfix import repair_glyphs


class GlyphRepairReachesWords(unittest.TestCase):
    def test_words_follow_line(self):
        o = {
            "lines": [
                {
                    "text": "AUTHOR I948",
                    "box": [0, 0, 100, 20],
                    "words": [{"text": "AUTHOR", "box": [0, 0, 50, 20]}, {"text": "I948", "box": [55, 0, 45, 20]}],
                }
            ]
        }
        repair_glyphs([o])
        self.assertEqual(o["lines"][0]["text"], "AUTHOR 1948")
        self.assertEqual(o["lines"][0]["words"][1]["text"], "1948")


if __name__ == "__main__":
    unittest.main()
