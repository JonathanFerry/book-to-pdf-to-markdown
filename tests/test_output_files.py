"""What a run leaves in a book's output/ folder.

A rebuilt PDF used to be compared only with the file under its plain name: once a book's PDF had an "(r2)" name,
every redo wrote another, byte-identical "(r3)", "(r4)"…, and `redo --text-layer keep` left the rejected
rebuilt PDF under the plain name beside the kept one. A file with the same content is now used as it is, and
the book's own previous PDF (as this tool wrote it) is replaced in place; a file the tool didn't write is never
touched. A book stopped for review before its text stage kept the earlier run's Markdown, which matched neither
the PDF nor the state; it is removed. Every text here is invented."""

from __future__ import annotations

import unittest
from pathlib import Path

from bookcap import library
from bookcap.pipeline import Pipeline
from bookcap.util import sha256_file
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


class OneBook(TempWorkspace):
    """A registered PDF book, not run."""

    def setUp(self):
        super().setUp()
        make_text_pdf(self.tmp / "src.pdf", ["the old miller counted herons along the copper shore"])
        self.book, _ = library.register(
            self.cfg, {"type": "pdf", "path": str(self.tmp / "src.pdf"), "title": "Copper Shore", "author": "Tester"}
        )
        self.pl = Pipeline(self.cfg, self.book, log=lambda s: None)
        self.out = self.book.output_dir
        self.out.mkdir(parents=True, exist_ok=True)
        self.n = 0

    def built(self, content: bytes) -> Path:
        """A freshly built file in the work folder, named as the book's PDF is."""
        self.n += 1
        d = self.book.d("work") / f"pdf{self.n}"
        d.mkdir(parents=True)
        f = d / "Copper Shore by Tester.pdf"
        f.write_bytes(content)
        return f

    def place(self, content: bytes) -> Path:
        return self.pl._place_artifact(self.built(content), "searchable_pdf")

    def names(self) -> list[str]:
        return sorted(p.name for p in self.out.iterdir())


class PlaceArtifact(OneBook):
    def test_the_same_file_twice_is_one_file(self):
        first = self.place(b"%PDF one")
        self.assertEqual(self.place(b"%PDF one"), first)
        self.assertEqual(self.names(), [first.name])

    def test_the_books_own_previous_file_is_replaced_in_place(self):
        """`redo --text-layer keep` after a rebuild: the kept PDF takes the rebuilt one's place."""
        first = self.place(b"%PDF rebuilt")
        again = self.place(b"%PDF kept")
        self.assertEqual(again, first)
        self.assertEqual(first.read_bytes(), b"%PDF kept")
        self.assertEqual(self.names(), [first.name])
        rec = self.book.m["artifacts"]["searchable_pdf"]
        self.assertEqual((rec["path"], rec["sha256"]), (str(first), sha256_file(first)))

    def test_a_file_the_tool_did_not_write_is_never_touched(self):
        mine = self.out / "Copper Shore by Tester.pdf"
        mine.write_bytes(b"%PDF the owner's own")
        placed = self.place(b"%PDF built")
        self.assertEqual(placed.name, "Copper Shore by Tester (r2).pdf")
        self.assertEqual(mine.read_bytes(), b"%PDF the owner's own")
        # the next build replaces the book's own (r2), not the owner's file, and makes no (r3)
        self.assertEqual(self.place(b"%PDF built again"), placed)
        self.assertEqual(placed.read_bytes(), b"%PDF built again")
        self.assertEqual(self.names(), ["Copper Shore by Tester (r2).pdf", "Copper Shore by Tester.pdf"])

    def test_a_changed_previous_file_is_not_the_books_any_more(self):
        first = self.place(b"%PDF built")
        first.write_bytes(b"%PDF edited by hand")  # no longer what the tool wrote (its digest differs)
        placed = self.place(b"%PDF built again")
        self.assertEqual(placed.name, "Copper Shore by Tester (r2).pdf")
        self.assertEqual(first.read_bytes(), b"%PDF edited by hand")

    def test_an_identical_earlier_version_is_used(self):
        """Copies left by an older version ("(r2)", "(r3)" with the same bytes): the recorded one is kept."""
        (self.out / "Copper Shore by Tester.pdf").write_bytes(b"%PDF older")
        for k in (2, 3):
            (self.out / f"Copper Shore by Tester (r{k}).pdf").write_bytes(b"%PDF same")
        r3 = self.out / "Copper Shore by Tester (r3).pdf"
        self.book.set_artifact("searchable_pdf", r3, sha256_file(r3))
        self.assertEqual(self.place(b"%PDF same"), r3)
        self.assertEqual(len(self.names()), 3)  # no (r4)


class StaleText(OneBook):
    def test_a_book_stopped_for_review_keeps_no_earlier_markdown(self):
        md = self.out / "Full Text draft - Copper Shore by Tester.md"
        md.write_text("the earlier run's text\n")
        self.book.set_artifact("full_text_draft", md, sha256_file(md), derived=True)
        for n in ("uncertain.json", "SUMMARY_HANDOFF.md", "summary-handoff.json"):
            (self.out / n).write_text("{}")
        self.pl._drop_stale_text()
        self.assertEqual(self.names(), [])
        self.assertNotIn("full_text_draft", self.book.m["artifacts"])

    def test_an_edited_markdown_is_left(self):
        md = self.out / "Full Text draft - Copper Shore by Tester.md"
        md.write_text("the earlier run's text\n")
        self.book.set_artifact("full_text_draft", md, sha256_file(md), derived=True)
        md.write_text("the owner's notes\n")
        self.pl._drop_stale_text()
        self.assertTrue(md.exists())
        self.assertNotIn("full_text_draft", self.book.m["artifacts"])

    def test_a_finished_text_stage_is_left(self):
        md = self.out / "Full Text draft - Copper Shore by Tester.md"
        md.write_text("text\n")
        self.book.set_artifact("full_text_draft", md, sha256_file(md), derived=True)
        self.book.m["stages"]["text"] = {"status": "done"}
        self.pl._drop_stale_text()
        self.assertTrue(md.exists())


if __name__ == "__main__":
    unittest.main()
