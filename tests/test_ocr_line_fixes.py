"""OCR line fixes: three printed lines read as one, a drop cap whose word goes on in lower case ("I" +
"deas"), and lines where OCR put its can't-read mark (¿) for lost curly quotes."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bookcap import ocrfix
from tests.helpers import needs_word_list


class KnownWord(unittest.TestCase):
    def test_usual_forms(self):
        for w in ("years", "invested", "businesses", "spiked", "ideas", "Leeson's"[:6]):
            self.assertTrue(ocrfix.known_word(w, {"year", "invest", "business", "spike", "idea", "leeson"}), w)
        self.assertFalse(ocrfix.known_word("demorated", {"demo", "rate"}))


def _three_line_page(d):
    """Six ordinary lines above, then one tall OCR line over three bodies of text a line apart."""
    im = Image.new("L", (1000, 1000), 255)
    dr = ImageDraw.Draw(im)
    for k in range(3):
        dr.rectangle([100, 412 + 40 * k, 900, 428 + 40 * k], fill=0)
    f = Path(d, "p.png")
    im.save(f)
    return f


class ThreeLines(unittest.TestCase):
    def _ocr(self):
        lines = [{"text": f"ordinary line number {i}", "box": [100, 100 + 40 * i, 800, 30]} for i in range(6)]
        lines.append({"text": "cue be cold at would not with", "box": [100, 404, 800, 92]})
        return {"width": 1000, "height": 1000, "lines": lines}

    def test_three_lines_are_read_one_by_one(self):
        reads = {
            "0": "the first of the three printed lines here",
            "1": "and the second of them reads like this",
            "2": "with the third one ending the paragraph",
        }

        def fake(band, td, tag):
            return [(reads[tag[-1]], [0, 2, band.shape[1], band.shape[0] - 4], [])]

        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", fake),
            mock.patch.object(ocrfix.wordlist, "dictionary", lambda: set(" ".join(reads.values()).split())),
        ):
            ocr = self._ocr()
            self.assertEqual(ocrfix.split_merged_lines(ocr, _three_line_page(d)), 1)
            texts = [ln["text"] for ln in ocr["lines"]]
            for t in reads.values():
                self.assertIn(t, texts)
            self.assertNotIn("cue be cold at would not with", texts)

    def test_a_worse_reading_is_not_kept(self):
        def fake(band, td, tag):
            return [("xq zzv wrr pplk", [0, 2, band.shape[1], band.shape[0] - 4], [])]

        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", fake),
            mock.patch.object(
                ocrfix.wordlist, "dictionary", lambda: {"cue", "be", "cold", "at", "would", "not", "with"}
            ),
        ):
            ocr = self._ocr()
            ocrfix.split_merged_lines(ocr, _three_line_page(d))
            self.assertIn("cue be cold at would not with", [ln["text"] for ln in ocr["lines"]])


def _font():
    for f in ocrfix._CAP_FONTS:
        try:
            return ImageFont.truetype(f, 90)
        except OSError:
            continue
    return None


class DropCapShape(unittest.TestCase):
    def test_shape_tells_letters_apart(self):
        font = _font()
        if font is None:
            self.skipTest("no serif font")
        for letter in ("L", "S", "I"):
            im = Image.new("L", (120, 130), 255)
            ImageDraw.Draw(im).text((10, 0), letter, font=font, fill=0)
            self.assertEqual(ocrfix.cap_by_shape(np.asarray(im), ["L", "S", "T", "G", "I"]), letter)

    @needs_word_list
    def test_lower_case_word_takes_the_cap(self):
        ocr = {
            "width": 1000,
            "height": 1000,
            "lines": [
                {
                    "text": "deas come first; the work comes after.",
                    "box": [160, 100, 600, 40],
                    "words": [{"text": "deas", "box": [160, 100, 80, 40]}, {"text": "are", "box": [250, 100, 50, 40]}],
                }
            ],
        }
        font = _font()
        if font is None:
            self.skipTest("no serif font")
        im = Image.new("L", (60, 100), 255)
        ImageDraw.Draw(im).text((12, 0), "I", font=font, fill=0)
        with tempfile.TemporaryDirectory() as td, mock.patch.object(ocrfix.lines, "_read_band", lambda *a: []):
            ok = ocrfix._attach_drop_cap(ocr, np.asarray(im), td, "d", [100, 98, 50, 90], [])
        self.assertTrue(ok)  # "I" or "E" make "deas" a word; the shape says I
        self.assertTrue(ocr["lines"][0]["text"].startswith("Ideas are"))

    def test_a_word_already_whole_is_left(self):
        ocr = {
            "width": 1000,
            "height": 1000,
            "lines": [
                {
                    "text": "he next question",
                    "box": [160, 100, 600, 40],
                    "words": [{"text": "he", "box": [160, 100, 40, 40]}, {"text": "next", "box": [210, 100, 60, 40]}],
                }
            ],
        }
        crop = np.full((100, 60), 255, dtype=np.uint8)
        with tempfile.TemporaryDirectory() as td, mock.patch.object(ocrfix.lines, "_read_band", lambda *a: []):
            self.assertFalse(ocrfix._attach_drop_cap(ocr, crop, td, "d", [100, 98, 50, 90], []))


class MarkedLines(unittest.TestCase):
    def _page(self, d):
        im = Image.new("L", (1000, 400), 255)
        ImageDraw.Draw(im).rectangle([100, 205, 900, 225], fill=0)
        f = Path(d, "q.png")
        im.save(f)
        return f

    @needs_word_list
    def test_marked_line_is_read_again(self):
        good = 'sometimes "clutter" or "disorder." He calls it "abundance," and along'

        def fake(band, td, tag):
            return [(good, [0, 2, band.shape[1], band.shape[0] - 4], [])]

        ocr = {
            "width": 1000,
            "height": 400,
            "lines": [{"text": "sometime lutte¿o isorder¿ He calls  bundanc¿nd along", "box": [100, 200, 800, 30]}],
        }
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", fake):
            self.assertEqual(ocrfix.reread_marked_lines(ocr, self._page(d)), 1)
        self.assertEqual(ocr["lines"][0]["text"], good)

    def test_kept_when_the_reading_is_no_better(self):
        was = "the word ¿quoted¿ here"

        def fake(band, td, tag):
            return [("the ¿ word ¿ quoted ¿", [0, 2, band.shape[1], band.shape[0] - 4], [])]

        ocr = {"width": 1000, "height": 400, "lines": [{"text": was, "box": [100, 200, 800, 30]}]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", fake):
            self.assertEqual(ocrfix.reread_marked_lines(ocr, self._page(d)), 0)
        self.assertEqual(ocr["lines"][0]["text"], was)


if __name__ == "__main__":
    unittest.main()
