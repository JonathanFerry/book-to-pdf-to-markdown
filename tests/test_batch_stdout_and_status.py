"""`batch run` gives its JSON report alone on stdout (its log goes to stderr), so the report can be piped to
a JSON reader; it used to start with the run's log lines. `status` gives a finished book's stage as `done`;
with the summary hand-off off (the default) it said `summary` for every PDF_READY book. The pipeline is
stubbed: no book is converted."""

from __future__ import annotations

import contextlib
import io
import json
from unittest import mock

from bookcap import cli, library, native, status as status_mod
from bookcap.queue import Runner
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


class BatchStdout(TempWorkspace):
    def test_stdout_is_the_json_report_only(self):
        self.enterContext(mock.patch.object(native, "is_macos", return_value=True))

        def fake_run(runner, books, approved=False):
            runner.log("PDF route: 1 pages, mode preserve")  # the run's log
            print("print page map: none")  # a line printed by code the run calls
            return {"outcome": {"b": "PDF_READY"}, "needs_attention": []}

        self.enterContext(mock.patch.object(Runner, "run", fake_run))
        make_text_pdf(self.tmp / "t.pdf", ["the old miller counted herons along the copper shore"])
        (self.tmp / "b.toml").write_text(
            f'[batch]\nname = "b1"\napproved = true\n[[book]]\nsource = "pdf"\npath = "{self.tmp / "t.pdf"}"\n'
            'title = "Copper Shore"\nauthor = "Invented Author"\n'
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["batch", "add", str(self.tmp / "b.toml")]), 0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["batch", "run", "b1"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["outcome"], {"b": "PDF_READY"})
        self.assertIn("PDF route: 1 pages", err.getvalue())
        self.assertIn("print page map: none", err.getvalue())


class StatusStage(TempWorkspace):
    def book(self, state: str, summary: str = "pending"):
        make_text_pdf(self.tmp / "t.pdf", ["the old miller counted herons along the copper shore"])
        b, _ = library.register(
            self.cfg, {"type": "pdf", "path": str(self.tmp / "t.pdf"), "title": "Copper Shore", "author": "A"}
        )
        for name in b.m["stages"]:
            b.m["stages"][name]["status"] = "done"
        b.m["stages"]["summary"]["status"] = summary
        b.m["state"] = state
        return b

    def test_a_finished_book_is_done(self):
        st = status_mod.book_status(self.book("PDF_READY"))
        self.assertEqual(st["stage"], "done")

    def test_a_book_awaiting_its_summary_says_summary(self):
        self.assertEqual(status_mod.book_status(self.book("SUMMARY_PENDING"))["stage"], "summary")

    def test_a_held_book_shows_its_stage(self):
        b = self.book("NEEDS_REVIEW")
        b.m["stages"]["validate"]["status"] = "failed"
        self.assertEqual(status_mod.book_status(b)["stage"], "validate")
