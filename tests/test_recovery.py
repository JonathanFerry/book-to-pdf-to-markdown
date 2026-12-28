"""Interrupted, failed and held books, through the real pipeline on any system (`tests/portable.py`).

A run can stop anywhere: the Mac sleeps, the process is killed, a tool fails, the operator has to decide. What must
hold afterwards: finished work is kept and not done again, unfinished work is done, and a book is PDF_READY only
when its checks passed on the files that are there now."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
from pathlib import Path
from unittest import mock

from bookcap import cli, native, validate
from bookcap.capture.sim import Faults, SimCrash
from bookcap.pipeline import Pipeline
from bookcap.util import BookcapError, LockBusy, TransientError, read_json, read_jsonl, sha256_file
from tests.portable import PortablePipeline, needs_pdf_tools

STAGES = ["acquire", "ocr", "analyze", "pdf", "validate", "structure", "text"]


class Killed(BaseException):
    """The process ends here (as SIGKILL or a power cut would end it): nothing may catch it and tidy up."""


def quiet(fn, *args):
    """Run a CLI command, return (exit code, what it printed)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = fn(*args)
    return code, out.getvalue()


@needs_pdf_tools
class KilledRun(PortablePipeline):
    def test_killed_in_any_stage_then_run_again(self):
        """The stages before the kill are not run again, the others are, and the result is a complete book."""
        self.stand_ins()
        for k, stage in enumerate(STAGES):
            with self.subTest(stage):
                book = self.pdf_book(f"{stage}.pdf", f"Killed in {stage}", image_only={k % 3})
                with mock.patch.object(Pipeline, f"stage_{stage}", side_effect=Killed), self.assertRaises(Killed):
                    self.pipeline(book).run()
                after = self.reopen(book)
                self.assertEqual([s for s in STAGES if after.stage_done(s)], STAGES[:k])
                self.assertNotIn(after.state, ("PDF_READY", "FAILED", "COMPLETE"))
                self.assertEqual(self.pipeline(after).run(), "PDF_READY")
                self.assertEqual(
                    [after.m["stages"][s]["attempts"] for s in STAGES], [1] * k + [2] + [1] * (len(STAGES) - k - 1)
                )
                self.assertTrue(after.m["pdf"]["verify"]["ok"])

    def test_killed_while_pages_are_read_keeps_those_already_read(self):
        self.cfg.limits.max_ocr_workers = 1
        apple = self.stand_ins()
        book = self.pdf_book(image_only={0, 1, 2})

        def kill(image):
            if image.stem == "page_0003":
                raise Killed

        apple.before_read = kill
        with self.assertRaises(Killed):
            self.pipeline(book).run()
        self.assertEqual(apple.read, ["page_0001.png", "page_0002.png"])
        self.assertFalse(self.reopen(book).stage_done("ocr"))
        apple.before_read, apple.read = lambda image: None, []
        self.assertEqual(self.pipeline(self.reopen(book)).run(), "PDF_READY")
        self.assertEqual(apple.read, ["page_0003.png"])

    def test_killed_between_moving_the_pdf_and_recording_it(self):
        """The file is recognised as the book's own: the next run neither keeps it as a stranger's file nor
        writes an "(r2)" beside it."""
        self.stand_ins()
        book = self.pdf_book()
        real, manifest, on_disk = os.replace, book.root / "manifest.json", []

        def move_then_die(src, dst):
            real(src, dst)
            if Path(dst).parent == book.output_dir and Path(dst).suffix == ".pdf":
                on_disk.append(manifest.read_bytes())
                raise Killed

        with mock.patch("bookcap.pipeline.os.replace", move_then_die), self.assertRaises(Killed):
            self.pipeline(book).run()
        manifest.write_bytes(on_disk[0])  # a killed process saves nothing on its way out
        after = self.reopen(book)
        self.assertIn("searchable_pdf", after.m["artifacts_pending"])
        self.assertEqual(self.pipeline(after).run(), "PDF_READY")
        self.assertNotIn("artifacts_pending", after.m)
        self.assertEqual([p.name for p in after.output_dir.glob("*.pdf")], ["Demo Book by A. Tester.pdf"])


