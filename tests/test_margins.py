"""Running heads, page numbers and misread text that only show across a scanned book's pages."""

import unittest
from unittest import mock

from bookcap import analysis

W, H = 1000, 1600
KNOWN = {"the", "of", "and", "to", "river", "house", "was", "near", "old", "bridge", "where", "they", "had", "waited"}
SENTENCE = "the old house of the river and the bridge to where they had waited near"


def ln(text, x, y, w=None, h=30):
    return {"text": text, "box": [x, y, w or 14 * len(text), h], "confidence": 1.0}


def page(top=(), bottom=(), first=None, sentence=SENTENCE, rows=24):
    """A scan's page: its head at 10% of the height with an ordinary gap under it."""
    body = [ln(sentence, 100, 230 + 45 * k, 800) for k in range(rows)]
    if first:
        body[0] = ln(first, 100, 230, 800)
    return {"width": W, "height": H, "lines": [*top, *body, *bottom]}


def analyzed(pages, route="pdf"):
    pairs = [(o, analysis.analyze_page(n, o)) for n, o in enumerate(pages, 1)]
    return pairs, analysis.analyze_book(pairs, route)


def kept(pair):
    o, pa = pair
    return [o["lines"][i]["text"] for i in pa.order if pa.roles.get(i) in ("body", "heading", "footnote")]


def heads(n0=40, n=8):
    """Alternating heads, as left and right pages print them, with a number at the outer edge."""
    out = []
    for k in range(n):
        left = k % 2 == 0
        out.append(
            [
                ln("A SAMPLE TITLE" if left else "THE SECOND CHAPTER", 350, 165),
                ln(str(n0 + k), 100 if left else 860, 163, 40),
            ]
        )
    return out


class TestRecoveredMargins(unittest.TestCase):
    def test_heads_and_numbers_leave_the_text_and_number_the_pages(self):
        pairs, book = analyzed([page(h) for h in heads()])
        for k, (o, pa) in enumerate(pairs):
            self.assertEqual(set(kept((o, pa))), {SENTENCE})
            self.assertEqual(pa.printed, str(40 + k))
        self.assertIn("asampletitle", book["running_heads"])

    def test_a_reader_apps_screens_keep_their_own_rules(self):
        with (
            mock.patch.object(analysis, "recover_margin_lines") as rec,
            mock.patch.object(analysis, "misread_pages") as mis,
            mock.patch.object(analysis, "flag_suspect_words"),
        ):
            analyzed([page(h) for h in heads()], "capture")
        rec.assert_not_called()
        mis.assert_not_called()

    def test_an_ocr_slip_in_the_head_is_still_the_head(self):
        hs = heads()
        hs[4][0]["text"] = "A SAMPIE TITLE"
        pairs, _ = analyzed([page(h) for h in hs])
        self.assertNotIn("A SAMPIE TITLE", kept(pairs[4]))

    def test_a_chapters_title_with_the_words_of_its_running_head_stays(self):
        hs = heads()
        hs[3] = [ln("A SAMPLE TITLE", 350, 420)]
        ps = [page(h) for h in hs]
        ps[3]["lines"] = [hs[3][0], *[ln(SENTENCE, 100, 600 + 45 * k, 800) for k in range(15)]]
        pairs, _ = analyzed(ps)
        self.assertIn("A SAMPLE TITLE", kept(pairs[3]))

    def test_numbered_openers_are_titles(self):
        for label in ("CHAPTER XI{}", "PART {}", "Rule {}", "CHAPTER {}"):
            with self.subTest(label):
                tops = [label.format("I" * (k + 1) if "X" in label else k + 1) for k in range(6)]
                pairs, _ = analyzed([page([ln(t, 400, 165)]) for t in tops])
                for p, t in zip(pairs, tops, strict=True):
                    self.assertIn(t, kept(p))

    def test_a_chapter_head_repeated_word_for_word_goes(self):
        pairs, _ = analyzed([page([ln("CHAPTER THIRTEEN", 400, 165)]) for _ in range(6)])
        self.assertEqual(set(kept(pairs[2])), {SENTENCE})

    def test_a_number_in_brackets_at_the_foot(self):
        pairs, _ = analyzed([page(bottom=[ln(f"[ {199 + k} ]", 450, 1350)], rows=22) for k in range(6)])
        self.assertEqual([pa.printed for _, pa in pairs], [str(199 + k) for k in range(6)])
        self.assertEqual(set(kept(pairs[1])), {SENTENCE})

    def test_text_level_with_the_page_number_stays(self):
        ps = [page(bottom=[ln(str(20 + k), 480, 1350, 40)], rows=22) for k in range(6)]
        ps[2]["lines"].append(ln("is hidden.", 100, 1350))
        pairs, _ = analyzed(ps)
        self.assertIn("is hidden.", kept(pairs[2]))
        self.assertEqual(pairs[2][1].printed, "22")

    def test_a_scanners_stamp_goes(self):
        pairs, _ = analyzed([page(bottom=[ln("Digitized by Example", 350, 1400, h=50)]) for _ in range(5)])
        self.assertEqual(set(kept(pairs[0])), {SENTENCE})

    def test_first_lines_that_differ_stay(self):
        firsts = ["They had waited", "A bridge of stone", "Nobody came back", "It rained all day", "The river rose"]
        pairs, _ = analyzed([page(first=f) for f in firsts])
        for p, f in zip(pairs, firsts, strict=True):
            self.assertIn(f, kept(p))

    def test_numbers_that_do_not_count_on_stay(self):
        pairs, _ = analyzed([page([ln(str(n), 400, 165, 40)]) for n in (12, 700, 3, 88, 41)])
        self.assertTrue(all(pa.printed is None for _, pa in pairs))
        self.assertIn("700", kept(pairs[1]))


class TestMisreadText(unittest.TestCase):
    BAD = "the ald hause of the riuer and the lridge to mhere they had maited near"

    def flags(self, pages, route="pdf", words=KNOWN):
        with mock.patch.object(analysis.wordlist, "_DICT", words):
            return [f for f in analyzed(pages, route)[1]["flags"] if f["kind"] == "misread_text"]

    def test_a_book_misread_throughout_is_flagged(self):
        (f,) = self.flags([page(sentence=self.BAD) for _ in range(5)])
        self.assertEqual(f["severity"], "review")
        self.assertIn("5 of 5 pages", f["detail"])

    def test_a_few_bad_pages_are_not_the_book(self):
        self.assertEqual(self.flags([page(sentence=self.BAD if k < 2 else SENTENCE) for k in range(10)]), [])

    def test_names_do_not_count(self):
        s = "the house of Zorblax and the river of Quimby to the old bridge where they waited"
        self.assertEqual(self.flags([page(sentence=s) for _ in range(5)]), [])

    def test_other_languages_and_systems_without_a_word_list_are_not_judged(self):
        es = "la casa vieja del puente donde esperaban cerca de las aguas del rio grande"
        self.assertEqual(self.flags([page(sentence=es) for _ in range(5)]), [])
        self.assertEqual(self.flags([page(sentence=self.BAD) for _ in range(5)], words=set()), [])

    def test_the_flag_stops_the_book(self):
        from bookcap import validate

        self.assertIn("misread_text", validate.BLOCKING)


if __name__ == "__main__":
    unittest.main()
