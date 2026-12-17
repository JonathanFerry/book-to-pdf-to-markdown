"""A book slimmed by contrib/library/slim.py (its working files moved to the Trash, drive_pdf.json naming its
Drive PDF) is left as it is: `run`, `resume` and `batch run` say so and change nothing, and every command that
would reset or rebuild part of it refuses before changing anything. Before, `run` on a slimmed book re-hashed
its artifacts, reset the stages whose files were gone and failed on the missing source copy (FAILED), and the
next library build dropped the book. The Trash is never used: /usr/bin/trash is replaced in the slim run."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from bookcap import cli, library, native
from bookcap.manifest import Book, refuse_if_slimmed, slimmed_notice
from bookcap.pipeline import Pipeline
from bookcap.queue import Runner
from bookcap.util import BookcapError, sha256_file
from bookcap_contrib import cli as contrib_cli
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf

REPO = Path(__file__).resolve().parent.parent
SLIM = REPO / "contrib" / "library" / "slim.py"

# slim.py with /usr/bin/trash replaced: "trashed" paths are moved into TRASH (argv[1]); never the real Trash
SLIM_WRAPPER = """
import pathlib, runpy, shutil, subprocess, sys
trash, script = pathlib.Path(sys.argv[1]), sys.argv[2]
real = subprocess.run
def fake(cmd, *a, **k):
    if isinstance(cmd, list) and cmd and cmd[0] == "/usr/bin/trash":
        for n, p in enumerate(cmd[1:]):
            d = trash / str(len(list(trash.iterdir())))
            d.mkdir(parents=True)
            shutil.move(p, d / pathlib.Path(p).name)
        return subprocess.CompletedProcess(cmd, 0)
    return real(cmd, *a, **k)
