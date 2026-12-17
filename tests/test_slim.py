"""contrib/library/slim.py: a book is slimmed only when it is finished and the Drive copy has the same SHA-256,
not merely the same size; --apply with nothing selected refuses instead of claiming to trash; --book slims only
the book it names. Runs with --apply replace /usr/bin/trash (tests.test_slimmed_books.SLIM_WRAPPER): the Mac
Trash is never used."""

import contextlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SLIM = REPO / "contrib" / "library" / "slim.py"


class Slim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name)
        self.drive = ws / "drive"
        self.drive.mkdir()
        (ws / "library.toml").write_text(f'drive_pdfs = "{self.drive}"\ncache = "{ws}/cache"\n', encoding="utf-8")
        self.books = ws / "books"
        self.env = {**os.environ, "BOOKCAP_HOME": str(ws)}
        self.env.pop("LIBRARY_WORKSPACE", None)
        self.pdf = self.book("glass-orchard-0000aaaa", "PDF_READY")

    def tearDown(self):
        self.tmp.cleanup()

    def book(self, rec, state):
        d = self.books / rec / "output"
        d.mkdir(parents=True)
        pdf = d / "The Glass Orchard by A. Author.pdf"
        pdf.write_bytes(b"%PDF-1.7 invented " + rec.encode() + bytes(range(256)) * 4)
        (d.parent / "manifest.json").write_text(json.dumps({"state": state, "pdf": {"path": str(pdf)}}))
        return pdf

    def slim(self, *args):
        return subprocess.run(
            [sys.executable, str(SLIM), *args], capture_output=True, text=True, env=self.env, timeout=60
        )

    def test_same_size_other_file_is_not_the_book(self):
        data = bytearray(self.pdf.read_bytes())
        data[-1] ^= 0xFF  # same size, different content
        (self.drive / "Some Other Book.pdf").write_bytes(bytes(data))
        out = self.slim().stdout
        self.assertIn("glass-orchard-0000aaaa: SHA-256 differs from Drive copy Some Other Book.pdf", out)
        self.assertIn("total would go: 0.00 GB", out)
        self.assertIn("->  Some Other Book.pdf", self.slim("--size-only").stdout)  # the old, size-only match

    def test_identical_drive_copy_is_accepted(self):
        (self.drive / "The Glass Orchard by A. Author.pdf").write_bytes(self.pdf.read_bytes())
        self.assertIn("glass-orchard-0000aaaa  ->  The Glass Orchard by A. Author.pdf", self.slim().stdout)
        self.assertEqual(self.slim("--verify").returncode, 0)  # the old flag is still accepted

    def test_unfinished_book_is_never_slimmed(self):
        pdf = self.book("lantern-river-0000bbbb", "FAILED")
        (self.drive / "Lantern River.pdf").write_bytes(pdf.read_bytes())
        self.assertIn("lantern-river-0000bbbb: not finished (state FAILED)", self.slim().stdout)

    def test_apply_with_nothing_selected_refuses(self):
        r = self.slim("--apply")
        self.assertEqual(r.returncode, 2)
        self.assertIn("nothing was trashed", r.stderr)
        self.assertNotIn("total trashed", r.stdout)

    def test_damaged_manifest_and_missing_books_folder_are_explained(self):
        (self.books / "glass-orchard-0000aaaa" / "manifest.json").write_text('{"state": "PDF_RE')
        r = self.slim()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("glass-orchard-0000aaaa: manifest.json could not be read (JSONDecodeError", r.stdout)
        shutil.rmtree(self.books)
        r = self.slim()
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("bookcap books folder not found", r.stderr)


