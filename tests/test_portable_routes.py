"""The photo and EPUB routes, and the regression gate, on any system (`tests/portable.py`): what is missing from a
source is found, and a rebuild that differs is never called the same."""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import io
import json
import re
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

from bookcap import cli, library, regress
from bookcap.pipeline import Pipeline
from bookcap.routes import epub_source
from bookcap.util import BookcapError, atomic_write_json, read_json, sha256_file
from tests.portable import AppleStandIns, PortablePipeline, drawn_page, needs_pdf_tools, page_texts
from tests.test_epub import make_epub


@needs_pdf_tools
class Photos(PortablePipeline):
    """Photographed pages 11 to 15, taken in reading order unless a test says otherwise."""

    def setUp(self):
        super().setUp()
        self.apple = AppleStandIns().start(self)
        self.folder = self.tmp / "photos"
        self.folder.mkdir()

    def shoot(self, name: str, i: int, minute: int, printed=True) -> Path:
        im, ocr = drawn_page(page_texts(5)[i], str(11 + i) if printed else None)
        exif = Image.Exif()
        exif.get_ifd(0x8769)[0x9003] = f"2026:01:01 10:{minute:02d}:00"
        path = self.folder / name
        im.convert("RGB").save(path, format="JPEG", quality=90, exif=exif)
        self.apple.photos[sha256_file(path)[:16]] = ocr
        return path

    def run_book(self, expected=(11, 15), **opts):
        src = {"type": "photos", "path": str(self.folder), "title": "Photo Book", "author": "A. Tester"}
        if expected:
            opts["expected_printed_range"] = list(expected)
        book, _ = library.register(self.cfg, src, opts)
        return book, self.pipeline(book).run()

    def printed(self, book) -> list:
        return [p["printed"] for p in read_json(book.root / "pages.json")["pages"]]

    def test_pages_are_put_in_printed_order(self):
        """Neither the file names nor the times agree with the page numbers: the page numbers win."""
        for k, i in enumerate((3, 0, 4, 1, 2)):
            self.shoot(f"IMG_{9 - k}.jpg", i, minute=k)
        book, state = self.run_book()
        self.assertEqual(self.printed(book), ["11", "12", "13", "14", "15"])
        self.assertEqual((state, book.m["validation"]["completeness"]), ("PDF_READY", "verified"))

    def test_a_missing_page_is_never_complete(self):
        for i in (0, 1, 3, 4):
            self.shoot(f"IMG_{i}.jpg", i, minute=i)
        book, state = self.run_book()
        self.assertEqual((state, book.m["validation"]["completeness"]), ("NEEDS_REVIEW", "failed"))
        self.assertIn("1 page(s) missing", " ".join(book.m["validation"]["blocking"]))

    def test_the_last_pages_missing_shows_only_with_the_expected_range(self):
        for i in (0, 1, 2):
            self.shoot(f"IMG_{i}.jpg", i, minute=i)
        book, state = self.run_book(expected=None)
        self.assertEqual((state, book.m["validation"]["completeness"]), ("NEEDS_REVIEW", "heuristic"))
        self.assertIn("ends of the book unproven", " ".join(book.m["validation"]["blocking"]))

    def test_a_page_without_a_number_is_placed_but_not_trusted(self):
        for i in range(5):
            self.shoot(f"IMG_{i}.jpg", i, minute=i, printed=i != 2)
        book, state = self.run_book()
        self.assertEqual(state, "NEEDS_REVIEW")
        self.assertIn("placed by count (page 13: IMG_2.jpg)", " ".join(book.m["validation"]["blocking"]))

    def test_a_photo_added_while_the_book_waits_is_not_slipped_in(self):
        for i in range(4):
            self.shoot(f"IMG_{i}.jpg", i, minute=i)
        src = {"type": "photos", "path": str(self.folder), "title": "Photo Book", "author": "A. Tester"}
        book, _ = library.register(self.cfg, src, {"expected_printed_range": [11, 15]})
        self.shoot("IMG_4.jpg", 4, minute=4)
        self.assertEqual(self.pipeline(book).run(), "FAILED")
        self.assertIn("changed since it was registered", book.m["failures"][-1]["error"])
        self.assertEqual(self.apple.read, [])

    def test_an_empty_folder_is_skipped(self):
        self.assertEqual(self.run_book()[1], "SKIPPED")


