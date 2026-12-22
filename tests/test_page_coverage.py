"""contrib/library/page_coverage.py on an invented book: every kind of page the library leaves out, and every
kind of difference between a library page and its PDF page, is reported; nothing is changed. Every input is
generated here."""

import contextlib
import importlib
import io
import json
import sys
import unittest
import unittest.mock

from tests import test_library_build as lb
from tests.test_library_build import sentence

PASSAGE = "copper kettles hummed beside seven quiet wells where herons waited for spring thaw"
TAIL = "and every keeper there remembers how the frost came early that year"
NOTE = (
    "Read this first. The orchard in these pages is real, and so are its rules. Never walk the rows after dark. "
    "Never pick a lantern before it has burned a full night. Never tell a stranger where the river bends."
)
LEGAL = (
    "Copyright 2001 by A. Author. All rights reserved. No part of this book may be reproduced in any form "
    "without permission from the publisher, except for brief quotations in reviews."
)


class PageCoverage(unittest.TestCase):
    # the invented workspace of the library build tests (borrowed, so their tests don't run twice)
    setUp, tearDown, pdf_book, build = (
        lb.LibraryBuild.setUp,
        lb.LibraryBuild.tearDown,
        lb.LibraryBuild.pdf_book,
        lb.LibraryBuild.build,
    )

    def book(self, twice_in_pdf=False):
        """PDF pages: 1 copyright, 2 a note, 3 blank, 4 Chapter 1, 5 a passage the reader text lacks, 6 a
        picture, 7-8 the end of 7 repeated at the start of 8 in the reader text, 9 the index."""
        from tests.test_ocr_pdf import make_text_pdf

        d = self.pdf_book()
        layer = [LEGAL, NOTE, "", sentence(4), f"{sentence(50)} {PASSAGE} {sentence(51)}", sentence(6)]
        layer += [
            f"{sentence(7)} {TAIL}",
            (f"{TAIL} " if twice_in_pdf else "") + sentence(8),
            "Apples, 4 Lanterns, 7, 9",
        ]
        reader = [LEGAL, NOTE, "", sentence(4), f"{sentence(50)} {sentence(51)}", ""]
        reader += [f"{sentence(7)} {TAIL}", f"{TAIL} {sentence(8)}", "Apples, 4 Lanterns, 7, 9"]
        pages = [{"index": i, "page_text": x, "print_label": None} for i, x in enumerate(reader, 1)]
        (d / "pages.json").write_text(json.dumps({"pages": pages}))
        divs = [
            {"title": "Chapter 1", "kind": "chapter", "pdf_page": 4},
            {"title": "Index", "kind": "back", "pdf_page": 9},
        ]
        (d / "output" / "structure.json").write_text(json.dumps({"divisions": divs}))
        make_text_pdf(d / "output" / "The Glass Orchard by A. Author.pdf", layer, image_only={5}, tmp=self.ws)
        self.build()
        for m in ("page_coverage",):
            sys.modules.pop(m, None)
        return importlib.import_module("page_coverage")

    def run_report(self, pc, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = pc.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_every_left_out_page_and_difference_is_reported(self):
        pc = self.book()
        before = {p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}
        (row,) = [pc.check_book(b) for b in json.loads((pc.L.OUT / "manifest.json").read_text())]
        self.assertEqual(
            {k: [n for n, _ in v] for k, v in row["left_out"].items()},
            {"front matter": [1], "possibly missed": [2], "blank": [3], "picture": [6], "back matter": [9]},
        )
        self.assertEqual(row["left_out"]["front matter"], [(1, "copyright")])
        self.assertEqual((row["pdf_pages"], row["in_library"]), (9, 4))
        self.assertEqual([n for n, _ in row["differs"]], [5, 5, 7])
        self.assertTrue(row["differs"][0][1].startswith("missing passage: 13 words, from “copper kettles"))
        self.assertTrue(row["differs"][1][1].startswith("line in doubt: “"))
        self.assertTrue(row["differs"][2][1].startswith("repeated: its last 12 words open library page 8"))
        rc, report, _ = self.run_report(pc)
        self.assertEqual(rc, 0)
        self.assertIn("| possibly missed | 1 |", report)
        self.assertIn("- PDF p. 6: left out, picture", report)
        self.assertNotIn("PDF p. 1:", report)  # expected kinds are counted, not listed, unless --all
        self.assertIn("- PDF p. 1: left out, front matter (copyright)", self.run_report(pc, "--all")[1])
        after = {p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}
        self.assertEqual(before, after)  # read only

    def test_text_the_pdf_itself_prints_twice_is_not_called_repeated(self):
        pc = self.book(twice_in_pdf=True)
        (row,) = [pc.check_book(b) for b in json.loads((pc.L.OUT / "manifest.json").read_text())]
        self.assertEqual([x.split(":")[0] for _, x in row["differs"]], ["missing passage", "line in doubt"])

    def test_the_same_words_in_another_order_are_not_a_missing_passage(self):
        pc = self.book()
        layer = [
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
        ]
        lib = {1: list(reversed(layer)) + ["fifteen"] * 10}
        self.assertEqual(pc.compare(1, layer + ["sixteen"] * 6, lib, []), [])
        lib = {1: ["other"] * 30}
        self.assertTrue(pc.compare(1, layer + ["sixteen"] * 6, lib, [])[0].startswith("missing passage: 20 words"))

    def test_a_record_not_in_the_build_is_refused(self):
        pc = self.book()
        rc, _, err = self.run_report(pc, "no-such-book-0000ffff")
        self.assertEqual(rc, 1)
        self.assertIn("not in the last build: no-such-book-0000ffff", err)

    def test_a_book_that_cannot_be_checked_is_named_in_the_report_and_the_run_fails(self):
        pc = self.book()
        (built,) = json.loads((pc.L.OUT / "manifest.json").read_text())
        rec = built["record"]
        pc.L.final_pdf(rec).unlink()  # its PDF is gone: its pages can't be read
        out = self.ws / "coverage.md"
        rc, report, err = self.run_report(pc, "-o", str(out))
        self.assertEqual(rc, 2)
        self.assertEqual(report, "")  # the report went to -o
        text = out.read_text(encoding="utf-8")
        self.assertIn("0 PDF books checked, 1 could not be (see Not checked)", text)
        self.assertIn(f"## Not checked\n\nThese books are in none of the counts above:\n\n- {rec}: OSError: ", text)
        self.assertIn("1 of 1 books could not be checked: the report names them", err)
        # Any other error in one book is reported the same way, not a stop with no report.
        with unittest.mock.patch.object(pc, "check_book", side_effect=IndexError("list index out of range")):
            rc, report, _ = self.run_report(pc)
        self.assertEqual(rc, 2)
        self.assertIn(f"- {rec}: IndexError: list index out of range", report)


if __name__ == "__main__":
    unittest.main()
