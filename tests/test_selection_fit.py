"""12-03: a word's letters in the invisible text layer span exactly its own box, so a reader highlights the
whole printed word. Stretched together with its trailing space, each letter took a share of the space and
the word's last letter fell outside its highlight ("Indian|a", "Jone|s")."""

import re
import unittest

from bookcap import pdfbuild
from tests.test_review_fixes import L


def word_spans(ops):
    """(text, x0, x1) of each run drawn, from the ops' Tf size, Tz scale and TJ offsets."""
    fs = float(re.search(r"/FBC ([\d.]+) Tf", ops).group(1))
    x0 = float(re.search(r"Tm", ops) and re.search(r"([\d.]+) ([\d.]+) Tm", ops).group(1))
    pen, out = x0, []
    for tz, adj, hx in re.findall(r"([\d.]+) Tz \[(?:(-?[\d.]+) )?<([0-9A-Fa-f]+)>\] TJ", ops):
        th = float(tz) / 100.0
        pen += -float(adj or 0) / 1000.0 * fs * th
        text = bytes.fromhex(hx).decode("utf-16-be") if len(hx) % 4 == 0 else bytes.fromhex(hx).decode("latin-1")
        w = len(text) * pdfbuild._ADV / 1000.0 * fs * th
        out.append((text, pen, pen + w))
        pen += w
    return out


class WordsFillTheirBoxes(unittest.TestCase):
    def test_each_word_spans_its_box(self):
        line = L("is Indiana Jones", 100, 100, 600)
        ocr = {"width": 1000, "height": 1000, "lines": [line]}
        ops, n = pdfbuild.text_layer_ops(ocr, 1000, 1000)
        self.assertEqual(n, 3)
        spans = [s for s in word_spans(ops) if s[0].strip()]
        self.assertEqual([s[0] for s in spans], ["is", "Indiana", "Jones"])
        for (t, a, b), w in zip(spans, line["words"], strict=False):
            self.assertAlmostEqual(a, w["box"][0], delta=0.5, msg=t)
            self.assertAlmostEqual(b, w["box"][0] + w["box"][2], delta=0.5, msg=t)

    def test_space_between_words_is_kept(self):
        ocr = {"width": 1000, "height": 1000, "lines": [L("one two", 100, 100, 400)]}
        ops, _ = pdfbuild.text_layer_ops(ocr, 1000, 1000)
        self.assertIn(" ", "".join(s[0] for s in word_spans(ops)))


if __name__ == "__main__":
    unittest.main()