@needs_pdf_tools
class Epubs(PortablePipeline):
    def book(self, path: Path):
        src = {"type": "epub", "path": str(path), "title": "Demo Epub", "author": "A. Tester"}
        return library.register(self.cfg, src)[0]

    def setUp(self):
        super().setUp()
        AppleStandIns().start(self)
        self.path = self.tmp / "demo.epub"
        make_epub(self.path)

    def test_an_epub_is_kept_as_it_is_and_checked_by_a_second_reading(self):
        book = self.book(self.path)
        self.assertEqual(self.pipeline(book).run(), "PDF_READY")
        kept = book.m["artifacts"]["permanent_source"]
        self.assertEqual(sha256_file(kept["path"]), sha256_file(self.path))
        self.assertIn("second extraction agrees", " ".join(self.report(book)["completeness"]["evidence"]))

    def report(self, book) -> dict:
        return read_json(book.output_dir / "validation.json")

    def test_a_second_reading_that_differs_stops_the_book(self):
        book = self.book(self.path)
        with mock.patch(
            "bookcap.routes.epub_source.second_extraction", lambda path, spine: ["other words"] * len(spine)
        ):
            self.assertEqual(self.pipeline(book).run(), "NEEDS_REVIEW")
        self.assertIn("second extraction disagrees", " ".join(self.report(book)["blocking"]))

    def test_an_incomplete_package_is_named_not_a_crash(self):
        """Each of these ended in an AttributeError or TypeError that didn't say what was wrong."""
        for old, new, says in (
            (r"<spine\b.*?</spine>", "", "has no spine"),
            (r"<manifest\b.*?</manifest>", "", "has no manifest"),
            (r"<metadata\b.*?</metadata>", "", "has no metadata"),
            (r'(<item\b[^>]*?)\shref="[^"]*"', r"\1", "gives no file for its item"),
        ):
            with self.subTest(says):
                broken = self.tmp / "broken.epub"
                with zipfile.ZipFile(self.path) as src, zipfile.ZipFile(broken, "w") as dst:
                    for name in src.namelist():
                        data = src.read(name)
                        if name.endswith(".opf"):
                            text = re.sub(old, new, data.decode(), flags=re.S)
                            self.assertNotEqual(text, data.decode())
                            data = text.encode()
                        dst.writestr(name, data)
                with self.assertRaisesRegex(BookcapError, says):
                    epub_source.inspect_epub(broken)

    def test_a_kept_epub_that_was_changed_is_put_back(self):
        book = self.book(self.path)
        self.pipeline(book).run()
        kept = Path(book.m["artifacts"]["permanent_source"]["path"])
        kept.write_bytes(b"changed")
        again = self.reopen(book)
        self.assertEqual(self.pipeline(again).run(), "PDF_READY")
        now = again.m["artifacts"]["permanent_source"]
        self.assertEqual(sha256_file(now["path"]), sha256_file(self.path))


@needs_pdf_tools
class RegressionGate(PortablePipeline):
    """`bookcap regress`: the check that a code change leaves the reviewed books as they were."""

    def setUp(self):
        super().setUp()
        self.stand_ins()
        self.book = self.pdf_book(image_only={1})
        self.assertEqual(self.pipeline(self.book).run(), "PDF_READY")
        # in this process, where the stand-ins are
        p = mock.patch.object(concurrent.futures, "ProcessPoolExecutor", concurrent.futures.ThreadPoolExecutor)
        p.start()
        self.addCleanup(p.stop)

    def regress(self, **kw) -> tuple[int, str]:
        args = {"set": None, "update": False, "workers": 1} | kw
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.cmd_regress(self.cfg, argparse.Namespace(**args))
        return code, out.getvalue()

    def test_from_choosing_the_books_to_a_verdict(self):
        self.assertEqual(self.regress(set=[self.book.book_id])[0], 0)
        with self.assertRaisesRegex(BookcapError, "no answer key"):
            self.regress()
        self.regress(update=True)
        pdf = Path(self.book.m["artifacts"]["searchable_pdf"]["path"])
        before = sha256_file(pdf)
        code, said = self.regress()
        self.assertEqual((code, "1 of 1 books with no differences" in said), (0, True))
        self.assertEqual(sha256_file(pdf), before)  # the workspace's book is only read

        # the key says something else than the rebuild gives: exit 3, "do not merge"
        key = self.cfg.home / "regression" / "expected" / f"{self.book.book_id}.json"
        good = json.loads(key.read_text())
        for change, reason in (
            ({"pages": 9}, "pages: was 9, now 3"),
            ({"labels": ["9", *good["labels"][1:]]}, "page labels changed on pages [1]"),
            ({"page_text": ["0" * 16, *good["page_text"][1:]]}, "page text changed on 1 page(s)"),
            ({"links": [[1, "chapter 1", "2"]]}, "link p. 1 'chapter 1': was 2, now gone"),
        ):
            with self.subTest(reason):
                atomic_write_json(key, good | change)
                code, said = self.regress()
                self.assertEqual((code, "do not merge" in said), (3, True))
                self.assertIn(reason, said)

        # a rebuild that crashes is a difference too
        atomic_write_json(key, good)
        with mock.patch.object(Pipeline, "run", side_effect=RuntimeError("broken change")):
            code, said = self.regress()
        self.assertEqual(code, 3)
        self.assertIn("REBUILD FAILED: RuntimeError: broken change", said)

    def test_a_book_that_passes_now_is_a_change_not_a_regression(self):
        key = {"decision": "NEEDS_REVIEW", "state": "NEEDS_REVIEW"}
        reg = self.cfg.home / "regression"
        atomic_write_json(reg / "books.json", {"books": [self.book.book_id]})
        atomic_write_json(reg / "expected" / f"{self.book.book_id}.json", key)
        passed = {"decision": "PDF_READY", "state": "SUMMARY_PENDING"}
        for was, now, bad in ((key, passed, 0), (passed, key, 2)):
            atomic_write_json(reg / "expected" / f"{self.book.book_id}.json", was)
            with mock.patch.object(regress, "rebuild_copy", return_value=now):
                got = regress.run(self.cfg, log=lambda s: None)[self.book.book_id]
            self.assertEqual((len(got["differences"]), len(got["changes"])), (bad, 2 - bad))