class SlimApply(unittest.TestCase):
    """slim.py --apply, with "trashed" paths moved into a folder of the test's own."""

    tearDown = Slim.tearDown
    book = Slim.book

    def setUp(self):
        Slim.setUp(self)
        from tests.test_slimmed_books import SLIM_WRAPPER

        self.trash = Path(self.tmp.name) / "trash"
        self.trash.mkdir()
        self.wrapper = Path(self.tmp.name) / "slimwrap.py"
        self.wrapper.write_text(SLIM_WRAPPER)
        self.rescan = self.book("glass-orchard-0000aaaa-rescan", "PDF_READY")
        for pdf, name in ((self.pdf, "The Glass Orchard"), (self.rescan, "The Glass Orchard rescan")):
            (self.drive / f"{name}.pdf").write_bytes(pdf.read_bytes())

    def apply(self, *args):
        return subprocess.run(
            [sys.executable, str(self.wrapper), str(self.trash), str(SLIM), *args, "--apply"],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
        )

    def slimmed(self):
        return sorted(p.parent.name for p in self.books.glob("*/drive_pdf.json"))

    def test_book_slims_only_the_record_it_names(self):
        """--book <record> also slimmed every record whose name starts with it (here its rescan), the path
        add-book takes after each upload."""
        r = self.apply("--book", "glass-orchard-0000aaaa")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.slimmed(), ["glass-orchard-0000aaaa"])
        self.assertTrue(self.rescan.is_file())
        self.assertFalse(self.pdf.exists())

    def test_an_epub_book_is_logged_as_an_epub(self):
        """An EPUB book keeps its EPUB on Drive; the log called it "PDF on Drive as X.epub"."""
        d = self.books / "lantern-river-0000bbbb" / "output"
        d.mkdir(parents=True)
        epub = d / "Lantern River by B. Author.epub"
        epub.write_bytes(b"PK invented epub " + bytes(range(256)) * 4)
        (d.parent / "manifest.json").write_text(json.dumps({"state": "PDF_READY", "pdf": {"path": str(epub)}}))
        (self.drive / "Lantern River.epub").write_bytes(epub.read_bytes())
        r = self.apply("--book", "lantern-river-0000bbbb")
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (self.books.parent / "SLIMMED.md").read_text()
        self.assertIn("lantern-river-0000bbbb", log)
        self.assertIn("EPUB on Drive as Lantern River.epub", log)
        self.assertNotIn("PDF on Drive", log)

    def test_a_prefix_must_fit_one_record(self):
        r = self.apply("--book", "glass-orchard")
        self.assertEqual(r.returncode, 1)
        self.assertIn(
            "glass-orchard fits 2 records (glass-orchard-0000aaaa, glass-orchard-0000aaaa-rescan); give the full",
            r.stderr,
        )
        self.assertIn("nothing was trashed", r.stderr)
        self.assertEqual((self.slimmed(), list(self.trash.iterdir())), ([], []))
        r = self.apply("--book", "glass-orchard-0000aaaa-res")  # fits one: still enough
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.slimmed(), ["glass-orchard-0000aaaa-rescan"])

    def test_a_book_a_bookcap_command_holds_is_left_for_later(self):
        from bookcap.util import file_lock

        with file_lock(self.books / "glass-orchard-0000aaaa" / "lock"):
            r = self.apply("--book", "glass-orchard-0000aaaa")
        # the named book was skipped: the run says so in its exit status, not only in its output
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("1 of the books named with --book were skipped", r.stderr)
        self.assertIn("glass-orchard-0000aaaa: a bookcap command is working on it; run slim.py again", r.stdout)
        self.assertEqual((self.slimmed(), list(self.trash.iterdir())), ([], []))
        self.assertEqual(self.apply("--book", "glass-orchard-0000aaaa").returncode, 0)
        self.assertEqual(self.slimmed(), ["glass-orchard-0000aaaa"])

    def test_the_marker_is_written_whole_or_not_at_all(self):
        """drive_pdf.json was written in place: a run stopped part way left a partial marker, which later runs
        took as "already slimmed" and never rewrote. Now a stopped write leaves no marker and nothing trashed."""
        import runpy

        size = self.pdf.stat().st_size
        sys.modules.pop("settings", None)  # (read again from this test's library.toml)
        with (
            mock.patch.dict(os.environ, self.env),
            mock.patch.object(sys, "argv", [str(SLIM), "--book", "glass-orchard-0000aaaa", "--apply"]),
            mock.patch("os.replace", side_effect=OSError("disk full")),  # the write stops before it completes
            mock.patch("subprocess.run", side_effect=AssertionError("nothing may be trashed")),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(OSError),
        ):
            runpy.run_path(str(SLIM), run_name="__main__")
        sys.modules.pop("settings", None)
        book = self.books / "glass-orchard-0000aaaa"
        self.assertEqual(sorted(p.name for p in book.iterdir()), ["lock", "manifest.json", "output"])
        self.assertEqual(self.apply("--book", "glass-orchard-0000aaaa").returncode, 0)  # the next run slims it
        marker = json.loads((book / "drive_pdf.json").read_text())
        self.assertEqual((marker["name"], marker["size"]), ("The Glass Orchard.pdf", size))


