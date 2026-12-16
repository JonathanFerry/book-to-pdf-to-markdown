"""2026-12-05: a rescanned PDF can have two pages bound out of order put back (`redo --stage acquire
--swap-pages A,B`); and redoing a stage after validation keeps a book that validation stopped at
NEEDS_REVIEW instead of letting it through."""

from __future__ import annotations

import json
import unittest
from contextlib import redirect_stdout
from io import StringIO

from bookcap import cli, native, pdfverify
from bookcap.pipeline import rescan_page_order
from bookcap.util import BookcapError
from tests.helpers import PARAGRAPHS, TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


class PageOrderTest(unittest.TestCase):
    def test_swaps(self):
        self.assertEqual(rescan_page_order(4, None), [1, 2, 3, 4])
        self.assertEqual(rescan_page_order(4, [[2, 3]]), [1, 3, 2, 4])
        self.assertEqual(rescan_page_order(5, [[1, 2], [4, 5]]), [2, 1, 3, 5, 4])

    def test_bad_swap_refused(self):
        with self.assertRaises(BookcapError):
            rescan_page_order(4, [[4, 5]])
        with self.assertRaises(BookcapError):
            rescan_page_order(4, [[2, 2]])


@unittest.skipUnless(native.is_macos(), "needs macOS Vision")
class RescanSwapAndReviewTest(TempWorkspace):
    def _book(self):
        from bookcap import library
        from bookcap.pipeline import Pipeline

        texts = [f"Leaf number {w}. " + " ".join(PARAGRAPHS[i : i + 2]) for i, w in enumerate(["one", "two", "three"])]
        src = self.tmp / "rescan.pdf"
        make_text_pdf(src, texts)
        b, _ = library.register(
            self.cfg, {"type": "pdf", "path": str(src), "title": "Swap test", "author": "Tester"}, {"rescan": True}
        )
        self.assertEqual(Pipeline(self.cfg, b, log=lambda s: None).run(), "SUMMARY_PENDING")
        return b

    def _cli(self, *args):
        with redirect_stdout(StringIO()):
            return cli.main(list(args))

    def _reload(self, b):
        from bookcap import library

        return library.resolve(self.cfg, b.book_id)

    def test_swap_pages_rerenders_and_reorders(self):
        b = self._book()
        self._cli("redo", b.book_id, "--stage", "acquire", "--swap-pages", "2,3")
        b = self._reload(b)
        self.assertEqual(b.state, "SUMMARY_PENDING", b.m.get("validation"))
        self.assertEqual(b.m["options"]["swap_pages"], [[2, 3]])
        pages = json.loads((b.root / "pages.json").read_text())["pages"]
        self.assertEqual([p["source_ref"]["pdf_page"] for p in pages], [1, 3, 2])
        text = pdfverify.pdftotext_pages(__import__("pathlib").Path(b.m["pdf"]["path"]))
        self.assertIn("three", text[1].lower())
        self.assertIn("two", text[2].lower())

    def test_swap_refused_for_a_preserved_pdf(self):
        from bookcap import library

        src = self.tmp / "plain.pdf"
        make_text_pdf(src, ["Leaf one. " + PARAGRAPHS[0]])
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(src), "title": "Plain", "author": "Tester"})
        from contextlib import redirect_stderr

        with redirect_stderr(StringIO()):
            self.assertNotEqual(self._cli("redo", b.book_id, "--stage", "acquire", "--swap-pages", "1,1"), 0)
        self.assertNotIn("swap_pages", self._reload(b).m.get("options") or {})

    def test_review_stop_survives_a_later_stage_redo(self):
        b = self._book()
        b.m["validation"].update(
            {"status": "NEEDS_REVIEW", "blocking": ["duplicate_page (page 3): same text as page 1"]}
        )
        b.save()
        b.transition("NEEDS_REVIEW", "test stop")
        self._cli("redo", b.book_id, "--stage", "structure")
        b = self._reload(b)
        self.assertEqual(b.state, "NEEDS_REVIEW")
        # once the operator accepts it, a later redo goes through
        self._cli("accept", b.book_id, "--note", "checked")
        b = self._reload(b)
        self.assertEqual(b.state, "SUMMARY_PENDING")
        self._cli("redo", b.book_id, "--stage", "text")
        self.assertEqual(self._reload(b).state, "SUMMARY_PENDING")


if __name__ == "__main__":
    unittest.main()
