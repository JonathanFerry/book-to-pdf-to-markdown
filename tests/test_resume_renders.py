"""A run stopped while a page image was being written must not leave a cut-off image that later runs reuse:
renders go through a temporary name, and an existing image that is not complete is made again."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from bookcap import imaging
from bookcap.routes import pdf_source, photos
from tests.helpers import PARAGRAPHS
from tests.test_ocr_pdf import make_text_pdf


def cut_off(path: Path) -> None:
    """What a kill in the middle of writing leaves: the first part of the file."""
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 3])


class Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="bookcap-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def png(self, name: str, size=(400, 300)) -> Path:
        p = self.tmp / name
        Image.fromarray((np.random.default_rng(1).random(size[::-1]) * 255).astype("uint8")).save(p)
        return p


class CompleteImageTest(Tmp):
    def test_whole_cut_off_and_missing(self):
        p = self.png("a.png")
        self.assertTrue(imaging.is_complete_image(p))
        cut_off(p)
        self.assertFalse(imaging.is_complete_image(p))
        self.assertFalse(imaging.is_complete_image(self.tmp / "missing.png"))
        (self.tmp / "empty.png").write_bytes(b"")
        self.assertFalse(imaging.is_complete_image(self.tmp / "empty.png"))

    def test_atomic_save_leaves_old_file_when_the_save_fails(self):
        dst = self.png("page.png")
        before = dst.read_bytes()
        im = Image.new("L", (10, 10))
        with mock.patch.object(Image.Image, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            imaging.save_image_atomic(im, dst)
        self.assertEqual(dst.read_bytes(), before)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["page.png"])  # no temporary file left


@unittest.skipUnless(shutil.which("pdftoppm"), "needs Poppler's pdftoppm")
class RenderPagesTest(Tmp):
    def setUp(self) -> None:
        super().setUp()
        self.pdf = self.tmp / "book.pdf"
        make_text_pdf(self.pdf, PARAGRAPHS[:3])
        self.out = self.tmp / "render"

    def test_cut_off_render_is_made_again(self):
        first = pdf_source.render_pages(self.pdf, [1, 2], self.out, dpi=50)
        whole = first[2].read_bytes()
        cut_off(first[2])
        again = pdf_source.render_pages(self.pdf, [1, 2], self.out, dpi=50)
        self.assertTrue(imaging.is_complete_image(again[2]))
        self.assertEqual(again[2].read_bytes(), whole)

    def test_complete_render_is_reused(self):
        pdf_source.render_pages(self.pdf, [1], self.out, dpi=50)
        with mock.patch.object(pdf_source, "run") as run:
            pdf_source.render_pages(self.pdf, [1], self.out, dpi=50)
        run.assert_not_called()

    def test_stopped_render_leaves_nothing_behind(self):
        def stopped(cmd, timeout=600):
            Path(cmd[-1] + ".png").write_bytes(b"\x89PNG\r\n\x1a\n cut off")  # pdftoppm killed mid-write
            raise KeyboardInterrupt

        self.out.mkdir()
        with mock.patch.object(pdf_source, "run", side_effect=stopped), self.assertRaises(KeyboardInterrupt):
            pdf_source.render_pages(self.pdf, [1], self.out, dpi=50)
        self.assertEqual(list(self.out.iterdir()), [])
        res = pdf_source.render_pages(self.pdf, [1], self.out, dpi=50)
        self.assertTrue(imaging.is_complete_image(res[1]))
        self.assertEqual([p.name for p in self.out.iterdir()], ["page_0001.png"])


class PhotoCopiesTest(Tmp):
    def test_cut_off_deskewed_copy_is_made_again(self):
        src = self.png("photo.png")
        lines = [{"text": "a line of text long enough", "quad": [0, 100 + k * 30, 300, 110 + k * 30]} for k in range(4)]
        work = self.tmp / "work"
        work.mkdir()
        dst = work / "photo-deskew.png"
        dst.write_bytes(src.read_bytes()[:500])  # a cut-off copy from a stopped run
        cands = [{"image": str(src)}]
        photos.deskew_candidates(cands, {str(src): {"lines": lines}}, work)
        self.assertEqual(cands[0]["image"], str(dst))
        self.assertTrue(imaging.is_complete_image(dst))
        with Image.open(dst) as im:
            self.assertGreater(im.width, 400)  # rotated with expand: wider than the original


if __name__ == "__main__":
    unittest.main()
