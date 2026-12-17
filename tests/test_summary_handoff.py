"""The summary hand-off is the owner's own workflow (contrib/bookcap_contrib/handoff.py) and is off unless
config.toml says `summary_handoff = true`. Off, a converted book ends at PDF_READY with no
SUMMARY_HANDOFF.md and no summary-framework fields in its Markdown; on, it ends at SUMMARY_PENDING with
both, as before. `summary record` locks the book, refuses a book that is not finished and stores the
summary's absolute path. The books here are generated text PDFs."""

from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
from types import SimpleNamespace

from bookcap import cli, hints, library, native
from bookcap.config import load_config
from bookcap.pipeline import Pipeline
from bookcap.util import BookcapError, LockBusy
from bookcap_contrib import cli as contrib_cli, handoff
from tests.helpers import PARAGRAPHS, TempWorkspace
from tests.test_ocr_pdf import make_text_pdf

SUMMARY = "---\ndoc_type: book_summary\n---\n\n# A summary\n"


class Config(TempWorkspace):
    def write(self, text: str):
        self.cfg.home.mkdir(parents=True, exist_ok=True)
        (self.cfg.home / "config.toml").write_text(text, encoding="utf-8")
        return load_config()

    def test_off_by_default_and_turned_on_in_config_toml(self):
        self.assertFalse(self.cfg.summary_handoff)
        self.assertEqual(self.cfg.end_state, "PDF_READY")
        on = self.write("summary_handoff = true\n")
        self.assertTrue(on.summary_handoff)
        self.assertEqual(on.end_state, "SUMMARY_PENDING")
        with self.assertRaises(BookcapError) as cm:
            self.write('summary_handoff = "yes"\n')
        self.assertIn("summary_handoff", str(cm.exception))


class EndState(TempWorkspace):
    def book(self, title: str):
        src = self.tmp / f"{title}.pdf"
        make_text_pdf(src, [f"Page {i + 1}. " + " ".join(PARAGRAPHS[i : i + 3]) for i in range(4)])
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(src), "title": title, "author": "Tester"})
        return b

    def run_book(self, title: str):
        b = self.book(title)
        st = Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        return b, st, Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()

    def test_without_the_hand_off_a_book_ends_at_pdf_ready(self):
        if not native.is_macos():
            self.skipTest("needs macOS PDFKit")
        b, st, md = self.run_book("Plain")
        self.assertEqual(st, "PDF_READY", b.m.get("validation"))
        self.assertFalse((b.root / "output" / "SUMMARY_HANDOFF.md").exists())
        self.assertNotIn("framework:", md)
        self.assertNotIn("bookcap produce", md)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(contrib_cli.main(["summary", "prepare", b.book_id]), 2)
        self.assertIn("summary_handoff = true", err.getvalue())

    def test_with_the_hand_off_a_book_ends_at_summary_pending(self):
        if not native.is_macos():
            self.skipTest("needs macOS PDFKit")
        self.cfg.summary_handoff = True
        b, st, md = self.run_book("Owner")
        self.assertEqual(st, "SUMMARY_PENDING", b.m.get("validation"))
        self.assertIn("bin/bookcap summary record", (b.root / "output" / "SUMMARY_HANDOFF.md").read_text())
        self.assertIn('framework: "summary-framework 3.2"', md)
        # recording the approved summary: a relative path is stored absolute, the book is COMPLETE
        (self.tmp / "s.md").write_text(SUMMARY, encoding="utf-8")
        old = os.getcwd()
        try:
            os.chdir(self.tmp)
            with b.locked(), self.assertRaises(LockBusy):
                handoff.record_summary(b, Path("s.md"))  # another process holds the book
            handoff.record_summary(b, Path("s.md"))
        finally:
            os.chdir(old)
        b.load()
        self.assertEqual(b.state, "COMPLETE")
        self.assertEqual(b.m["summary"]["path"], str((self.tmp / "s.md").resolve()))

    def test_a_summary_is_not_recorded_for_an_unfinished_book(self):
        b = self.book("Unfinished")
        (self.tmp / "s.md").write_text(SUMMARY, encoding="utf-8")
        with self.assertRaises(BookcapError) as cm:
            handoff.record_summary(b, self.tmp / "s.md")
        self.assertIn("PENDING", str(cm.exception))
        b.load()
        self.assertEqual(b.state, "PENDING")
        self.assertNotIn("summary", b.m)


