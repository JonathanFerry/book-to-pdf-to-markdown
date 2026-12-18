"""Links made over printed addresses are not counted by verify_links as extra reader links, and on a book
with no reader links the build report's links entry still has its "unresolved" count. A pdftotext that hangs
reading under a link is a problem reported, not a stuck check."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pikepdf

from bookcap.pdfbuild import PRINTED_LINK_NAME, verify_links


def _pdf(path, name, uri="http://www.example.com"):
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(300, 400))
    a = pikepdf.Dictionary(
        Type=pikepdf.Name.Annot,
        Subtype=pikepdf.Name.Link,
        Rect=[10, 10, 80, 20],
        Border=[0, 0, 0],
        A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String(uri)),
    )
    if name:
        a.NM = pikepdf.String(name)
    pdf.pages[0].obj.Annots = pikepdf.Array([pdf.make_indirect(a)])
    pdf.save(path)


class PrintedLinksNotCounted(unittest.TestCase):
    def test_printed_link_is_not_an_extra_reader_link(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.pdf"
            _pdf(p, PRINTED_LINK_NAME)
            self.assertEqual(verify_links(p, {"placed": []}), [])

    def test_unnamed_extra_link_still_caught(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.pdf"
            _pdf(p, None)
            self.assertEqual(verify_links(p, {"placed": []}), ["page 1: 1 link(s) in the PDF, 0 expected"])

    def test_printed_link_without_address_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.pdf"
            _pdf(p, PRINTED_LINK_NAME, uri="")
            self.assertTrue(any("no web address" in x for x in verify_links(p, {"placed": []})))

    def test_pdftotext_that_hangs_is_a_problem(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.pdf"
            _pdf(p, None)
            placed = {"placed": [{"page": 1, "text": "the ferry", "target": "http://www.example.com"}]}
            hang = subprocess.TimeoutExpired("pdftotext", 60)
            with mock.patch("subprocess.run", side_effect=hang) as run:
                problems = verify_links(p, placed)
            self.assertEqual(run.call_args.kwargs["timeout"], 60)
            self.assertEqual(problems, ["page 1: pdftotext took too long to read under link 'the ferry'"])


if __name__ == "__main__":
    unittest.main()
