"""The three-level summary checker (contrib/bookcap_contrib/fwtools/check_summary.py) on an invented book:
a clean summary passes, and each injected defect is caught."""

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from bookcap_contrib.fwtools import check_summary as CS
from tests import prodfix


class TestCheckSummary(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cs-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pdf = self.tmp / "book.pdf"
        self.pdf.write_bytes(b"%PDF invented")
        self.src = self.tmp / "source.md"
        self.src.write_text(prodfix.source_text(prodfix.sha(self.pdf)), encoding="utf-8")
        self.sha = prodfix.sha(self.src)

    def check(self, text):
        s = self.tmp / "summary.md"
        s.write_text(text, encoding="utf-8")
        out = self.tmp / "r.json"
        with redirect_stdout(io.StringIO()):
            CS.main(["x", str(s), str(self.src), "--source", str(self.pdf), "--json", str(out)])
        return json.loads(out.read_text())

    def good(self):
        return prodfix.summary_text(self.sha, prodfix.sha(self.pdf))

    def test_clean_summary_passes(self):
        r = self.check(self.good())
        self.assertEqual(r["fails"], [])
        self.assertEqual(r["info"]["chapters_matched"], 2)
        self.assertEqual(r["info"]["copied_unquoted_words"], 0)

    def assertFails(self, text, code):
        r = self.check(text)
        self.assertTrue(any(f.startswith(code) for f in r["fails"]), (code, r["fails"]))
        return r

    def test_fabricated_quotation(self):
        self.assertFails(
            self.good().replace(
                "(p. 3).\n\n**Evidence.**", '(p. 3). He says "every leap is secretly a step" (p. 3).\n\n**Evidence.**'
            ),
            "S7",
        )

    def test_quotation_on_the_wrong_page(self):
        self.assertFails(
            self.good().replace(
                "**Qualifications.** Some",
                'The author speaks of "a bakery that added one new loaf" (p. 1).\n\n**Qualifications.** Some',
            ),
            "S7",
        )

    def test_citation_to_a_page_that_does_not_exist(self):
        self.assertFails(self.good().replace("(p. 4): start today", "(p. 44): start today"), "S5")

    def test_missing_chapter(self):
        t = self.good()
        start, end = t.index("### Chapter 2: Big Leaps"), t.index("### Closing argument")
        self.assertFails(t[:start] + t[end:], "S3")

    def test_verbatim_copying_without_quotation_marks(self):
        copied = (
            "Volunteers who kept a written log of their watering were far more likely to keep going than those who did not. "
            "The author reads this as evidence that tiny visible records make a habit easier to sustain over time."
        )
        r = self.assertFails(
            self.good().replace("**Qualifications.** A log", copied + " (p. 1)\n\n**Qualifications.** A log"), "S9"
        )
        self.assertGreater(r["info"]["copied_unquoted_words"], 30)

    def test_changed_number_is_flagged(self):
        r = self.check(self.good().replace("48 volunteers were followed", "84 volunteers were followed"))
        self.assertTrue(any(w.startswith("S10") for w in r["warns"]), r["warns"])

    def test_process_words_fail(self):
        self.assertFails(self.good().replace("**Thesis.** Durable", "**Thesis.** This summary says durable"), "S14")

    def test_missing_level_and_bloated_refresher(self):
        t = self.good()
        self.assertFails(t.replace("## Level 2: Conceptual Overview", "## Overview"), "S2")
        long = t.replace("**What the book concludes.**", "**What the book concludes.** " + "filler words here " * 400)
        self.assertFails(long, "S2")

    def test_repetition_across_levels_warns(self):
        line = "Keeping a log of a habit raises the chance of continuing it, because the log makes effort visible"
        r = self.check(self.good().replace("**Thesis.** Durable change", f"**Thesis.** {line}. Durable change"))
        self.assertTrue(any(w.startswith("S11") for w in r["warns"]), r["warns"])

    def test_source_text_hash_must_match(self):
        self.assertFails(prodfix.summary_text("0" * 64, prodfix.sha(self.pdf)), "S1")


if __name__ == "__main__":
    unittest.main()