@needs_pdf_tools
class ChangedFiles(PortablePipeline):
    def test_a_damaged_pdf_is_rebuilt_and_verified_again(self):
        self.stand_ins()
        book = self.pdf_book()
        self.assertEqual(self.pipeline(book).run(), "PDF_READY")
        pdf = Path(book.m["artifacts"]["searchable_pdf"]["path"])
        good = sha256_file(pdf)
        for damage in ("truncated", "deleted"):
            with self.subTest(damage):
                pdf.write_bytes(pdf.read_bytes()[:500]) if damage == "truncated" else pdf.unlink()
                again = self.reopen(book)
                with mock.patch.object(validate, "evaluate", wraps=validate.evaluate) as checked:
                    self.assertEqual(self.pipeline(again).run(), "PDF_READY")
                checked.assert_called_once()
                now = Path(again.m["artifacts"]["searchable_pdf"]["path"])
                self.assertEqual(sha256_file(now), good)
                self.assertEqual(again.m["stages"]["acquire"]["attempts"], 1)  # the source isn't read again
                pdf = now

    def test_a_finished_book_is_left_alone(self):
        apple = self.stand_ins()
        book = self.pdf_book(image_only={1})
        self.pipeline(book).run()
        before = {k: a["sha256"] for k, a in book.m["artifacts"].items()}
        apple.read = []
        again = self.reopen(book)
        self.assertEqual(self.pipeline(again).run(), "PDF_READY")
        self.assertEqual(apple.read, [])
        self.assertEqual({k: a["sha256"] for k, a in again.m["artifacts"].items()}, before)
        self.assertEqual({s: again.m["stages"][s]["attempts"] for s in STAGES}, dict.fromkeys(STAGES, 1))

    def test_a_source_changed_since_it_was_added_is_not_converted(self):
        self.stand_ins()
        book = self.pdf_book()
        self.pdf("demo.pdf", pages=2)  # another file under the same name
        self.assertEqual(self.pipeline(book).run(), "FAILED")
        self.assertIn("changed", book.m["failures"][-1]["error"])
        self.assertFalse(book.m.get("artifacts"))


