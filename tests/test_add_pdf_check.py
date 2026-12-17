"""`bookcap add-pdf` refuses a file that isn't a readable PDF when it is added, not at `run`."""

import contextlib
import io
from unittest import mock

from bookcap import cli, library, native
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


class AddPdfCheck(TempWorkspace):
    def add(self, path):
        err = io.StringIO()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
            mock.patch.object(native, "is_macos", return_value=True),  # registering is refused off macOS
        ):
            code = cli.main(["add-pdf", str(path), "--title", "Demo", "--author", "A. Author"])
        return code, err.getvalue()

    def test_not_a_pdf_is_refused_and_not_registered(self):
        bad = self.tmp / "notes.pdf"
        bad.write_text("not a pdf\n")
        code, err = self.add(bad)
        self.assertEqual(code, 2)
        self.assertIn("not a readable PDF", err)
        self.assertEqual(list(library.all_books(self.cfg)), [])

    def test_a_real_pdf_is_registered(self):
        pdf = self.tmp / "ok.pdf"
        make_text_pdf(pdf, ["A page of ordinary text, long enough to count as a page of text."])
        self.assertEqual(self.add(pdf)[0], 0)
        self.assertEqual(len(list(library.all_books(self.cfg))), 1)
