"""12-03: a slanted ghost line OCR read across several real lines (low confidence, tall, words not in the
reader's text) is dropped before the reader-text corrections; a real tall line or a confident one stays."""

import unittest

from bookcap import ocrfix
from tests.test_review_fixes import L


def ghost(text, x, y, w, h, conf=0.3):
    ln = L(text, x, y, w, h)
    ln["confidence"] = conf
    return ln


READER = [
    "84. Halvorsen, P.J., et al., A controlled, parallel survey of low-salt meals in boarding schools.",
    "85. Brandt, T.L., et al., Effects on posture in cyclists.",
]


class GhostLines(unittest.TestCase):
    def lines(self):
        return [
            L("84. Halvorsen, P.J., et al., A controlled, parallel survey", 200, 100, 1000),
            L("of low-salt meals in boarding schools.", 200, 135, 900),
            L("85. Brandt, T.L., et al., Effects on posture in cyclists.", 200, 170, 1000),
        ]

    def test_ghost_over_real_lines_is_dropped(self):
        o = {"lines": self.lines() + [ghost("84. theme eat sectorie one mementon pore bly mas", 160, 90, 800, 120)]}
        self.assertEqual(ocrfix.drop_ghost_lines(o, READER), 1)
        self.assertEqual(len(o["lines"]), 3)

    def test_confident_or_reader_lines_stay(self):
        o = {
            "lines": self.lines()
            + [
                ghost("theme eat sectorie one mementon", 160, 90, 800, 120, conf=1),
                ghost("parallel survey of low-salt meals", 160, 90, 800, 120),
            ]
        }
        self.assertEqual(ocrfix.drop_ghost_lines(o, READER), 0)

    def test_tall_line_alone_stays(self):
        o = {"lines": self.lines() + [ghost("theme eat sectorie one mementon", 160, 400, 800, 120)]}
        self.assertEqual(ocrfix.drop_ghost_lines(o, READER), 0)


if __name__ == "__main__":
    unittest.main()
