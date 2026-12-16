"""A source that changes between registration and processing is refused, not recorded under its old
identity. Photos and an unpacked EPUB are generated in a temporary workspace."""

from __future__ import annotations

from PIL import Image

from bookcap import library
from bookcap.pipeline import Pipeline
from bookcap.util import BookcapError
from tests.helpers import TempWorkspace


class SourceIdentity(TempWorkspace):
    def photos(self):
        d = self.tmp / "photos"
        d.mkdir()
        for i in range(2):
            Image.new("RGB", (60, 90), (255, 255, 255 - i)).save(d / f"p{i}.jpg")
        return d

    def test_unchanged_photo_folder_passes(self):
        d = self.photos()
        b, _ = library.register(self.cfg, {"type": "photos", "path": str(d), "title": "Pics"})
        Pipeline(self.cfg, b)._source_unchanged("test")

    def test_photo_added_after_registration_is_refused(self):
        d = self.photos()
        b, _ = library.register(self.cfg, {"type": "photos", "path": str(d), "title": "Pics"})
        Image.new("RGB", (60, 90), "black").save(d / "p9.jpg")
        with self.assertRaises(BookcapError) as cm:
            Pipeline(self.cfg, b)._source_unchanged("before reading")
        self.assertIn("changed since it was registered", str(cm.exception))

    def test_photo_edited_after_registration_stops_the_run_and_keeps_output(self):
        d = self.photos()
        b, _ = library.register(self.cfg, {"type": "photos", "path": str(d), "title": "Pics"})
        out = b.output_dir / "keep.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("earlier result")
        Image.new("RGB", (60, 90), "red").save(d / "p0.jpg")
        state = Pipeline(self.cfg, b, log=lambda s: None).run(until="CAPTURED_ONLY")
        self.assertNotIn(state, ("PDF_READY", "SUMMARY_PENDING"))
        book = library.resolve(self.cfg, b.book_id)
        self.assertIn("changed since it was registered", str(book.m.get("state_history", [])[-1]))
        self.assertEqual(out.read_text(), "earlier result")
        self.assertFalse((book.root / "pages.json").exists())

    def test_unpacked_epub_file_change_is_refused(self):
        d = self.tmp / "book.epub"
        (d / "OEBPS").mkdir(parents=True)
        (d / "mimetype").write_text("application/epub+zip")
        (d / "OEBPS" / "ch1.xhtml").write_text("<p>one</p>")
        b, _ = library.register(self.cfg, {"type": "epub", "path": str(d), "title": "E"})
        (d / "OEBPS" / "ch1.xhtml").write_text("<p>two</p>")
        with self.assertRaises(BookcapError):
            Pipeline(self.cfg, b)._source_unchanged("before reading")

    def test_titles_with_backticks_or_control_characters_are_refused(self):
        d = self.photos()
        for title in ("A `python3 -I -c x` Book", "Two\nLines", "Tab\tTitle"):
            with self.assertRaises(BookcapError):
                library.register(self.cfg, {"type": "photos", "path": str(d), "title": title})
        with self.assertRaises(BookcapError):
            library.register(self.cfg, {"type": "photos", "path": str(d), "title": "T", "author": "A`B"})
