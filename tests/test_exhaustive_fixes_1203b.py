"""12-03 exhaustive pass on one book: a highlight on one short word ("1.") was left; a compound
broken at a line's end came out "all-" "-nighter" in the text layer (2,445 lines in 73 books); OCR's "l"
for a closing bracket ("inactivel," / "[inactive],") was not corrected."""

import unittest

import numpy as np
from PIL import Image

from bookcap.imaging import remove_highlight_tint
from bookcap.ocrfix import correct_from_reader_text, reader_word


def L(t):
    return {"text": t, "box": [0, 0, 800, 30], "words": [{"text": w, "box": [0, 0, 10, 30]} for w in t.split()]}


class CompoundAtBreak(unittest.TestCase):
    def test_hyphen_stays_with_first_half(self):
        o = {"lines": [L("finished during one long all-"), L("nighter and plenty of coffee to spare")]}
        correct_from_reader_text(o, ["finished during one long all-nighter and plenty of coffee to spare"])
        self.assertEqual([l["text"] for l in o["lines"]],
                         ["finished during one long all-", "nighter and plenty of coffee to spare"])

    def test_misread_across_break_still_fixed(self):
        o = {"lines": [L("we made a self-"), L("descrihed value investor here")]}
        correct_from_reader_text(o, ["we made a self-described value investor here"])
        self.assertEqual(o["lines"][1]["text"], "described value investor here")


class Bracket(unittest.TestCase):
    def test_l_for_closing_bracket(self):
        self.assertEqual(reader_word("inactivel,", "[inactive],"), "[inactive],")

    def test_real_extra_letter_kept(self):
        self.assertIsNone(reader_word("inactivel,", "inactive,"))


class SmallHighlight(unittest.TestCase):
    def page(self, colour, w=30):
        a = np.full((200, 400, 3), 255, np.uint8)
        a[60:118, 40:40 + w] = colour
        a[75:105, 46:52] = 20             # the "1"
        a[98:105, 58:63] = 20             # the "."
        return Image.fromarray(a)

    def test_one_word_highlight_cleaned(self):
        out, st = remove_highlight_tint(self.page((249, 221, 74)))
        a = np.asarray(out).astype(int)
        self.assertEqual(st["bands"], 1)
        self.assertFalse(((a[..., 0] - a[..., 2] > 60) & (a[..., 1] - a[..., 2] > 40)).any())
        self.assertLess(a[80, 48].mean(), 60)          # the letter stays dark

    def test_small_block_of_other_colour_left(self):
        out, st = remove_highlight_tint(self.page((230, 120, 40)))
        self.assertEqual(st["bands"], 0)

    def test_thin_coloured_text_left(self):
        a = np.full((200, 400, 3), 255, np.uint8)
        for x in range(40, 200, 8):
            a[60:118, x:x + 3] = (249, 221, 74)        # strokes, not a fill
        out, st = remove_highlight_tint(Image.fromarray(a))
        self.assertEqual(st["bands"], 0)

if __name__ == "__main__":
    unittest.main()