class Toggle(TempWorkspace):
    """Turning the hand-off on or off for books already converted: the next `run` writes the Markdown again
    with or without the hand-off's header fields, and off, removes the hand-off files (SUMMARY_PENDING goes
    back to PDF_READY). Hints and `--until SUMMARY_PENDING` follow the setting."""

    book = EndState.book

    def run_again(self, b):
        st = Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        return st, Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()

    def test_turning_the_hand_off_on_and_off(self):
        if not native.is_macos():
            self.skipTest("needs macOS PDFKit")
        b = self.book("Toggled")
        st, md = self.run_again(b)
        self.assertEqual(st, "PDF_READY")
        self.assertNotIn("framework:", md)
        self.cfg.summary_handoff = True
        st, md = self.run_again(b)
        self.assertEqual(st, "SUMMARY_PENDING")
        self.assertIn('framework: "summary-framework 3.2"', md)
        self.assertIn("# from the Book List; never invented", md)
        self.assertTrue((b.output_dir / "SUMMARY_HANDOFF.md").exists())
        self.assertEqual(self.run_again(b)[1], md)  # on, and already written so: nothing changes
        self.cfg.summary_handoff = False
        self.assertNotIn("produce", " ".join(hints.next_steps(b, "SUMMARY_PENDING", handoff=False)))
        st, md = self.run_again(b)
        self.assertEqual(st, "PDF_READY")
        self.assertNotIn("framework:", md)
        self.assertFalse((b.output_dir / "SUMMARY_HANDOFF.md").exists())
        self.assertFalse((b.output_dir / "summary-handoff.json").exists())

    def test_a_book_written_before_the_setting_was_recorded(self):
        """Books converted by 1.2: the setting is read from the Markdown header; with the hand-off on and the
        fields there, nothing is written again."""
        if not native.is_macos():
            self.skipTest("needs macOS PDFKit")
        self.cfg.summary_handoff = True
        b = self.book("Older")
        st, md = self.run_again(b)
        self.assertEqual(st, "SUMMARY_PENDING")
        del b.m["stages"]["text"]["handoff_fields"]
        b.save()
        before = b.m["artifacts"]["full_text_draft"]["sha256"]
        st, _ = self.run_again(b)
        self.assertEqual((st, b.m["artifacts"]["full_text_draft"]["sha256"]), ("SUMMARY_PENDING", before))

    def test_until_summary_pending_with_the_hand_off_off_says_so(self):
        if not native.is_macos():
            self.skipTest("needs macOS PDFKit")
        b = self.book("Until")
        out, err = io.StringIO(), io.StringIO()
        args = SimpleNamespace(book=b.book_id, until="SUMMARY_PENDING")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.cmd_run(self.cfg, args), 0)
        self.assertIn("needs the summary hand-off, which is off", err.getvalue())
        self.assertIn(f"{b.book_id}: PDF_READY", out.getvalue())

    def test_hints_name_produce_only_with_the_hand_off_on(self):
        b = self.book("Hints")
        self.assertIn("produce", " ".join(hints.next_steps(b, "SUMMARY_PENDING", handoff=True)))
        self.assertIn("produce", " ".join(hints.next_steps(b, "SUMMARY_PENDING")))
        off = " ".join(hints.next_steps(b, "SUMMARY_PENDING", handoff=False))
        self.assertNotIn("produce", off)
        self.assertIn(f"bin/bookcap run {b.book_id}", off)


class RegressionKey(TempWorkspace):
    book = EndState.book
    run_book = EndState.run_book

    def test_a_book_ending_at_pdf_ready_matches_its_key(self):
        """The regression key names a converted book SUMMARY_PENDING; without the hand-off (and with no
        config.toml at all, which the rebuild copied and failed on) a rebuild is no difference."""
        if not native.is_macos():
            self.skipTest("needs macOS PDFKit")
        from bookcap import regress

        b, st, _ = self.run_book("Regressed")
        self.assertEqual(st, "PDF_READY")
        self.assertFalse((self.cfg.home / "config.toml").exists())
        key = regress.workspace_snapshot(self.cfg, b.book_id)
        self.assertEqual(key["state"], "SUMMARY_PENDING")
        self.assertEqual(regress._diff(key, regress.rebuild_copy(self.cfg, b.book_id, log=lambda s: None)), [])
