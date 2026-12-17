"""One damaged manifest.json (a sync tool, a disk error) no longer ends every command in a traceback: that book
is left out with a warning naming it, once, and the other books work."""

import contextlib
import io
from unittest import mock

from bookcap import cli, library, native
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


class DamagedManifest(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(native, "is_macos", return_value=True))
        library._REPORTED_DAMAGED.clear()
        self.books = []
        for k, title in enumerate(("The Glass Orchard", "Lantern River")):
            src = self.tmp / f"{k}.pdf"
            make_text_pdf(src, [f"A page of ordinary text number {k}, long enough to count as a page of text."])
            self.books.append(library.register(self.cfg, {"type": "pdf", "path": str(src), "title": title})[0])

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_other_books_still_work(self):
        good, bad = self.books
        for damage in ('{"state": "PDF_RE', "[1, 2]", "\xff\xfe"):
            with self.subTest(damage=damage):
                library._REPORTED_DAMAGED.clear()
                (bad.root / "manifest.json").write_bytes(damage.encode("latin-1"))
                code, out, err = self.cli("status")
                self.assertEqual(code, 0, err)
                self.assertNotIn("Traceback", err)
                self.assertIn(f"warning: skipping {bad.root.name}: its manifest.json can't be read", err)
                self.assertIn("The Glass Orchard", out)
                self.assertNotIn("Lantern River", out)
                self.assertEqual(err.count("warning: skipping"), 1)  # once, however often the books are listed
                code, out, err = self.cli("show", good.book_id)
                self.assertEqual(code, 0, err)
                self.assertEqual([b.book_id for b in library.all_books(self.cfg)], [good.book_id])