@needs_pdf_tools
class HeldBook(PortablePipeline):
    def resume(self, book):
        with mock.patch.object(cli, "Pipeline", lambda cfg, b, *a, **k: Pipeline(cfg, b, log=lambda s: None)):
            return quiet(cli.cmd_resume, self.cfg, argparse.Namespace(book=book.book_id, until=None))

    def test_low_disk_pauses_and_resume_finishes(self):
        self.stand_ins()
        book = self.pdf_book()
        with mock.patch("bookcap.config.free_disk_bytes", return_value=0):
            self.assertEqual(self.pipeline(book).run(), "PAUSED")
        self.assertEqual(self.pipeline(self.reopen(book)).run(), "PAUSED")  # a plain run doesn't lift a pause
        self.assertIn("free disk space", self.reopen(book).m["recovery"]["reason"])
        self.resume(book)
        self.assertEqual(self.reopen(book).state, "PDF_READY")

    def test_a_failed_book_is_retried_only_when_asked(self):
        self.stand_ins()
        book = self.pdf_book()
        with mock.patch.object(Pipeline, "stage_pdf", side_effect=OSError("disk error")):
            self.assertEqual(self.pipeline(book).run(), "FAILED")
        failed = self.reopen(book)
        self.assertEqual((failed.m["failures"][-1]["stage"], failed.stage_done("pdf")), ("pdf", False))
        self.assertIn("OSError: disk error", failed.m["failures"][-1]["error"])
        self.assertEqual(self.pipeline(failed).run(), "FAILED")
        self.resume(book)
        done = self.reopen(book)
        self.assertEqual(done.state, "PDF_READY")
        self.assertEqual(done.m["stages"]["ocr"]["attempts"], 1)

    def test_languages_changed_half_way_stop_the_book_until_it_is_read_again(self):
        """Pages read in one language setting are never mixed with pages read in another."""
        apple = self.stand_ins()
        book = self.pdf_book(image_only={1})
        with mock.patch.object(Pipeline, "stage_pdf", side_effect=Killed), self.assertRaises(Killed):
            self.pipeline(book).run()
        self.cfg.ocr_languages = "de-DE"
        held = self.reopen(book)
        self.assertEqual(self.pipeline(held).run(), "PAUSED")
        self.assertEqual(held.m["recovery"]["code"], "ocr_settings")
        self.assertIn("--stage ocr", held.m["recovery"]["instructions"])
        apple.read = []
        held.leave_hold("test: read again")
        held.reset_stage("ocr")
        self.assertEqual(self.pipeline(held).run(), "PDF_READY")
        self.assertIn("page_0002.png", apple.read)
        self.assertEqual(held.m["stages"]["ocr"]["languages"], "de-DE")

    def test_a_protected_pdf_is_skipped_for_good(self):
        import pikepdf

        self.stand_ins()
        path = self.pdf("locked.pdf")
        with pikepdf.open(path, allow_overwriting_input=True) as pdf:
            pdf.save(path, encryption=pikepdf.Encryption(owner="test-owner", user="test-user"))
        from bookcap import library

        src = {"type": "pdf", "path": str(path), "title": "Locked", "author": "A. Tester"}
        book, _ = library.register(self.cfg, src)
        self.assertEqual(self.pipeline(book).run(), "SKIPPED")
        self.assertEqual(self.pipeline(self.reopen(book)).run(), "SKIPPED")
        self.assertFalse(list(book.output_dir.glob("*.pdf")) if book.output_dir.exists() else [])


@needs_pdf_tools
class FailingTools(PortablePipeline):
    def test_an_unreadable_page_is_a_transient_error_never_an_empty_page(self):
        apple = self.stand_ins()
        book = self.pdf_book(image_only={1})
        apple.before_read = lambda image: "Vision error" if image.stem == "page_0002" else None
        with self.assertRaisesRegex(TransientError, "OCR failed on 1 image"):
            self.pipeline(book).run()
        after = self.reopen(book)
        self.assertFalse(after.stage_done("ocr"))
        self.assertFalse(after.m.get("artifacts"))

    def test_a_reading_that_was_never_written_is_an_error(self):
        """Vision reports success but its result file isn't there."""
        self.stand_ins()
        book = self.pdf_book(image_only={1})
        with mock.patch.object(native, "ocr_batch", lambda jobs, *a, **k: [{"ok": True}] * len(jobs)):
            self.assertEqual(self.pipeline(book).run(), "FAILED")
        self.assertIn("OCR result missing", book.m["failures"][-1]["error"])

    def test_pdfkit_that_cannot_open_the_result_stops_the_book(self):
        self.stand_ins()
        book = self.pdf_book()
        with mock.patch.object(native, "pdfcheck", side_effect=BookcapError("cannot open")):
            self.assertEqual(self.pipeline(book).run(), "NEEDS_REVIEW")
        self.assertIn("PDFKit could not open the PDF", " ".join(book.m["validation"]["blocking"]))


