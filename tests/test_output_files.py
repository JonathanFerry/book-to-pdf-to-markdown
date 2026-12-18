"""What a run leaves in a book's output/ folder.

A rebuilt PDF used to be compared only with the file under its plain name: once a book's PDF had an "(r2)" name,
every redo wrote another, byte-identical "(r3)", "(r4)"…, and `redo --text-layer keep` left the rejected
rebuilt PDF under the plain name beside the kept one. A file with the same content is now used as it is, and
the book's own previous PDF (as this tool wrote it) is replaced in place; a file the tool didn't write is never
touched. A book stopped for review before its text stage kept the earlier run's Markdown, which matched neither
the PDF nor the state; it is removed. The Markdown, its uncertain.json and the summary hand-off files follow the
same rules as the PDF: an edited or foreign one is kept, and the new one goes beside it. A symlink is never the
tool's file. A run killed between moving a file into output/ and recording it still knows the file is its own.
Every text here is invented."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from bookcap import library, native
from bookcap.config import REPO_ROOT
from bookcap.pipeline import Pipeline
from bookcap.util import sha256_file
from tests.helpers import PARAGRAPHS, TempWorkspace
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

    def test_a_symlink_is_never_the_books_file(self):
        """The owner moved the PDF elsewhere and linked it back: the link and its target are left, the new PDF
        goes beside them, even though the target is byte for byte the recorded file."""
        first = self.place(b"%PDF built")
        moved = self.tmp / "elsewhere.pdf"
        os.replace(first, moved)
        first.symlink_to(moved)
        placed = self.place(b"%PDF built again")
        self.assertEqual(placed.name, "Copper Shore by Tester (r2).pdf")
        self.assertTrue(first.is_symlink())
        self.assertEqual(moved.read_bytes(), b"%PDF built")
        self.assertEqual(self.place(b"%PDF built"), placed)  # the same content as the link's target: not reused
        self.assertEqual(placed.read_bytes(), b"%PDF built")

    def test_a_dangling_symlink_is_left_too(self):
        link = self.out / "Copper Shore by Tester.pdf"
        link.symlink_to(self.tmp / "gone.pdf")
        placed = self.place(b"%PDF built")
        self.assertEqual(placed.name, "Copper Shore by Tester (r2).pdf")
        self.assertTrue(link.is_symlink())


KILLED_PLACE = """
import os, signal, sys
from pathlib import Path
from bookcap import library, pipeline
from bookcap.config import load_config
cfg = load_config()
book = library.resolve(cfg, sys.argv[1])
built, when = Path(sys.argv[2]), sys.argv[3]
real = os.replace
def replace(a, b):  # the move of the built file only (the manifest is saved with os.replace too)
    if Path(a) == built and when == "before":
        os.kill(os.getpid(), signal.SIGKILL)
    real(a, b)
    if Path(a) == built:
        os.kill(os.getpid(), signal.SIGKILL)
pipeline.os.replace = replace
pipeline.Pipeline(cfg, book, log=lambda s: None)._place_artifact(built, "searchable_pdf")
"""


class KilledPlacement(OneBook):
    """A run killed (SIGKILL) at the moment a PDF is moved into output/."""

    def killed(self, content: bytes, when: str) -> None:
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
        r = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(KILLED_PLACE), self.book.book_id, str(self.built(content)), when],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(r.returncode, -signal.SIGKILL, r.stderr)
        self.book.load()

    def test_killed_right_after_the_replace(self):
        """The rebuilt PDF is under the plain name, not yet recorded: on resume it is the book's own, so the next
        build (`redo --text-layer keep`) replaces it in place, with no "(r2)"."""
        first = self.place(b"%PDF original")
        self.killed(b"%PDF rebuilt", "after")
        self.assertEqual(first.read_bytes(), b"%PDF rebuilt")
        self.assertEqual(self.book.m["artifacts_pending"]["searchable_pdf"]["sha256"], sha256_file(first))
        self.pl._verify_done_artifacts()  # what `run` does first
        rec = self.book.m["artifacts"]["searchable_pdf"]
        self.assertEqual((rec["path"], rec["sha256"]), (str(first), sha256_file(first)))
        self.assertNotIn("artifacts_pending", self.book.m)
        self.assertEqual(self.place(b"%PDF original"), first)
        self.assertEqual(self.names(), [first.name])

    def test_killed_just_before_the_replace(self):
        """The move never happened: the pending record is dropped, the previous one stands."""
        first = self.place(b"%PDF original")
        self.killed(b"%PDF rebuilt", "before")
        self.assertIn("artifacts_pending", self.book.m)
        self.pl._verify_done_artifacts()
        rec = self.book.m["artifacts"]["searchable_pdf"]
        self.assertEqual((rec["path"], rec["sha256"]), (str(first), sha256_file(first)))
        self.assertNotIn("artifacts_pending", self.book.m)
        self.assertEqual(self.place(b"%PDF rebuilt"), first)
        self.assertEqual(self.names(), [first.name])

    def test_without_the_record_the_file_would_be_foreign(self):
        """The same kill with the pending record lost (as 1.3.3 left it): the file is not the book's."""
        first = self.place(b"%PDF original")
        self.killed(b"%PDF rebuilt", "after")
        self.book.m.pop("artifacts_pending")
        self.book.save()
        self.pl._verify_done_artifacts()
        self.assertEqual(self.place(b"%PDF original").name, "Copper Shore by Tester (r2).pdf")
        self.assertEqual(first.read_bytes(), b"%PDF rebuilt")