class SlimKeepsLibraryInputs(unittest.TestCase):
    """After upload-then-slim (add-book's flow) every book still builds into the same library file: an EPUB
    book from its kept "Full Text draft" Markdown, a PDF book from its PDF on Drive."""

    def setUp(self):
        from tests.test_library_build import epub_markdown, record, sentence

        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        self.drive = self.ws / "drive"
        self.drive.mkdir()
        self.trash = self.ws / "trash"
        self.trash.mkdir()
        (self.ws / "library.toml").write_text(
            f'drive_pdfs = "{self.drive}"\ncache = "{self.ws}/cache"\nowner = "Tester"\n', encoding="utf-8"
        )
        self.books = self.ws / "books"
        self.books.mkdir()
        os.environ["BOOKCAP_HOME"] = str(self.ws)
        os.environ.pop("LIBRARY_WORKSPACE", None)
        sys.path.insert(0, str(REPO / "contrib" / "library"))
        self.modules()
        epub = record(
            self.books,
            "glass-orchard-0000cccc",
            "SUMMARY_PENDING",
            {"type": "epub", "title": "The Glass Orchard", "author": "A. Author"},
            **{"output__Full Text draft - The Glass Orchard by A. Author.md": epub_markdown(True)},
        )
        book = epub / "output" / "The Glass Orchard by A. Author.epub"
        book.write_bytes(b"PK invented epub " + bytes(range(256)))
        (epub / "work").mkdir()
        (epub / "work" / "epub_text.json").write_text("{}")
        man = json.loads((epub / "manifest.json").read_text())
        man["pdf"] = {"path": str(book)}
        (epub / "manifest.json").write_text(json.dumps(man))
        shutil.copy(book, self.drive / book.name)
        self.pdf = None
        if shutil.which("pdftotext"):
            from tests.test_ocr_pdf import make_text_pdf

            pages = {"pages": [{"index": i} for i in range(1, 4)]}
            structure = {"divisions": [{"title": "Chapter 1", "kind": "chapter", "pdf_page": 1}]}
            d = record(
                self.books,
                "lantern-river-0000aaaa",
                "PDF_READY",
                {"type": "pdf", "title": "Lantern River", "author": "B. Author"},
                **{"pages.json": pages, "output__structure.json": structure, "output__SUMMARY_HANDOFF.md": "x"},
            )
            self.pdf = d / "output" / "Lantern River by B. Author.pdf"
            make_text_pdf(self.pdf, [sentence(i) for i in range(1, 4)])
            man = json.loads((d / "manifest.json").read_text())
            man["pdf"] = {"path": str(self.pdf)}
            (d / "manifest.json").write_text(json.dumps(man))
            shutil.copy(self.pdf, self.drive / self.pdf.name)

    def tearDown(self):
        os.environ.pop("BOOKCAP_HOME", None)
        for m in ("settings", "build_library", "slim"):
            sys.modules.pop(m, None)
        self.tmp.cleanup()

    def modules(self):
        for m in ("settings", "build_library", "slim"):
            sys.modules.pop(m, None)
        self.bl = importlib.import_module("build_library")
        self.slim = importlib.import_module("slim")

    def build(self):
        self.modules()
        err = io.StringIO()
        with (
            mock.patch.object(self.bl, "have_read", return_value=[]),
            mock.patch.object(self.bl, "notes_by_file", return_value={}),
            contextlib.redirect_stderr(err),
        ):
            self.bl.main()
        text = self.ws / "cache" / "build" / "Drive" / "Text"
        return err.getvalue(), {p.name: p.read_text() for p in text.iterdir()}

    def fake_trash(self, cmd, *a, **k):
        if cmd[0] != "/usr/bin/trash":
            return subprocess.run(cmd, *a, **k)
        for i, p in enumerate(cmd[1:]):
            shutil.move(p, self.trash / f"{i}-{Path(p).name}")
        return subprocess.CompletedProcess(cmd, 0)

    def test_slimmed_books_build_the_same_library_files(self):
        log, before = self.build()
        self.assertIn(f"{1 + bool(self.pdf)} books", log)
        self.modules()
        with (
            mock.patch.object(self.slim.subprocess, "run", side_effect=self.fake_trash),
            mock.patch.object(sys, "argv", ["slim.py", "--all", "--apply"]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.slim.main()
        trashed = sorted(p.name.split("-", 1)[1] for p in self.trash.iterdir())
        self.assertIn("The Glass Orchard by A. Author.epub", trashed)
        self.assertNotIn("Full Text draft - The Glass Orchard by A. Author.md", trashed)
        self.assertTrue((self.books / "glass-orchard-0000cccc" / "drive_pdf.json").exists())
        if self.pdf:
            self.assertIn(self.pdf.name, trashed)  # the PDF book's PDF is read from Drive from now on
            self.assertIn("SUMMARY_HANDOFF.md", trashed)
        log, after = self.build()
        self.assertNotIn("SKIPPED", log)
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
