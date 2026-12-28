"""The mechanical check of a page-cited Markdown file (`bookcap/fwtools/check_fulltext.py`): each rule, broken once."""

from __future__ import annotations

import contextlib
import io
import json

from bookcap.fwtools import check_fulltext
from tests.helpers import TempWorkspace

HEADER = {
    "doc_type": "book_full_text",
    "title": '"Demo Book"',
    "author": '"A. Tester"',
    "source": '"demo.pdf"',
    "source_type": "ocr",
    "location_scheme": "printed_page",
    "extracted": "2026-01-01",
    "method": '"made for a test"',
    "extraction_status": "verified",
    "open_issues": "0",
    "published": "2020",
    "edition": '"1st"',
    "category": '"Demo"',
    "read": "2026",
}
PAGES = "## Chapter 1\n\n⟦PDF 1 · p. 1⟧ The first page.\n\n⟦PDF 2 · p. 2⟧ The second page.\n\n## Chapter 2\n\n⟦PDF 3 · p. 3⟧ The third page.\n"
PARAS = "## Chapter 1\n\n⟦¶ 1.1⟧ One.\n\n⟦¶ 1.2⟧ Two.\n\n## Chapter 2\n\n⟦¶ 2.1⟧ Three.\n"


class FullText(TempWorkspace):
    def check(self, body=PAGES, header=None, **fields) -> dict:
        head = (HEADER if header is None else header) | fields
        path, out = self.tmp / "text.md", self.tmp / "out.json"
        front = "".join(f"{k}: {v}\n" for k, v in head.items() if v is not None)
        path.write_text((f"---\n{front}---\n" if head else "") + body, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            code = check_fulltext.main(["check_fulltext", str(path), "--json", str(out)])
        got = json.loads(out.read_text())
        self.assertEqual(code, 1 if got["fails"] else 0)
        self.assertIn(f"Result: {len(got['fails'])} FAIL, {len(got['warns'])} WARN", said.getvalue())
        return got

    def fails(self, reason: str, *a, **kw):
        got = self.check(*a, **kw)["fails"]
        self.assertIn(reason, " | ".join(got))

    def test_a_sound_text_passes(self):
        got = self.check()
        self.assertEqual((got["fails"], got["warns"]), ([], []))
        self.assertEqual(got["info"]["printed_pages"], "3 markers, arabic 1-3")
        got = self.check(PARAS, location_scheme="paragraph")
        self.assertEqual((got["fails"], got["info"]["paragraph_markers"]), ([], 3))

    def test_header(self):
        self.fails("no YAML front matter", header={})
        for key in check_fulltext.REQUIRED:
            with self.subTest(key):
                self.fails(f"missing '{key}'", **{key: None})
        self.fails("extraction_status = 'probably'", extraction_status="probably")
        self.fails("open_issues = 'some' is not a number", open_issues="some")
        self.fails("must name its permanent source", derived="true")
        self.assertEqual(self.check(derived="true", source_sha256="abc")["fails"], [])
        self.assertIn("'published' is empty", self.check(published="")["warns"][0])

    def test_pages_lost_repeated_or_out_of_order(self):
        self.fails("pages 2-2 missing between p. 1 and p. 3", PAGES.replace("⟦PDF 2 · p. 2⟧ ", "⟦PDF 2⟧ "))
        self.fails("printed page 1 follows page 1 (backwards or repeated)", PAGES.replace("p. 2", "p. 1"))
        self.fails("printed page 1 follows page 5", PAGES.replace("p. 2", "p. 5").replace("p. 3", "p. 1"))
        self.fails("PDF page 9 follows PDF page 2", PAGES.replace("PDF 3", "PDF 9"))
        self.fails("roman page(s) repeated: iv", "⟦p. iv⟧ a\n\n⟦p. iv⟧ b\n\n" + PAGES)
        self.fails("there are no ⟦p. n⟧ markers", PARAS)
        self.fails("there are no ⟦¶ c.n⟧ markers", PAGES, location_scheme="paragraph")
        self.fails("¶ 1.4 follows ¶ 1.1", PARAS.replace("1.2", "1.4"), location_scheme="paragraph")

    def test_a_missing_page_must_be_declared_and_the_text_unverified(self):
        body = PAGES.replace("⟦PDF 2 · p. 2⟧ The second page.", "⟦issue: missing-page: p. 2 was not photographed⟧")
        self.assertEqual(self.check(body, open_issues="1", extraction_status="unverified")["fails"], [])
        self.fails("extraction_status must be 'unverified'", body, open_issues="1", extraction_status="verified")
        self.fails("1 ⟦issue: …⟧ marker(s) in the body, but open_issues = 0", body, extraction_status="unverified")

    def test_a_marker_shown_as_an_example_is_not_a_page(self):
        self.assertEqual(self.check(PAGES + "\nMarkers look like `⟦p. 9⟧`.\n\n```\n⟦p. 1⟧\n```\n")["fails"], [])

    def test_structure(self):
        self.fails("'## Chapter 2' has no text", PAGES.split("⟦PDF 3")[0])
        self.assertIn("title-only part page", " ".join(self.check(PAGES + "\n## Part Two\n")["warns"]))
        self.fails("1 {Sidebar} but 0 {End of sidebar}", PAGES + "\n{Sidebar} An aside.\n")

    def test_signs_of_damage_are_warnings(self):
        long = "This paragraph is printed twice in the text because a page was read two times over by mistake, and it is long. "
        for body, reason in (
            (f"\n{long * 2}\n\n{long * 2}\n", "1 paragraph(s) appear more than once"),
            ("\nA lost \ufffd letter.\n", "1 replacement character(s)"),
            ("\nA soft\u00adhyphen.\n", "1 soft hyphen(s)"),
            ("\nA control\x07 character.\n", "1 control character(s)"),
            ("\nThe exam- ple.\n", "broken hyphenation: 1"),
            ("\nThe nextWord here.\n", "words run together: 1"),
            ("\nIt stops here without\n\nany punctuation.\n", "split sentences: 1"),
            ("\n⟦page 7⟧ Text.\n", "1 marker(s) in an unknown form"),
            ("\n## Chapter 1\n\nAgain.\n", "repeated heading(s): Chapter 1"),
        ):
            with self.subTest(reason):
                got = self.check(PAGES + body)
                self.assertEqual(got["fails"], [])
                self.assertIn(reason, " | ".join(got["warns"]))

    def test_usage(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check_fulltext.main(["check_fulltext"]), 2)