@needs_pdf_tools
class IncompleteCapture(PortablePipeline):
    def reader(self, reader):
        return {"driver_factory": lambda book: reader}

    def test_killed_mid_capture_then_resumed(self):
        book, _, reader = self.screen_book(8, faults=Faults(crash_at_press={9}))
        with self.assertRaises(SimCrash):
            self.pipeline(book, **self.reader(reader)).run()
        saved = {r["seq"]: r["sha256"] for r in read_jsonl(book.captures_journal)}
        self.assertTrue(0 < len(saved) < 8)
        after = self.reopen(book)
        self.assertEqual(after.state, "CAPTURING")
        reader.faults.crash_at_press.clear()
        self.assertEqual(self.pipeline(after, **self.reader(reader)).run(), "PDF_READY")
        now = {r["seq"]: r["sha256"] for r in read_jsonl(book.captures_journal)}
        self.assertEqual(sorted(now), list(range(1, 9)))
        self.assertEqual({k: now[k] for k in saved}, saved)  # what was saved is still what is there
        self.assertEqual(len(read_json(after.root / "pages.json")["pages"]), 8)

    def test_a_locked_screen_pauses_and_never_ends_the_book(self):
        book, _, reader = self.screen_book(8, faults=Faults(locked_at={7}))
        self.assertEqual(self.pipeline(book, **self.reader(reader)).run(), "PAUSED")
        held = self.reopen(book)
        self.assertNotEqual((held.m["capture"].get("end") or {}).get("verified"), True)
        self.assertFalse(held.stage_done("acquire") or held.m.get("artifacts"))
        reader.locked = False
        reader.faults.locked_at.clear()
        held.leave_hold("test: unlocked")
        self.assertEqual(self.pipeline(held, **self.reader(reader)).run(), "PDF_READY")
        self.assertEqual(len(read_jsonl(held.captures_journal)), 8)

    def test_an_end_that_was_not_proven_needs_review(self):
        """The screens are all there and the PDF is sound, but nothing proves the last one is the last."""
        book, _, reader = self.screen_book()
        self.pipeline(book, **self.reader(reader)).run(until="CAPTURED_ONLY")
        book.m["capture"]["end"]["verified"] = False
        book.save()
        self.assertEqual(self.pipeline(book, **self.reader(reader)).run(), "NEEDS_REVIEW")
        self.assertIn("end of book not proven", " ".join(book.m["validation"]["blocking"]))

    def test_the_recheck_finds_pages_after_a_false_end(self):
        book, apple, reader = self.screen_book(6)
        self.assertEqual(self.pipeline(book, **self.reader(reader)).run(), "PDF_READY")
        from bookcap.capture.sim import SimReader, make_text_screens

        screens, texts = make_text_screens(8, size=(900, 1200), seed=5)
        apple.show_screens(texts, (900, 1200))
        longer = SimReader(screens, Faults(), start_index=5)
        self.assertEqual(self.pipeline(book, **self.reader(longer)).recheck_end(), "more pages")
        after = self.reopen(book)
        self.assertEqual((after.state, len(read_json(after.root / "pages.json")["pages"])), ("PDF_READY", 8))

    def test_the_recheck_that_cannot_look_changes_nothing(self):
        book, _, reader = self.screen_book(4)
        self.assertEqual(self.pipeline(book, **self.reader(reader)).run(), "PDF_READY")
        from bookcap.capture.driver import Preflight

        with mock.patch.object(reader, "preflight", lambda: Preflight(False, ["the screen is locked"], [], {})):
            self.assertEqual(self.pipeline(book, **self.reader(reader)).recheck_end(), "needs attention")
        after = self.reopen(book)
        self.assertEqual(after.state, "PDF_READY")
        self.assertIn("the screen is locked", after.m["capture"]["end_recheck"]["reason"])

    def test_two_captures_never_share_the_screen(self):
        from bookcap.util import file_lock

        book, _, reader = self.screen_book(4)
        with file_lock(self.cfg.gui_lock), self.assertRaises(LockBusy):
            self.pipeline(book, **self.reader(reader)).run()
        self.assertEqual(reader.presses, 0)
        self.assertFalse(read_jsonl(book.captures_journal))

    def test_recapture_keeps_the_screens_before_it(self):
        book, _, reader = self.screen_book(6)
        self.pipeline(book, **self.reader(reader)).run()
        ask = lambda n: argparse.Namespace(book=book.book_id, from_screen=n)  # noqa: E731
        for n in (1, 8):  # the first screen has nothing before it to check against; there is no 7th
            with self.subTest(n), self.assertRaises(BookcapError):
                cli.cmd_recapture(self.cfg, ask(n))
        files = sorted(p.name for p in (book.root / "captures").glob("*.png"))
        quiet(cli.cmd_recapture, self.cfg, ask(4))
        after = self.reopen(book)
        self.assertEqual([r["seq"] for r in read_jsonl(after.captures_journal)], [1, 2, 3])
        self.assertEqual(sorted(p.name for p in (book.root / "captures").glob("*.png")), files)  # none deleted
        self.assertEqual((after.state, "end" in after.m["capture"]), ("CAPTURING", False))
        self.assertEqual(self.pipeline(after, **self.reader(reader)).run(), "PDF_READY")
        self.assertEqual(len(read_jsonl(after.captures_journal)), 6)


