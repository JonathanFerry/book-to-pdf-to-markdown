"""Every outcome prints a valid next command and the real output paths."""

import contextlib
import io
import shlex
import unittest

from bookcap import cli, hints, library, native
from bookcap_contrib import cli as contrib_cli
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf

COMMANDS = {"resume", "run", "qa", "produce", "show", "redo", "redo-page", "accept", "approve", "batch"}


class NextSteps(TempWorkspace):
    def book(self):
        pdf = self.tmp / "x.pdf"
        make_text_pdf(
            pdf, [f"Page {i}. An ordinary page of text with enough words to count as text." * 3 for i in range(3)]
        )
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Hints"})
        return b

    def commands(self, lines):
        out = []
        for line in lines:
            for part in line.split("`")[1::2]:
                words = shlex.split(part.replace("…", "x"))
                self.assertEqual(words[0], "bin/bookcap", part)
                out.append(words[1])
        return out

    def test_every_state_names_a_real_command(self):
        b = self.book()
        for st in (
            "PDF_READY",
            "SUMMARY_PENDING",
            "PAUSED",
            "FAILED",
            "NEEDS_REVIEW",
            "SKIPPED",
            "DEFERRED",
            "READY_FOR_APPROVAL",
            "APPROVED",
            "COMPLETE",
            "OCR",
        ):
            lines = hints.next_steps(b, st, batch="b1")
            self.assertTrue(lines, st)
            self.assertLessEqual(set(self.commands(lines)), COMMANDS, st)
        for cmd in COMMANDS:  # each is a real subcommand (bin/bookcap forwards contrib's to contrib)
            main = contrib_cli.main if cmd in cli.CONTRIB_COMMANDS else cli.main
            with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(io.StringIO()):
                main([cmd, "--help"])
            self.assertEqual(cm.exception.code, 0, cmd)

    @unittest.skipUnless(native.is_macos(), "needs macOS PDFKit to validate the PDF")
    def test_run_prints_the_real_outputs(self):
        b = self.book()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["run", b.book_id, "--until", "PDF_READY"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("converted: nothing more is needed", text)
        b.load()
        pdf = b.m["artifacts"]["searchable_pdf"]["path"]
        self.assertIn(f"PDF: {pdf}", text)
        self.assertIn(f"`bin/bookcap qa {b.book_id}`", text)

    def test_outputs_name_the_hand_off_note_where_it_is(self):
        """The summary hand-off note, written beside an edited one as "(r2)", is named by its real path."""
        b = self.book()
        out = b.output_dir
        out.mkdir(parents=True, exist_ok=True)
        md, note = out / "Hints.md", out / "SUMMARY_HANDOFF (r2).md"
        md.write_text("text")
        note.write_text("note")
        b.m["artifacts"] = {"full_text_draft": {"path": str(md)}, "summary_handoff_note": {"path": str(note)}}
        self.assertEqual(hints.outputs(b), [f"page-cited text: {md}", f"summary hand-off note: {note}"])
        note.unlink()
        self.assertEqual(hints.outputs(b), [f"page-cited text: {md}"])


class FailedBook(TempWorkspace):
    """A book that fails gets a RECOVERY.md with the reason, and the hint gives the reason and points there."""

    def test_failure_writes_recovery_with_reason(self):
        from unittest import mock

        from bookcap.pipeline import Pipeline

        pdf = self.tmp / "x.pdf"
        make_text_pdf(pdf, ["An ordinary page of text with enough words to count as text." * 3])
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Failing"})
        with mock.patch.object(Pipeline, "stage_acquire", side_effect=OSError("image file is truncated")):
            state = Pipeline(self.cfg, b).run()
        self.assertEqual(state, "FAILED")
        b.load()
        rec = (b.root / "RECOVERY.md").read_text()
        self.assertIn("Reason: OSError: image file is truncated", rec)
        self.assertIn("Stage: acquire", rec)
        self.assertIn(f"bookcap resume {b.book_id}", rec)
        lines = hints.next_steps(b)
        self.assertEqual(lines[0], "failed: OSError: image file is truncated")
        self.assertIn(str(b.root / "RECOVERY.md"), lines[1])
        b.leave_hold("operator retry after failure")  # what `resume` does: the note is filed as resolved
        self.assertFalse((b.root / "RECOVERY.md").exists())
        self.assertTrue(list(b.root.glob("RECOVERY.resolved-*.md")))
