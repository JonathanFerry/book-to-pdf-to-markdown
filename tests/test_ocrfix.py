"""Recorded OCR repairs and flags (bookcap/ocrfix/, analysis.flag_suspect_words).

Each test reproduces a failure measured in the live 208-page pilot and proves the repair is
conservative: it fixes the measured case and leaves the look-alike legitimate text alone."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from bookcap import analysis, ocrfix
from tests.helpers import needs_word_list

VOCAB_PAGE = {
    "lines": [{"text": "for the people said if journal fourth team around clerk said for if", "words": []}] * 3
}


def page(*texts):
    return {
        "width": 1000,
        "height": 1500,
        "lines": [{"text": t, "words": [], "box": [100, 200 + 40 * k, 600, 30]} for k, t in enumerate(texts)],
    }


class TestQuoteRepair(unittest.TestCase):
    def run_fix(self, *texts):
        p = page(*texts)
        n = ocrfix.repair_quotes([p, VOCAB_PAGE])
        return n, [ln["text"] for ln in p["lines"]], p

    def test_garbage_becomes_closing_quote_only_when_open(self):
        n, out, p = self.run_fix('She wrote "The plan works wellẠại', "Then the bus leftại")
        self.assertEqual(out, ['She wrote "The plan works well"', "Then the bus left"])
        self.assertEqual(n, 2)
        self.assertEqual(p["lines"][0]["text_raw"], 'She wrote "The plan works wellẠại')
        self.assertEqual(p["lines"][0]["repairs"][0]["kind"], "garbled_quote")

    def test_real_capital_I_after_garbage_is_kept(self):
        _, out, _ = self.run_fix("the bridge was closed.ạẠạIf the river rises")
        self.assertEqual(out, ["the bridge was closed. If the river rises"])

    def test_garbage_i_before_known_word_is_removed(self):
        _, out, _ = self.run_fix('"we can fix itạẠạisaid the clerk')
        self.assertEqual(out, ['"we can fix it" said the clerk'])

    def test_glued_i_before_garbage_follows_the_books_vocabulary(self):
        _, out, _ = self.run_fix('"worth asking foriạiạ')
        self.assertEqual(out, ['"worth asking for"'])

    def test_glued_i_only_inside_an_open_quotation(self):
        if not ocrfix.dictionary():
            self.skipTest("no system word list")
        _, out, _ = self.run_fix('"Notes from the Teami Weekly blog', "Our guide Jimi met us and the ability-")
        self.assertEqual(out[0], '"Notes from the Team" Weekly blog')
        self.assertEqual(out[1], "Our guide Jimi met us and the ability-")

    def test_non_english_documents_untouched(self):
        p = page("xin chào bạn")
        self.assertEqual(ocrfix.repair_quotes([p], "vi-VT"), 0)
        self.assertEqual(p["lines"][0]["text"], "xin chào bạn")


class TestFolioRepair(unittest.TestCase):
    def test_misread_folio_fixed_only_to_the_predicted_number(self):
        p = page("A RUNNING HEAD 8I", "body text")
        self.assertEqual(ocrfix.repair_folio(p, 81, [0]), 1)
        self.assertEqual(p["lines"][0]["text"], "A RUNNING HEAD 81")
        q = page("A RUNNING HEAD 8I")
        self.assertEqual(ocrfix.repair_folio(q, 82, [0]), 0)
        self.assertEqual(q["lines"][0]["text"], "A RUNNING HEAD 8I")

    def test_recovery_skips_a_number_already_on_the_page(self):
        p = page("22 RUNNING HEAD", "body")
        p["lines"][0]["box"] = [100, 20, 300, 30]
        # a native helper that must not be called
        self.assertFalse(ocrfix.recover_folio(p, Path("/nonexistent.png"), 22, Path("/bin/false")))


class TestSuspectFlags(unittest.TestCase):
    def test_flags_italic_misreads_and_unread_dropcaps(self):
        o = page("NE MORNING, AFTER the rain stopped we walked out", "the Fournal of Field Studies and the journal")
        o["lines"][0]["box"] = [100, 300, 700, 30]
        pa = analysis.PageAnalysis(1, 1000, 1500, [0, 1], {0: "body", 1: "body"}, None, None, None, 1, 1.0, [], 80)
        unknown = {"Fournal", "ne", "NE"}

        def spell(words, lang="en"):
            return {w for w in words if w in unknown or w in {"fne", "bne"}}

        with mock.patch("bookcap.native.spell_unknown", side_effect=spell):
            analysis.flag_suspect_words([(o, pa)])
        kinds = {(f["kind"], f.get("suggestion")) for f in pa.flags}
        self.assertIn(("possible_misread", "journal"), kinds)
        self.assertTrue(any(k == "possible_dropcap" for k, _ in kinds))
        # flags never change the text
        self.assertEqual(o["lines"][1]["text"], "the Fournal of Field Studies and the journal")


if __name__ == "__main__":
    unittest.main()


class TestGlyphRepairs(unittest.TestCase):
    @needs_word_list
    def test_digit_and_j_confusions_fixed_only_where_certain(self):
        from bookcap import ocrfix

        ocrs = [
            {
                "lines": [
                    {"text": "In 201I the Fournal reported I0 cases (pubI53)."},
                    {"text": "The Journal was cited. I think Fred is right."},
                    {"text": "The Journal again, Chapter II and I agree."},
                ]
            }
        ]
        n = ocrfix.repair_glyphs(ocrs)
        self.assertEqual(ocrs[0]["lines"][0]["text"], "In 2011 the Journal reported 10 cases (pub153).")
        self.assertEqual(ocrs[0]["lines"][1]["text"], "The Journal was cited. I think Fred is right.")
        self.assertIn("Chapter II and I agree", ocrs[0]["lines"][2]["text"])  # roman numerals and the pronoun stay
        self.assertGreaterEqual(n, 3)


class TestSpreads(unittest.TestCase):
    def test_two_page_spreads_detected_from_the_printed_sequence(self):
        from bookcap.analysis import pages_per_screen

        spread = [(i, 2 * i) for i in range(5, 15)]
        self.assertEqual(pages_per_screen(spread), 2)
        single = [(i, i - 4) for i in range(5, 40)]
        self.assertEqual(pages_per_screen(single), 1)
        single_with_one_gap = single[:10] + [(p, n + 1) for p, n in single[10:]]
        self.assertEqual(pages_per_screen(single_with_one_gap), 1)  # a real gap is not mistaken for spreads


class Lookalikes(unittest.TestCase):
    @needs_word_list
    def test_latin_line_fixed_russian_left_alone(self):
        from bookcap import ocrfix

        o = {
            "lines": [
                {"text": "З Мау 1905", "words": [{"text": "З"}, {"text": "Мау"}, {"text": "1905"}]},
                {"text": "Жизнь и судьба", "words": [{"text": "Жизнь"}]},
            ]
        }
        self.assertEqual(ocrfix.fix_lookalikes(o), 2)
        self.assertEqual(o["lines"][0]["text"], "3 May 1905")
        self.assertEqual(o["lines"][1]["text"], "Жизнь и судьба")
