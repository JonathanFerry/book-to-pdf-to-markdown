"""`upload-plan` on an approved book whose file is gone (moved, or trashed by slim.py after its upload) says
so instead of ending in a traceback."""

import contextlib
import io
import json

from bookcap import library
from bookcap.util import BookcapError, sha256_file
from bookcap_contrib import cli as contrib_cli, upload
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


class UploadPlanMissingFile(TempWorkspace):
    def approved(self):
        src = self.tmp / "orchard.pdf"
        make_text_pdf(src, ["A page of ordinary text, long enough to count as a page of text."])
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(src), "title": "The Glass Orchard"})
        out = b.root / "output" / "The Glass Orchard.pdf"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(src.read_bytes())
        b.m["artifacts"]["searchable_pdf"] = {"path": str(out), "sha256": sha256_file(out)}
        b.m["state"] = "APPROVED"
        b.m["approval"] = {"note": "invented", "names": {}}
        b.save()
        return b, out

    def plan_cli(self, b):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(err):
            code = contrib_cli.main(["upload-plan", b.book_id])
        return code, out.getvalue(), err.getvalue()

    def test_present_file_is_planned(self):
        b, out = self.approved()
        code, text, _ = self.plan_cli(b)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["plan"][0]["path"], str(out))

    def test_missing_file_is_explained(self):
        b, out = self.approved()
        out.unlink()
        code, _, err = self.plan_cli(b)
        self.assertEqual(code, 2)
        self.assertIn(f"the approved book file is no longer here: {out}", err)
        (b.root / "drive_pdf.json").write_text("{}")
        with self.assertRaises(BookcapError) as cm:
            upload.plan(library.resolve(self.cfg, b.book_id), self.cfg)
        self.assertIn("slim.py moves a book's files to the Mac Trash", str(cm.exception))
