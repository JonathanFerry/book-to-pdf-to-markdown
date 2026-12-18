"""`bookcap redo --stage acquire` on a PDF, EPUB or photo book reads its source again (only an Apple Books
capture is pointed at `recapture`), and a photo book's order file or printed page range can be changed
after it is registered, as the add-photos refusal says. The pipeline itself is stubbed: no OCR runs."""

from __future__ import annotations

import contextlib
import io
from unittest import mock

from PIL import Image

from bookcap import cli, library, native
from bookcap.pipeline import Pipeline
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


class RedoSourceOptions(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(native, "is_macos", return_value=True))  # converting needs macOS
        self.runs = []
        self.enterContext(mock.patch.object(Pipeline, "run", lambda p, until="": self.runs.append(p) or "PDF_READY"))
        self.photos = self.tmp / "photos"
        self.photos.mkdir()
        for k in range(3):
            Image.new("L", (40, 60), 200 + k).save(self.photos / f"IMG_{k}.png")
        self.order = self.tmp / "order.txt"
        self.order.write_text("IMG_2.png\nIMG_0.png\nIMG_1.png\n")

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def photo_book(self):
        code, out = self.cli(
            "add-photos", str(self.photos), "--title", "The Glass Orchard", "--expected-range", "1", "3"
        )
        self.assertEqual(code, 0, out)
        return library.resolve(self.cfg, "the-glass-orchard")

    def test_registered_photo_book_gets_an_order_file_the_way_the_refusal_says(self):
        b = self.photo_book()
        code, out = self.cli(
            "add-photos", str(self.photos), "--title", "The Glass Orchard", "--order-file", str(self.order)
        )
        self.assertEqual(code, 2)
        self.assertIn(f"`bin/bookcap redo {b.book_id} --stage acquire --order-file FILE`", out)
        b.m["stages"]["acquire"] = {"status": "done"}
        b.m["suspects"].append({"kind": "order_uncertain", "severity": "review", "detail": "x", "stage": "acquire"})
        b.save()
        code, out = self.cli(
            "redo", b.book_id, "--stage", "acquire", "--order-file", str(self.order), "--expected-range", "1", "4"
        )
        self.assertEqual(code, 0, out)
        b = library.resolve(self.cfg, b.book_id)
        self.assertEqual(b.m["options"]["order_file"], str(self.order.resolve()))
        self.assertEqual(b.m["options"]["expected_printed_range"], [1, 4])
        self.assertEqual(b.m["stages"]["acquire"]["status"], "pending")
        self.assertEqual(len(self.runs), 1)
        # registering the same source with the same order file is now the same job, not a clash
        code, out = self.cli(
            "add-photos", str(self.photos), "--title", "The Glass Orchard", "--order-file", str(self.order)
        )
        self.assertEqual(code, 0, out)
        self.assertIn("already registered", out)
        code, out = self.cli("redo", b.book_id, "--stage", "acquire", "--order-file", "off")
        self.assertEqual(code, 0, out)
        self.assertNotIn("order_file", library.resolve(self.cfg, b.book_id).m["options"])

    def test_photo_options_need_the_acquire_stage_and_a_photo_book(self):
        b = self.photo_book()
        code, out = self.cli("redo", b.book_id, "--stage", "ocr", "--order-file", str(self.order))
        self.assertEqual(code, 2)
        self.assertIn("use it with --stage acquire", out)
        code, out = self.cli("redo", b.book_id, "--stage", "acquire", "--order-file", str(self.tmp / "nope.txt"))
        self.assertEqual(code, 2)
        self.assertIn("no such file", out)
        code, out = self.cli("redo", b.book_id, "--stage", "acquire", "--expected-range", "5", "2")
        self.assertEqual(code, 2)
        self.assertNotIn("order_file", library.resolve(self.cfg, b.book_id).m["options"])
        pdf = self.tmp / "orchard.pdf"
        make_text_pdf(pdf, ["A page of ordinary text, long enough to count as a page of text."])
        p, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Lantern River"})
        code, out = self.cli("redo", p.book_id, "--stage", "acquire", "--expected-range", "1", "2")
        self.assertEqual(code, 2)
        self.assertIn("--expected-range is for a photo book", out)
        self.assertEqual(self.runs, [])

    def test_acquire_redo_reads_a_pdf_again_and_points_a_capture_to_recapture(self):
        pdf = self.tmp / "orchard.pdf"
        make_text_pdf(pdf, ["A page of ordinary text, long enough to count as a page of text."])
        p, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Lantern River"})
        code, out = self.cli("redo", p.book_id, "--stage", "acquire")
        self.assertEqual(code, 0, out)
        self.assertNotIn("recapture", out)
        self.assertEqual(len(self.runs), 1)
        s, _ = library.register(self.cfg, {"type": "sim", "title": "Simulated", "path": str(self.tmp)})
        code, out = self.cli("redo", s.book_id, "--stage", "acquire")
        self.assertEqual(code, 2)
        self.assertIn(f"`bookcap recapture {s.book_id} --from N`", out)

    def test_reading_the_source_again_drops_the_last_reads_flags(self):
        b = self.photo_book()
        b.m["suspects"] = [
            {"kind": "order_uncertain", "severity": "review", "detail": "old", "stage": "acquire"},
            {"kind": "ocr_low", "severity": "warn", "detail": "kept", "stage": "ocr"},
        ]
        b.save()
        pl = Pipeline(self.cfg, b, log=lambda s: None)
        with mock.patch.object(Pipeline, "_acquire_photos", lambda self, st: None):
            pl.stage_acquire({})
        self.assertEqual([s["detail"] for s in b.m["suspects"]], ["kept"])

    # Registration checks: inputs that can only fail later are refused when given; an order file's stray or
    # missing names are warned about.
    def test_order_file_names_checked_against_the_folder(self):
        self.order.write_text("IMG_2.png\nIMG_9999.png\nIMG_0.png\n")
        code, out = self.cli(
            "add-photos", str(self.photos), "--title", "The Glass Orchard", "--order-file", str(self.order)
        )
        self.assertEqual(code, 0, out)
        self.assertIn("warning: the order file names photo(s) not in", out)
        self.assertIn("IMG_9999.png", out)
        self.assertIn("warning: photo(s) not in the order file go to the end of the book: IMG_1.png", out)
        b = library.resolve(self.cfg, "the-glass-orchard")
        none = self.tmp / "none.txt"
        none.write_text("img-a.jpeg\nimg-b.jpeg\n")
        b.m["stages"]["acquire"] = {"status": "done"}
        b.save()
        code, out = self.cli("redo", b.book_id, "--stage", "acquire", "--order-file", str(none))
        self.assertEqual(code, 2)
        self.assertIn("the order file names none of the 3 photos", out)
        self.assertEqual(library.resolve(self.cfg, b.book_id).m["options"]["order_file"], str(self.order.resolve()))

    def test_order_file_that_matches_nothing_or_is_missing_is_refused(self):
        none = self.tmp / "none.txt"
        none.write_text("IMG_0.jpg#left\n")
        for f, why in ((none, "names none of the 3 photos"), (self.tmp / "gone.txt", "order file not found")):
            code, out = self.cli("add-photos", str(self.photos), "--title", "The Glass Orchard", "--order-file", str(f))
            self.assertEqual(code, 2)
            self.assertIn(why, out)
        self.assertEqual(library.all_books(self.cfg), [])

    def test_empty_photo_folder_and_non_epub_are_refused(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        code, out = self.cli("add-photos", str(empty), "--title", "The Glass Orchard")
        self.assertEqual(code, 2)
        self.assertIn("no photos in", out)
        fake = self.tmp / "orchard.epub"
        fake.write_text("not a zip")
        code, out = self.cli("add-epub", str(fake), "--title", "The Glass Orchard")
        self.assertEqual(code, 2)
        self.assertIn("is not an EPUB (an EPUB is a zip file)", out)
        self.assertEqual(library.all_books(self.cfg), [])

    def test_range_example_fits_the_flag(self):
        code, out = self.cli(
            "add-photos", str(self.photos), "--title", "The Glass Orchard", "--expected-range", "5", "2"
        )
        self.assertEqual(code, 2)
        self.assertIn("(for example: --expected-range 1 240)", out)

    def test_a_refused_redo_saves_none_of_its_options(self):
        """Options were saved one by one, before the checks that can refuse: a refused redo still left
        --ocr-passes and --labels-last in the manifest for the next run."""
        b = self.photo_book()
        b.m["stages"]["acquire"] = {"status": "done"}
        b.save()
        before = b.manifest_path.read_bytes()
        for args, why in (
            (["--stage", "ocr", "--expected-range", "1", "12"], "use it with --stage acquire"),
            (["--stage", "acquire", "--order-file", str(self.tmp / "gone.txt")], "no such file"),
            (["--stage", "ocr", "--ocr-corrections", str(self.tmp / "gone.json")], "wants a JSON list file"),
            (["--stage", "ocr", "--clean-scan"], "is for a rescanned PDF"),
        ):
            with self.subTest(args=args):
                code, out = self.cli("redo", b.book_id, "--ocr-passes", "3", "--labels-last", "on", *args)
                self.assertEqual(code, 2, out)
                self.assertIn(why, out)
                self.assertEqual(b.manifest_path.read_bytes(), before)
        self.assertEqual(self.runs, [])
        code, out = self.cli("redo", b.book_id, "--stage", "ocr", "--ocr-passes", "3", "--labels-last", "on")
        self.assertEqual(code, 0, out)
        opts = library.resolve(self.cfg, b.book_id).m["options"]
        self.assertEqual((opts["ocr_passes"], opts["labels_last"]), (3, True))
