"""A scanned PDF repaired with OCR (its pages given a text layer) got a random /ID when it was saved, so
rebuilding the book gave other bytes and left a second copy, `… (r2).pdf`, that the book then pointed at.
Everything here is generated, and every text invented."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import pikepdf

from bookcap import native
from bookcap.pipeline import _same_but_pdf_id
from tests.helpers import TempWorkspace
from tests.test_other_scripts import scanned_book

MAC = native.is_macos()


def without_id(pdf: Path) -> Path:
    """The PDF with no /ID in its trailer, as many scanners write them: saving it gave a random one."""
    with pikepdf.open(pdf, allow_overwriting_input=True) as p:
        p.save(pdf, object_stream_mode=pikepdf.ObjectStreamMode.disable, static_id=True)
    data = pdf.read_bytes()
    trailer = data.rindex(b"trailer")
    pdf.write_bytes(data[:trailer] + re.sub(rb"/ID \[<[0-9a-f]+><[0-9a-f]+>\]", b"", data[trailer:]))
    with pikepdf.open(pdf) as p:
        assert "/ID" not in p.trailer
    return pdf


class SameButId(TempWorkspace):
    def save(self, name: str, text: str, pdf_id: bytes = b"") -> Path:
        pdf = pikepdf.new()
        pdf.add_blank_page()
        pdf.docinfo["/Title"] = text
        out = self.tmp / name
        pdf.save(out, static_id=True)
        if pdf_id:  # another file identifier, as a random /ID gives
            data = out.read_bytes()
            i = data.index(b"/ID [<") + 6
            out.write_bytes(data[:i] + pdf_id + data[i + len(pdf_id) :])
        return out

    def test_only_the_id_differs(self):
        a, b = self.save("a.pdf", "The Ferry"), self.save("b.pdf", "The Ferry", b"3cef4f")
        self.assertNotEqual(a.read_bytes(), b.read_bytes())
        self.assertTrue(_same_but_pdf_id(a, b))
        self.assertFalse(_same_but_pdf_id(a, self.save("c.pdf", "The Fern ", b"3cef4f")))  # other content
        self.assertFalse(_same_but_pdf_id(a, a))  # the same bytes: not a case of an /ID only


@unittest.skipUnless(MAC, "needs macOS Vision")
class RebuildScan(TempWorkspace):
    def test_a_repaired_scan_rebuilds_to_the_same_bytes(self):
        from bookcap import library
        from bookcap.pipeline import Pipeline

        self.cfg.ocr_languages = "en-US"
        pdf = without_id(scanned_book(self.tmp, "en", layer=False))
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Scan", "author": "Tester"})
        Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        self.assertEqual(b.stage("acquire")["mode"], "repair")
        first = Path(b.m["pdf"]["path"])
        before = first.read_bytes()
        for _ in range(2):  # bookcap redo <book> --stage pdf, twice
            b.reset_stage("pdf")
            b.transition("VALIDATING", "test redo", force=True)
            Pipeline(self.cfg, b, log=lambda s: None).run()
            b.load()
            self.assertEqual(Path(b.m["pdf"]["path"]), first)
            self.assertEqual(first.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in first.parent.glob("*.pdf")), [first.name])

    def test_a_replaced_layer_rebuilds_to_the_same_bytes(self):
        """A book whose text layer is replaced by OCR (rebuild mode) gives the same bytes each time it is built: its
        dates are the book's (when it was registered), not the build's."""
        from bookcap import library
        from bookcap.pipeline import Pipeline

        self.cfg.ocr_languages = "en-US"
        pdf = scanned_book(self.tmp, "en")
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Scan", "author": "Tester"})
        b.m.setdefault("options", {})["text_layer"] = "replace"
        b.save()
        Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        self.assertEqual(b.stage("acquire")["mode"], "rebuild")
        first = Path(b.m["pdf"]["path"])
        before = first.read_bytes()
        for stage in ("acquire", "pdf"):  # bookcap redo <book> --stage acquire, then --stage pdf
            b.reset_stage(stage)
            b.transition("VALIDATING" if stage == "pdf" else "CAPTURING", "test redo", force=True)
            Pipeline(self.cfg, b, log=lambda s: None).run()
            b.load()
            self.assertEqual(Path(b.m["pdf"]["path"]), first)
            self.assertEqual(first.read_bytes(), before, stage)
        self.assertEqual(sorted(p.name for p in first.parent.glob("*.pdf")), [first.name])

    def test_a_pdf_from_before_is_replaced_in_place(self):
        """A book repaired before 1.3.1 has a PDF with a random /ID: the first rebuild replaces it, no (r2)."""
        from bookcap import library
        from bookcap.pipeline import Pipeline

        self.cfg.ocr_languages = "en-US"
        pdf = without_id(scanned_book(self.tmp, "en", layer=False))
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Scan", "author": "Tester"})
        Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        first = Path(b.m["pdf"]["path"])
        good = first.read_bytes()
        with pikepdf.open(first, allow_overwriting_input=True) as p:
            p.save(first)  # the same PDF with a random /ID, as 1.3.0 saved it
        self.assertNotEqual(first.read_bytes(), good)
        b.reset_stage("pdf")
        b.transition("VALIDATING", "test redo", force=True)
        Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        self.assertEqual(Path(b.m["pdf"]["path"]), first)
        self.assertEqual(first.read_bytes(), good)
        self.assertEqual(len(list(first.parent.glob("*.pdf"))), 1)


if __name__ == "__main__":
    unittest.main()
