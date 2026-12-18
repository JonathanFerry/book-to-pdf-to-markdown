"""A cleaned highlight page that OCR reads differently from the original (Vision running two lines
together once the fill between them is gone) keeps its cleaned picture when the picture provably lost no
ink; its searchable text is then read from the original capture."""

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

from bookcap import imaging, pipeline
from tests.test_highlights import YELLOW, fill, page, text_line


def highlighted():
    a = page()
    fill(a, 100, 60, 600, YELLOW)
    text_line(a, 100, 60, 600)
    text_line(a, 200)
    return a


class InkProof(unittest.TestCase):
    def test_cleaning_keeps_every_letter(self):
        a = Image.fromarray(highlighted())
        out, st = imaging.remove_highlight_tint(a)
        self.assertEqual(st["bands"], 1)
        self.assertTrue(imaging.ink_kept(a, out))

    def test_a_lost_letter_or_new_ink_fails(self):
        a = Image.fromarray(highlighted())
        out, _ = imaging.remove_highlight_tint(a)
        lost = np.asarray(out.convert("RGB")).copy()
        lost[106:126, 60:64] = 255  # one stroke gone
        self.assertFalse(imaging.ink_kept(a, Image.fromarray(lost)))
        extra = np.asarray(out.convert("RGB")).copy()
        extra[300:340, 100:200] = 0  # a blot that wasn't there
        self.assertFalse(imaging.ink_kept(a, Image.fromarray(extra)))


class CleanHighlights(unittest.TestCase):
    def run_clean(self, read_cleaned):
        td = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, td, ignore_errors=True)
        (td / "pages").mkdir()
        dst = td / "pages" / "page_0001.png"
        Image.fromarray(highlighted()).save(dst)
        orig_lines = [{"text": "the first line of the page is here"}, {"text": "and this is the second line"}]

        def ocr(_, path, timeout=None):
            return {"lines": orig_lines if "highlighted" in str(path) else read_cleaned}

        stub = object.__new__(pipeline.Pipeline)
        stub.book = SimpleNamespace(d=lambda n: td / n, root=td)
        hl = {"cleaned": [], "left": [], "undone": []}
        with mock.patch.object(pipeline.native, "call", side_effect=ocr):
            stub._clean_highlights(dst, 1, hl)
        return hl, dst, td

    def test_garbled_read_of_a_clean_picture_reads_the_original(self):
        hl, dst, td = self.run_clean([{"text": "the frst lime and thes is tecnd ine of the page"}])
        self.assertEqual(hl["cleaned"], [1])
        self.assertEqual(hl["ocr_image"], {"1": "pages/highlighted/page_0001.png"})
        with Image.open(dst) as im:
            self.assertGreater(np.asarray(im.convert("RGB"))[101, 63].min(), 240)  # the picture is cleaned

    def test_good_read_uses_the_cleaned_page(self):
        hl, _, _ = self.run_clean(
            [{"text": "the first line of the page is here"}, {"text": "and this is the second line"}]
        )
        self.assertEqual(hl["cleaned"], [1])
        self.assertNotIn("ocr_image", hl)


if __name__ == "__main__":
    unittest.main()
