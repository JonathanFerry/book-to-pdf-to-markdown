"""A photo or a PDF page whose data stops early, as after an interrupted copy, stops the book. macOS and the PDF
tools show what is left of it without an error."""

import io
import unittest
import zlib

import pikepdf
from PIL import Image, ImageDraw

from bookcap import imaging, library, native
from bookcap.pipeline import Pipeline
from bookcap.routes import pdf_source, photos
from tests.helpers import TempWorkspace

N = pikepdf.Name


def picture(fmt: str) -> bytes:
    im = Image.effect_noise((400, 600), 60).convert("RGB")
    ImageDraw.Draw(im).rectangle((50, 50, 350, 550), outline="black", width=5)
    out = io.BytesIO()
    im.save(out, fmt)
    return out.getvalue()


class CutOffPhotos(TempWorkspace):
    def is_cut_off(self, data: bytes) -> bool:
        path = self.tmp / "photo"
        path.write_bytes(data)
        return imaging.is_cut_off(path)

    def test_jpeg_and_png(self):
        for fmt in ("JPEG", "PNG"):
            data = picture(fmt)
            with self.subTest(fmt):
                self.assertFalse(self.is_cut_off(data))
                self.assertFalse(self.is_cut_off(data + bytes(5000)))  # extra bytes after the picture are harmless
                for part in (0.5, 0.95):
                    self.assertTrue(self.is_cut_off(data[: int(len(data) * part)]), part)

    def test_other_formats_are_left_to_macos(self):
        self.assertFalse(self.is_cut_off(b"....ftypheic" + bytes(500)))
        self.assertFalse(self.is_cut_off(picture("TIFF")[:-5000]))

    @unittest.skipUnless(native.is_macos(), "reads the pages with macOS tools")
    def test_the_operator_is_told_which_photo(self):
        src = self.tmp / "photos"
        src.mkdir()
        data = picture("JPEG")
        (src / "IMG_1.jpg").write_bytes(data)
        (src / "IMG_2.jpg").write_bytes(data[: len(data) // 2])
        items = photos.normalize_all(photos.list_photos(src), self.tmp / "work")
        cands = photos.split_spreads(items, self.tmp / "work")
        flags = photos.quality_flags(cands, {c["image"]: {"lines": []} for c in cands})
        damaged = [f for f in flags if f["kind"] == "damaged_photo"]
        self.assertEqual([(f["severity"], f["photo"]) for f in damaged], [("review", "IMG_2.jpg")])
        self.assertIn("IMG_2.jpg is cut off or damaged", damaged[0]["detail"])


class DamagedPdfPages(TempWorkspace):
    TEXT = b"BT /F1 12 Tf 72 700 Td (The last copper lantern waited beside the garden gate) Tj ET " * 30

    def pdf(self, damage=None):
        """Three pages, each with a text stream and a JPEG inside a form; `damage(page 2)` before saving."""
        doc = pikepdf.new()
        for _ in range(3):
            jpeg = doc.make_stream(picture("JPEG"))
            jpeg.stream_dict = pikepdf.Dictionary(
                Type=N.XObject, Subtype=N.Image, Width=400, Height=600, BitsPerComponent=8, ColorSpace=N.DeviceRGB
            )
            jpeg.write(picture("JPEG"), filter=N.DCTDecode)
            form = doc.make_stream(b"q 400 0 0 600 0 0 cm /Im0 Do Q")
            form.stream_dict = pikepdf.Dictionary(
                Type=N.XObject,
                Subtype=N.Form,
                BBox=[0, 0, 612, 792],
                Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=jpeg)),
            )
            page = doc.add_blank_page(page_size=(612, 792))
            page.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Fm0=form))
            page.obj.Contents = doc.make_stream(b"")
            page.obj.Contents.write(zlib.compress(self.TEXT), filter=N.FlateDecode)
        if damage:
            damage(doc.pages[1].obj)
        path = self.tmp / "book.pdf"
        doc.save(path, compress_streams=False, stream_decode_level=pikepdf.StreamDecodeLevel.none)
        return path

    def test_whole_pdf(self):
        self.assertEqual(pdf_source.damaged_pages(self.pdf()), [])

    def test_cut_or_broken_streams(self):
        packed = zlib.compress(self.TEXT)

        def image(page):
            return page.Resources.XObject.Fm0.Resources.XObject.Im0

        def cut_picture(page):
            image(page).write(picture("JPEG")[:4000], filter=N.DCTDecode)

        def cut_text(page):
            page.Contents.write(packed[: len(packed) // 2], filter=N.FlateDecode)

        def broken_text(page):
            page.Contents.write(packed[:10] + b"\xff" * 20 + packed[30:], filter=N.FlateDecode)

        def cut_picture_packed_twice(page):
            page.Contents = pikepdf.Array([page.Contents])
            both = pikepdf.Array([N.FlateDecode, N.DCTDecode])
            image(page).write(zlib.compress(picture("JPEG")[:4000]), filter=both)

        for damage in (cut_picture, cut_text, broken_text, cut_picture_packed_twice):
            with self.subTest(damage.__name__):
                self.assertEqual(pdf_source.damaged_pages(self.pdf(damage)), [2])

    @unittest.skipUnless(native.is_macos(), "reads the pages with macOS tools")
    def test_the_book_stops(self):
        packed = zlib.compress(self.TEXT)

        def cut_text(page):
            page.Contents.write(packed[: len(packed) // 2], filter=N.FlateDecode)

        source = {"type": "pdf", "path": str(self.pdf(cut_text)), "title": "Cut", "author": "A"}
        book, _ = library.register(self.cfg, source)
        self.assertEqual(Pipeline(self.cfg, book, log=lambda s: None).run(), "NEEDS_REVIEW")
        self.assertIn(
            "damaged_pages: the text or picture data of 1 page(s)", " ".join(book.m["validation"]["blocking"])
        )

    def test_a_missing_checksum_is_harmless(self):
        """Some programs leave out the last four bytes of packed text. qpdf warns, but nothing is lost."""
        packed = zlib.compress(self.TEXT)

        def no_checksum(page):
            page.Contents.write(packed[:-4], filter=N.FlateDecode)

        path = self.pdf(no_checksum)
        self.assertNotEqual(pdf_source.run(["qpdf", "--check", str(path)], check=False).returncode, 0)
        self.assertEqual(pdf_source.damaged_pages(path), [])


if __name__ == "__main__":
    unittest.main()