class StaleText(OneBook):
    def record(self, name: str, key: str, text: str = "{}") -> Path:
        f = self.out / name
        f.write_text(text)
        self.book.set_artifact(key, f, sha256_file(f), derived=True)
        return f

    def test_a_book_stopped_for_review_keeps_no_earlier_markdown(self):
        self.record("Full Text draft - Copper Shore by Tester.md", "full_text_draft", "the earlier run's text\n")
        self.record("uncertain.json", "uncertain")
        self.record("SUMMARY_HANDOFF.md", "summary_handoff_note", "# Summary handoff\n")
        self.record("summary-handoff.json", "summary_handoff")
        self.pl._drop_stale_text()
        self.assertEqual(self.names(), [])
        self.assertNotIn("full_text_draft", self.book.m["artifacts"])

    def test_an_earlier_versions_companions_are_taken_as_the_books(self):
        """A book converted by a version that recorded its Markdown but not uncertain.json or the hand-off files:
        they are recorded once, so the next text stage replaces them in place."""
        self.record("Full Text draft - Copper Shore by Tester.md", "full_text_draft", "text\n")
        (self.out / "uncertain.json").write_text("{}")
        (self.out / "SUMMARY_HANDOFF.md").write_text("# Summary handoff\n")
        self.pl.settle_outputs()
        arts = self.book.m["artifacts"]
        self.assertEqual(Path(arts["uncertain"]["path"]).name, "uncertain.json")
        self.assertEqual(Path(arts["summary_handoff_note"]["path"]).name, "SUMMARY_HANDOFF.md")
        self.assertNotIn("summary_handoff", arts)  # no such file

    def test_a_new_books_foreign_companion_is_not_taken(self):
        (self.out / "uncertain.json").write_text('{"mine": 1}')
        self.pl.settle_outputs()
        self.record("Full Text draft - Copper Shore by Tester.md", "full_text_draft", "text\n")
        self.pl.settle_outputs()
        self.assertNotIn("uncertain", self.book.m["artifacts"])

    def test_changed_or_unrecorded_companions_are_left(self):
        """uncertain.json and the hand-off files are removed only as this tool wrote them."""
        self.record("Full Text draft - Copper Shore by Tester.md", "full_text_draft", "the earlier run's text\n")
        self.record("uncertain.json", "uncertain").write_text('{"mine": 1}')
        self.pl.settle_outputs()  # (records nothing more: the hand-off note comes later)
        (self.out / "SUMMARY_HANDOFF.md").write_text("the owner's own notes\n")
        self.pl._drop_stale_text()
        self.assertEqual(self.names(), ["SUMMARY_HANDOFF.md", "uncertain.json"])
        self.assertNotIn("uncertain", self.book.m["artifacts"])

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


@unittest.skipUnless(native.is_macos(), "needs macOS PDFKit")
class MarkdownRuns(TempWorkspace):
    """Whole runs: the Markdown is placed like the PDF."""

    def new_book(self, handoff: bool = False):
        self.cfg.summary_handoff = handoff
        src = self.tmp / "src.pdf"
        make_text_pdf(src, [f"Page {i + 1}. " + " ".join(PARAGRAPHS[i : i + 3]) for i in range(4)])
        b, _ = library.register(
            self.cfg, {"type": "pdf", "path": str(src), "title": "Copper Shore", "author": "Tester"}
        )
        return b

    def go(self, b):
        st = Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        return st

    def md_name(self, k: int = 0) -> str:
        return "Full Text draft - Copper Shore by Tester" + (f" (r{k})" if k else "") + ".md"

    def test_an_edited_markdown_is_kept_and_the_new_one_goes_beside_it(self):
        b = self.new_book(handoff=True)
        self.assertEqual(self.go(b), "SUMMARY_PENDING")
        md = b.output_dir / self.md_name()
        with md.open("a") as f:
            f.write("\nmy note\n")
        b.reset_stage("text")  # as `redo --stage text` does
        self.assertEqual(self.go(b), "SUMMARY_PENDING")
        self.assertIn("my note", md.read_text())
        new = b.output_dir / self.md_name(2)
        self.assertEqual(b.m["artifacts"]["full_text_draft"]["path"], str(new))
        self.assertNotIn("my note", new.read_text())
        # the hand-off names the Markdown the book has now
        self.assertIn(str(new), (b.output_dir / "SUMMARY_HANDOFF.md").read_text())
        # a further run replaces the book's own (r2) in place
        b.reset_stage("text")
        self.go(b)
        self.assertEqual(
            sorted(p.name for p in b.output_dir.glob("Full Text draft*")), sorted([self.md_name(), self.md_name(2)])
        )

    def test_a_foreign_markdown_is_never_touched(self):
        b = self.new_book()
        b.output_dir.mkdir(parents=True, exist_ok=True)
        mine = b.output_dir / self.md_name()
        mine.write_text("the owner's own file\n")
        self.assertEqual(self.go(b), "PDF_READY")
        self.assertEqual(mine.read_text(), "the owner's own file\n")
        self.assertEqual(Path(b.m["artifacts"]["full_text_draft"]["path"]).name, self.md_name(2))

    def test_an_unchanged_markdown_is_rewritten_in_place(self):
        b = self.new_book()
        self.go(b)
        b.reset_stage("text")
        self.go(b)
        self.assertEqual([p.name for p in b.output_dir.glob("Full Text draft*")], [self.md_name()])


if __name__ == "__main__":
    unittest.main()