@needs_pdf_tools
class Approval(PortablePipeline):
    """`bookcap accept`: the operator accepts the problems shown, and only those."""

    def accept(self, book, note="looked at the page"):
        with mock.patch.object(cli, "Pipeline", lambda cfg, b, *a, **k: Pipeline(cfg, b, log=lambda s: None)):
            return quiet(cli.cmd_accept, self.cfg, argparse.Namespace(book=book.book_id, note=note, until=None))

    def held_book(self):
        """Its second page is a picture of text in which OCR read nothing: ink without text."""
        apple = self.stand_ins()
        apple.pages[1]["lines"] = []
        book = self.pdf_book(image_only={1})
        self.assertEqual(self.pipeline(book).run(), "NEEDS_REVIEW")
        self.assertTrue(book.m["validation"]["blocking_keys"])
        return apple, book

    def test_a_held_book_stays_held_until_it_is_accepted(self):
        _, book = self.held_book()
        self.assertEqual(self.pipeline(self.reopen(book)).run(), "NEEDS_REVIEW")
        self.assertNotIn("full_text_draft", self.reopen(book).m["artifacts"])
        code, said = self.accept(book)
        done = self.reopen(book)
        self.assertEqual(done.state, "PDF_READY")
        keys = done.m["validation"]["blocking_keys"]
        self.assertIn(f"accepting {len(keys)} problem(s)", said)
        kept = done.m["options"]["accepted_flags"]
        self.assertEqual(sorted(kept), sorted(keys))
        self.assertEqual({v["note"] for v in kept.values()}, {"looked at the page"})
        self.assertTrue(all(v["problem"] for v in kept.values()))  # what was accepted, in words

    def test_only_a_book_waiting_for_review_can_be_accepted(self):
        self.stand_ins()
        book = self.pdf_book()
        for state in ("PENDING", "PDF_READY"):
            with self.subTest(state), self.assertRaisesRegex(BookcapError, f"book is {state}"):
                self.accept(book)
            self.pipeline(book).run()

    def test_an_accepted_problem_is_not_asked_again_but_a_new_one_is(self):
        apple, book = self.held_book()
        self.accept(book)
        again = self.reopen(book)
        again.reset_stage("validate")
        again.transition("VALIDATING", "test: validate again", force=True)
        self.assertEqual(self.pipeline(again).run(), "PDF_READY")
        self.assertTrue(again.m["validation"]["accepted_earlier"])
        with mock.patch.object(native, "pdfcheck", side_effect=BookcapError("cannot open")):
            again.reset_stage("validate")
            again.transition("VALIDATING", "test: a new problem", force=True)
            self.assertEqual(self.pipeline(again).run(), "NEEDS_REVIEW")
        blocking = " ".join(again.m["validation"]["blocking"])
        self.assertIn("PDFKit could not open", blocking)
        self.assertNotIn("ink", blocking)

    def test_redoing_a_later_stage_does_not_lift_the_stop(self):
        _, book = self.held_book()
        held = self.reopen(book)
        held.reset_stage("structure")
        held.transition("VALIDATING", "test: structure again", force=True)
        self.assertEqual(self.pipeline(held).run(), "NEEDS_REVIEW")
