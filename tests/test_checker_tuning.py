"""Checker tuning: a footnote alone on a page that OCR read as one garbled line is re-read at the book's
line height and kept only if the re-read reads better; stripped lines stay out of the checks; a photo with
its caption beside it; front matter in a contents page with unnumbered chapters."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import analysis, ocrfix
from bookcap.linkaudit import audit
from tests.helpers import needs_word_list


def _footnote_page(d, gap_rows=()):
    """One tall line whose ink is two thin rows of small type, the lower one broken by a pixel row."""
    im = Image.new("L", (1000, 1000), 255)
    dr = ImageDraw.Draw(im)
    dr.rectangle([100, 420, 900, 430], fill=0)
    dr.rectangle([100, 447, 900, 457], fill=0)
    for y in gap_rows:
        dr.line([100, y, 900, y], fill=255)
    f = Path(d, "p.png")
    im.save(f)
    return f


def _band(texts):
    def fake(band, td, tag):
        h, w = band.shape
        return [(texts[0] if tag.endswith("t") else texts[1], [0, 1, w, h - 2], [])]

    return fake


class SparseMergedLine(unittest.TestCase):
    def ocr(self, text):
        return {"width": 1000, "height": 1000, "lines": [{"text": text, "box": [100, 410, 800, 60], "confidence": 0.5}]}

    @needs_word_list
    def test_footnote_alone_on_a_page_is_split_when_it_reads_better(self):
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(
                ocrfix.lines, "_read_band", _band(["This note reflects the power of the law", "and the time it took"])
            ),
        ):
            o = self.ocr("to day yet es thy a some rome unting ote lavo gight")
            self.assertEqual(ocrfix.split_merged_lines(o, _footnote_page(d, gap_rows=(452,)), book_h=34), 1)
            self.assertEqual(
                [ln["text"] for ln in o["lines"]], ["This note reflects the power of the law", "and the time it took"]
            )

    def test_without_the_books_height_a_sparse_page_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", _band(["a b", "c d"])):
            o = self.ocr("garbled")
            self.assertEqual(ocrfix.split_merged_lines(o, _footnote_page(d)), 0)

    def test_a_reread_that_reads_worse_is_rejected(self):
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", _band(["CONEIDENTIAT INOEODN", "CONFIDE LOONALI"])),
        ):
            o = self.ocr("CONFIDENTIAL NOFORN banner")
            self.assertEqual(ocrfix.split_merged_lines(o, _footnote_page(d), book_h=34), 0)
            self.assertEqual(o["lines"][0]["text"], "CONFIDENTIAL NOFORN banner")


class PhotoWithCaption(unittest.TestCase):
    def test_caption_against_a_small_photo(self):
        cap = [{"text": "Coach Pat Doe, 2013.", "box": [593, 884, 296, 28]}]
        self.assertTrue(analysis._captions_only(cap, [{"bbox": [420, 84, 636, 792]}]))

    def test_text_away_from_the_photo_is_not_a_caption(self):
        far = [{"text": "a line of the text", "box": [100, 1500, 900, 28]}]
        self.assertFalse(analysis._captions_only(far, [{"bbox": [420, 84, 636, 792]}]))


def _page(*lines, links=()):
    o = {
        "width": 850,
        "height": 1100,
        "lines": [{"text": t, "box": [100, 100 + 40 * i, 300, 30]} for i, t in enumerate(lines)],
    }
    return {
        "image": "/nonexistent.png",
        "dpi": 100,
        "ocr": o,
        "links": [{"text": t, "url": "", "box": [100, 100 + 40 * lines.index(t), 300, 30]} for t in links],
    }


class UnnumberedContentsFrontMatter(unittest.TestCase):
    def test_dedication_before_unnumbered_chapters(self):
        toc = (
            "Contents",
            "Title Page",
            "Copyright",
            "Dedication",
            "Creative Destruction",
            "Out on a Limb",
            "Fools Rush In",
            "Rethinking Groupthink",
            "Acknowledgments",
        )

        def body(h):
            return _page(h.upper(), *[f"body text line {i} of the chapter" for i in range(25)])

        pages = [
            _page(*toc, links=toc[1:]),
            _page("Book 03", "A. Author"),
            _page("Copyright 2016"),
            _page("For Allison"),
            body("Creative Destruction"),
            body("Out on a Limb"),
            body("Fools Rush In"),
            body("Rethinking Groupthink"),
            _page("ACKNOWLEDGMENTS", "thanks"),
        ]
        placed = [{"page": 1, "text": t, "target": k + 2} for k, t in enumerate(toc[1:])]
        probs = audit(placed, pages)["problems"]
        self.assertFalse([p for p in probs if "Dedication" in p], probs)


if __name__ == "__main__":
    unittest.main()


class ReReadConfidence(unittest.TestCase):
    @needs_word_list
    def test_split_halves_keep_ocrs_confidence(self):
        def fake(band, td, tag):
            h, w = band.shape
            return [
                ocrfix._read(
                    "This note reflects the power" if tag.endswith("t") else "and the time it took",
                    [0, 1, w, h - 2],
                    [],
                    1.0,
                )
            ]

        with tempfile.TemporaryDirectory() as d, mock.patch.object(ocrfix.lines, "_read_band", fake):
            o = {
                "width": 1000,
                "height": 1000,
                "lines": [{"text": "to day yet es thy rome unting", "box": [100, 410, 800, 60], "confidence": 0.5}],
            }
            self.assertEqual(ocrfix.split_merged_lines(o, _footnote_page(d), book_h=34), 1)
            self.assertEqual([ln["confidence"] for ln in o["lines"]], [1.0, 1.0])
            text, box, words = ocrfix._read("t", [0, 0, 1, 1], [], None)
            self.assertEqual(text, "t")