subprocess.run = fake
sys.argv = [script] + sys.argv[3:]
runpy.run_path(script, run_name="__main__")
"""


class SlimmedBooks(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(native, "is_macos", return_value=True))  # converting needs macOS
        self.ws = Path(os.environ["BOOKCAP_HOME"])
        self.drive = self.tmp / "drive"
        self.drive.mkdir()
        self.trash = self.tmp / "trash"
        self.trash.mkdir()
        self.ws.mkdir(parents=True, exist_ok=True)
        (self.ws / "library.toml").write_text(f'drive_pdfs = "{self.drive}"\ncache = "{self.ws}/cache"\n')

    def finished(self, state="SUMMARY_PENDING") -> Book:
        """A finished PDF book as bookcap leaves it: source copy, page image, OCR, PDF and text, every stage
        done and every artifact recorded with its digest."""
        src = self.tmp / "orchard.pdf"
        make_text_pdf(src, ["A page of ordinary text, long enough to count as a page of text."])
        b, _ = library.register(
            self.cfg, {"type": "pdf", "path": str(src), "title": "The Glass Orchard", "author": "A. Author"}
        )
        files = {
            "permanent_source": b.root / "source" / "original.pdf",
            "searchable_pdf": b.root / "output" / "The Glass Orchard by A. Author.pdf",
            "full_text_draft": b.root / "output" / "Full Text draft - The Glass Orchard by A. Author.md",
        }
        for key, p in files.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.suffix == ".pdf":
                p.write_bytes(src.read_bytes())
            else:
                p.write_text("⟦PDF 1⟧ A page of ordinary text.\n")
            b.m["artifacts"][key] = {"path": str(p), "sha256": sha256_file(p)}
        (b.root / "pages").mkdir()
        (b.root / "pages" / "page_0001.png").write_bytes(b"not really an image")
        (b.root / "pages.json").write_text(json.dumps({"route": "pdf", "pages": [{"index": 1}]}))
        b.m["pdf"] = {"status": "done", "path": str(files["searchable_pdf"])}
        for s in b.m["stages"].values():
            s["status"] = "done"
        b.m["state"] = state
        b.save()
        return b

    def slim(self, b: Book) -> subprocess.CompletedProcess:
        pdf = Path(b.m["pdf"]["path"])
        (self.drive / pdf.name).write_bytes(pdf.read_bytes())
        wrapper = self.tmp / "slimwrap.py"
        wrapper.write_text(SLIM_WRAPPER)
        env = {**os.environ, "BOOKCAP_HOME": str(self.ws)}
        env.pop("LIBRARY_WORKSPACE", None)
        r = subprocess.run(
            [sys.executable, str(wrapper), str(self.trash), str(SLIM), "--book", b.book_id, "--apply"],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def cli(self, *args, main=cli.main):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_slim_then_run_leaves_the_book_finished(self):
        b = self.finished()
        self.slim(b)
        self.assertTrue((b.root / "drive_pdf.json").exists())
        self.assertFalse((b.root / "source").exists())  # (in the stand-in Trash)
        before = (b.root / "manifest.json").read_bytes()
        for args in (("run", b.book_id), ("resume", b.book_id)):
            code, out = self.cli(*args)
            self.assertEqual(code, 0, out)
            self.assertIn(f"{b.book_id} was slimmed: its PDF is on Drive as The Glass Orchard by A. Author.pdf", out)
            self.assertIn("(SUMMARY_PENDING)", out)
            self.assertIn("Put Back", out)
            self.assertIn(f"{b.book_id}: SUMMARY_PENDING", out)
            self.assertNotIn("FAILED", out)
            self.assertEqual((b.root / "manifest.json").read_bytes(), before)
        self.assertFalse((b.root / "RECOVERY.md").exists())

    def test_commands_that_would_rebuild_refuse_and_change_nothing(self):
        b = self.finished()
        self.slim(b)
        before = (b.root / "manifest.json").read_bytes()
        override = self.tmp / "divisions.json"
        override.write_text(json.dumps([{"title": "Chapter 1", "pdf_page": 1}]))
        for args in (
            ("redo", b.book_id, "--stage", "pdf"),
            ("redo", b.book_id, "--stage", "acquire"),
            ("redo-page", b.book_id, "1"),
            ("rebuild-pages", b.book_id),
            ("recapture", b.book_id, "--from", "2"),
            ("accept", b.book_id, "--note", "invented"),
            ("strip-lines", b.book_id, "--text", "Example.com", "--note", "invented"),
            ("meta", b.book_id, "--set", "category=Fiction"),
            ("structure", "set", b.book_id, str(override)),
            ("structure", "accept", b.book_id),
        ):
            with self.subTest(args=args):
                code, out = self.cli(*args)
                self.assertEqual(code, 2, out)
                self.assertIn("was slimmed", out)
                self.assertEqual((b.root / "manifest.json").read_bytes(), before)
        self.assertFalse((b.root / "structure_override.json").exists())
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = contrib_cli.main(["produce", b.book_id])
        self.assertEqual(code, 2)
        self.assertIn("was slimmed", err.getvalue())
        code, out = self.cli("structure", "show", b.book_id)  # reading is fine
        self.assertEqual(code, 0, out)
        self.assertEqual((b.root / "manifest.json").read_bytes(), before)

    def test_regress_refuses_a_slimmed_book(self):
        """`regress --set` took a slimmed book, and `regress` / `regress --update` then ended in a traceback on
        its trashed PDF. Now both refuse with the reason."""
        b = self.finished()
        self.slim(b)
        reg = self.ws / "regression"
        code, out = self.cli("regress", "--set", b.book_id)
        self.assertEqual(code, 2, out)
        self.assertIn(f"{b.book_id} was slimmed: the saved screens and PDF a regression run needs", out)
        self.assertFalse((reg / "books.json").exists())
        reg.mkdir(exist_ok=True)
        (reg / "books.json").write_text(json.dumps({"books": [b.book_id]}))  # chosen before it was slimmed
        for args in (("regress",), ("regress", "--update")):
            with self.subTest(args=args):
                code, out = self.cli(*args)
                self.assertEqual(code, 2, out)
                self.assertIn("was slimmed", out)
                self.assertNotIn("Traceback", out)
        self.assertFalse((reg / "expected").exists())

    def test_summary_prepare_refuses_and_summary_record_only_records(self):
        """`summary prepare` recreated the handoff files of a slimmed book, pointing at its trashed PDF and text.
        `summary record` is still allowed: it records the summary in the manifest and moves the book from
        SUMMARY_PENDING to COMPLETE, the state a book with a recorded summary is in; no file is rebuilt."""
        b = self.finished()
        self.slim(b)
        files = sorted(p.relative_to(b.root) for p in b.root.rglob("*"))
        before = (b.root / "manifest.json").read_bytes()
        code, out = self.cli("summary", "prepare", b.book_id, main=contrib_cli.main)
        self.assertEqual(code, 2, out)
        self.assertIn("was slimmed", out)
        self.assertEqual((b.root / "manifest.json").read_bytes(), before)
        summary = self.tmp / "summary.md"
        summary.write_text("---\ndoc_type: book_summary\n---\nAn invented summary.\n")
        code, out = self.cli("summary", "record", b.book_id, "--summary", str(summary), main=contrib_cli.main)
        self.assertEqual(code, 0, out)
        self.assertIn("recorded; book is COMPLETE", out)
        self.assertEqual(sorted(p.relative_to(b.root) for p in b.root.rglob("*")), files)

    def test_a_held_slimmed_book_is_not_resumed(self):
        b = self.finished()
        (b.root / "drive_pdf.json").write_text("{}")
        b.m["state"] = "FAILED"
        b.save()
        before = (b.root / "manifest.json").read_bytes()
        code, out = self.cli("resume", b.book_id)
        self.assertEqual(code, 3)
        self.assertIn("was slimmed: its PDF is on Drive, and", out)  # (no name recorded)
        self.assertEqual((b.root / "manifest.json").read_bytes(), before)

    def test_pipeline_and_batch_leave_a_slimmed_book_alone(self):
        b = self.finished("PDF_READY")
        for p in (b.root / "source").iterdir():
            p.unlink()  # gone, as after slim.py
        (b.root / "drive_pdf.json").write_text(json.dumps({"name": "x.pdf", "folder": "Book PDFs"}))
        logged = []
        self.assertEqual(Pipeline(self.cfg, b, log=logged.append).run(), "PDF_READY")
        self.assertEqual(len(logged), 1)
        self.assertIn("its PDF is on Drive as x.pdf in Book PDFs", logged[0])
        b = library.resolve(self.cfg, b.book_id)
        self.assertEqual(b.state, "PDF_READY")
        self.assertIn("permanent_source", b.m["artifacts"])
        self.assertTrue(all(s["status"] == "done" for s in b.m["stages"].values()))
        rep = Runner(self.cfg, log=lambda s: None).run([b.book_id], approved=True)
        self.assertEqual(rep["already_done"], [b.book_id])
        self.assertEqual(rep["needs_attention"], [])
        with self.assertRaises(BookcapError):
            Pipeline(self.cfg, b).run_text_only()

    def test_without_the_marker_a_missing_artifact_still_resets_its_stage(self):
        """Unchanged for a book that was not slimmed: a deleted PDF is rebuilt (its stage reset)."""
        b = self.finished("PDF_READY")
        Path(b.m["artifacts"]["searchable_pdf"]["path"]).unlink()
        with b.locked():
            Pipeline(self.cfg, b)._verify_done_artifacts()
        self.assertEqual(b.m["stages"]["pdf"]["status"], "pending")
        self.assertEqual(b.state, "VALIDATING")

    def test_notice_and_refusal(self):
        b = self.finished()
        refuse_if_slimmed(b)  # not slimmed: nothing to say
        (b.root / "drive_pdf.json").write_text('{"name": "The Glass')  # damaged: the marker alone counts
        self.assertTrue(b.slimmed)
        text = slimmed_notice(b)
        self.assertIn(str(b.root / "drive_pdf.json"), text)
        self.assertIn("add the source again", text)
        with self.assertRaises(BookcapError):
            refuse_if_slimmed(b)
