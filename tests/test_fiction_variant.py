"""The fiction variant (summary-framework SUMMARY_FICTION.md): the checker accepts `### The ending` and
**Events.** sections when the front matter says `form: fiction`, and the agent briefs all take the fiction note."""

import io
import json
import shutil
import string
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from bookcap_contrib import produce
from bookcap_contrib.agents import BRIEFS
from bookcap_contrib.fwtools import check_summary as CS
from tests import prodfix


class FictionChecker(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fic-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pdf = self.tmp / "book.pdf"
        self.pdf.write_bytes(b"%PDF invented")
        self.src = self.tmp / "source.md"
        self.src.write_text(prodfix.source_text(prodfix.sha(self.pdf)), encoding="utf-8")
        self.good = prodfix.summary_text(prodfix.sha(self.src), prodfix.sha(self.pdf))

    def check(self, text):
        s = self.tmp / "summary.md"
        s.write_text(text, encoding="utf-8")
        out = self.tmp / "r.json"
        with redirect_stdout(io.StringIO()):
            CS.main(["x", str(s), str(self.src), "--source", str(self.pdf), "--json", str(out)])
        return json.loads(out.read_text())

    def fictional(self, text):
        return (
            text.replace("validation_status:", "form: fiction\nvalidation_status:", 1)
            .replace("### Closing argument", "### The ending")
            .replace("**Argument.**", "**Events.**")
            .replace("**Thesis.**", "**Premise.**")
            .replace("takeaways", "Themes")
        )

    def test_fiction_layout_passes_and_is_reported(self):
        r = self.check(self.fictional(self.good))
        self.assertEqual(r["fails"], [])
        self.assertEqual(r["info"]["form"], "fiction")
        self.assertFalse([w for w in r["warns"] if "**Events.**" in w or "'thesis'" in w], r["warns"])

    def test_fiction_without_the_ending_fails(self):
        t = self.fictional(self.good).replace("### The ending", "### Closing argument")
        self.assertTrue(any("The ending" in f for f in self.check(t)["fails"]))

    def test_nonfiction_unchanged(self):
        r = self.check(self.good)
        self.assertEqual(r["fails"], [])
        self.assertEqual(r["info"]["form"], "nonfiction")


class FictionBriefs(unittest.TestCase):
    def test_every_brief_takes_the_form_note(self):
        for name in ("write", "validate", "correct", "recheck"):
            fields = {f for _, f, _, _ in string.Formatter().parse((BRIEFS / f"{name}.md").read_text()) if f}
            self.assertIn("form_note", fields, name)

    def test_note_names_the_variant(self):
        self.assertIn("SUMMARY_FICTION.md", produce.FICTION_NOTE)
        self.assertIn("The ending", produce.FICTION_NOTE)


class RomanChapterKeys(unittest.TestCase):
    def test_no_match_inside_a_longer_numeral(self):
        self.assertFalse(CS.key_contains("chapter ii", "chapter i"))
        self.assertFalse(CS.key_contains("chapter viii", "chapter v"))
        self.assertTrue(CS.key_contains("chapter 3 the open window", "chapter 3"))
        self.assertTrue(CS.key_contains("introduction why i keep a garden", "introduction"))


if __name__ == "__main__":
    unittest.main()
