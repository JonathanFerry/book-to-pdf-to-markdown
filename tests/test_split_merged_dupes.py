"""A tall garbled OCR line is split into its two printed lines; a half that OCR also returned on its own
(cleanly) is not added a second time."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import ocrfix


def _page(d):
    """Five ordinary lines, then a tall line whose ink is two bodies of text one line apart."""
    im = Image.new("L", (1000, 1000), 255)
    dr = ImageDraw.Draw(im)
    dr.rectangle([100, 404, 900, 424], fill=0)
    dr.rectangle([100, 440, 900, 460], fill=0)
    f = Path(d, "p.png")
    im.save(f)
    return f


def _ocr(clean_second=True):
    lines = [{"text": f"ordinary line number {i}", "box": [100, 100 + 50 * i, 800, 30]} for i in range(5)]
    lines.append({"text": "Tbe frst lne tbe secand lne", "box": [100, 400, 800, 66]})
    if clean_second:
        lines.append({"text": "the second line reads well here", "box": [100, 436, 800, 30]})
    return {"width": 1000, "height": 1000, "lines": lines}


def _fake_band(band, td, tag):
    text = "The first line of the chapter" if tag.endswith("t") else "the secand line reads wel here"
    h, w = band.shape
    return [(text, [0, 2, w, h - 4], [])]


class SplitMergedDupes(unittest.TestCase):
    def test_half_already_read_is_not_doubled(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", _fake_band):
            ocr = _ocr()
            self.assertEqual(ocrfix.split_merged_lines(ocr, _page(d)), 1)
            texts = [ln["text"] for ln in ocr["lines"]]
            self.assertIn("The first line of the chapter", texts)
            self.assertIn("the second line reads well here", texts)
            self.assertNotIn("the secand line reads wel here", texts)
            self.assertNotIn("Tbe frst lne tbe secand lne", texts)

    def test_both_halves_kept_when_neither_was_read(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", _fake_band):
            ocr = _ocr(clean_second=False)
            self.assertEqual(ocrfix.split_merged_lines(ocr, _page(d)), 1)
            texts = [ln["text"] for ln in ocr["lines"]]
            self.assertIn("The first line of the chapter", texts)
            self.assertIn("the secand line reads wel here", texts)

    def test_same_line_needs_place_and_words(self):
        a = {"text": "ried about my step-sister, Nora", "box": [137, 708, 1206, 36]}
        self.assertTrue(ocrfix._same_line({"text": "ried about mv step-sister. Nora.", "box": [137, 700, 1208, 34]}, a))
        # same place, different words (a drop cap's tall first line beside the second line)
        self.assertFalse(
            ocrfix._same_line({"text": "Did you ever wander along a quiet", "box": [137, 700, 1208, 34]}, a)
        )
        # the clean line holds only the end of the printed line: the split half has words it lacks
        self.assertFalse(
            ocrfix._same_line(
                {"text": "would meet me for ten minutes. I had known Ben for years.", "box": [146, 954, 1198, 42]},
                {"text": "I had known Ben for years.", "box": [616, 964, 727, 30]},
            )
        )
        # same words, a line further down
        self.assertFalse(ocrfix._same_line({"text": "ried about my step-sister, Nora", "box": [137, 760, 1206, 36]}, a))


if __name__ == "__main__":
    unittest.main()


class SameLinePartial(unittest.TestCase):
    def test_reading_of_part_of_a_clean_line_is_a_duplicate(self):
        # a garbled re-read of the second half of a line OCR read whole
        whole = {
            "text": "would meet me for ten minutes. I had known Robert for nineteen years. He was thir-",
            "box": [146, 954, 1198, 42],
        }
        half = {"text": "I had known Kobert for nineteen years. He was thir-", "box": [616, 964, 727, 30]}
        self.assertTrue(ocrfix._same_line(half, whole))

    def test_other_words_in_the_same_place_are_not(self):
        whole = {
            "text": "would meet me for ten minutes. I had known Robert for nineteen years. He was thir-",
            "box": [146, 954, 1198, 42],
        }
        other = {"text": "the next printed line starts somewhere else", "box": [616, 964, 727, 30]}
        self.assertFalse(ocrfix._same_line(other, whole))


class RereadDuplicates(unittest.TestCase):
    def ocr(self, *lines):
        return {"width": 1400, "height": 1900, "lines": [dict(ln) for ln in lines]}

    def test_our_garbled_reread_goes_when_ocr_read_the_line(self):
        o = self.ocr(
            {
                "text": "• 1 vardr is so crowdd wim sprng pld no on aardon at non en si",
                "box": [147, 813, 1196, 36],
                "split_from_merged_line": True,
            },
            {
                "text": "arden is so crowded with spring plants that it would seem unfinished to chron-",
                "box": [237, 811, 1103, 36],
            },
        )
        self.assertEqual(ocrfix.drop_reread_duplicates(o), 1)
        self.assertTrue(o["lines"][0]["text"].startswith("arden is so crowded"))

    def test_ocrs_partial_reading_goes_when_we_read_the_whole_line(self):
        o = self.ocr(
            {
                "text": "would meet me for ten minutes. I had known Robert for nineteen years. He was thir-",
                "box": [146, 954, 1198, 42],
                "split_from_merged_line": True,
            },
            {"text": "I had known Kobert for nineteen years. He was thir-", "box": [616, 964, 727, 30]},
        )
        self.assertEqual(ocrfix.drop_reread_duplicates(o), 1)
        self.assertTrue(o["lines"][0]["text"].startswith("would meet me"))

    def test_a_part_running_past_the_line_is_kept(self):
        o = self.ocr(
            {
                "text": "At 20,000 feet, somewhere between Denver and Tulsa, he set his notebook in",
                "box": [152, 900, 1144, 40],
                "split_from_merged_line": True,
            },
            {"text": "he set his notebook in his", "box": [975, 905, 365, 30]},
        )
        self.assertEqual(ocrfix.drop_reread_duplicates(o), 0)

    def test_different_lines_that_overlap_are_kept(self):
        o = self.ocr(
            {
                "text": "My knack for finding a path past fences and locked gates began very",
                "box": [140, 700, 1200, 60],
                "split_from_merged_line": True,
            },
            {
                "text": "early. At about age two and a half, I worked out how to get out of my cot",
                "box": [140, 725, 1180, 34],
            },
        )
        self.assertEqual(ocrfix.drop_reread_duplicates(o), 0)
