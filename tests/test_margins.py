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

    def test_a_scanners_stamp_goes_wherever_it_stands(self):
        for text in ("Digitized by Example", "Univ Anywhere —Digitized by Example ®", "• Digitised by Example"):
            for x in (100, 640):
                with self.subTest(text=text, x=x):  # on one page only, and close to the text
                    pairs, _ = analyzed([page(bottom=[ln(text, x, 1308, h=24)]), page(), page()])
                    self.assertEqual(set(kept(pairs[0])), {SENTENCE})
        said = "It was digitized by hand"
        self.assertIn(said, kept(analyzed([page([ln(said, 100, 165)]), page(), page()])[0][0]))

    def test_first_lines_that_differ_stay(self):
        firsts = ["They had waited", "A bridge of stone", "Nobody came back", "It rained all day", "The river rose"]
        pairs, _ = analyzed([page(first=f) for f in firsts])
        for p, f in zip(pairs, firsts, strict=True):
            self.assertIn(f, kept(p))

    def test_numbers_that_do_not_count_on_stay(self):
        pairs, _ = analyzed([page([ln(str(n), 400, 165, 40)]) for n in (12, 700, 3, 88, 41)])
        self.assertTrue(all(pa.printed is None for _, pa in pairs))
        self.assertIn("700", kept(pairs[1]))


def opened_by(titles, **k):
    """Pages that each open with a title, with their page numbers (30, 31 ...) at the foot."""
    return [page([ln(t, 400, 165, **k)], [ln(str(30 + n), 480, 1400, 40)]) for n, t in enumerate(titles)]


class TestTextThatLooksLikeAMargin(unittest.TestCase):
    """What stands at a page's edge but is the book's own text stays in it."""

    def assert_kept(self, pages, texts, printed=None):
        pairs, _ = analyzed(pages)
        for pair, t in zip(pairs, texts, strict=True):
            for want in t if isinstance(t, (list, tuple)) else [t]:
                self.assertIn(want, kept(pair))
        if printed:
            self.assertEqual([pa.printed for _, pa in pairs], printed)

    def test_titles_that_count_on(self):
        series = {
            "roman": ["SONNET " + r for r in ("XII", "XIII", "XIV", "XV", "XVI", "XVII")],
            "sections": [f"Exercise 3.{k}" for k in range(1, 7)],
            "dates": [f"January {k}, 1916" for k in range(3, 9)],
            "days": [f"January {k}th" for k in range(4, 10)],
            "words": ["LETTER THE TWENTY-" + w for w in ("FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH", "NINTH")],
            "years": [str(k) for k in range(1914, 1920)],
            "poems": [str(k) for k in range(1, 7)],
        }
        for name, titles in series.items():
            with self.subTest(name):
                self.assert_kept(opened_by(titles), titles, [str(30 + k) for k in range(6)])

    def test_numbered_poems_after_the_front_matter_do_not_number_the_pages(self):
        ps = [page([ln(str(n - 3), 400, 165, 40)] if n > 3 else [], [ln(str(1 + n), 480, 1400, 40)]) for n in range(12)]
        pairs, _ = analyzed(ps)
        self.assertEqual([pa.printed for _, pa in pairs], [str(1 + n) for n in range(12)])
        self.assertIn("4", kept(pairs[7]))

    def test_a_chapters_title_in_bigger_type_than_its_running_head(self):
        for head_y in (120, 165):  # found by the page alone, and by its neighbours
            for y in (200, 260, 310):
                with self.subTest(head=head_y, title=y):
                    ps = [
                        page([ln("THE COPPER SHORE", 350, head_y), ln(str(30 + n), 860, head_y, 40)]) for n in range(6)
                    ]
                    body = [ln(SENTENCE, 100, 500 + 45 * k, 800) for k in range(18)]
                    ps[0]["lines"] = [ln("THE COPPER SHORE", 300, y, 400, 60), *body, ln("30", 480, 1400, 40)]
                    pairs, _ = analyzed(ps)
                    self.assertIn("THE COPPER SHORE", kept(pairs[0]))
                    self.assertNotIn("THE COPPER SHORE", kept(pairs[2]))

    def test_last_lines_that_repeat(self):
        for last in ("Amen.", "Serves 4", "Method"):
            with self.subTest(last):
                foot = [ln(last, 100, 1310), ln("30", 480, 1400, 40)]
                ps = [page(bottom=[foot[0], ln(str(30 + n), 480, 1400, 40)]) for n in range(6)]
                self.assert_kept(ps, [last] * 6)

    def test_a_tables_column_heads_on_every_page(self):
        heads_ = ["Year", "Sales", "Cost"]
        ps = [page([ln(t, 100 + 300 * k, 165) for k, t in enumerate(heads_)]) for _ in range(5)]
        self.assert_kept(ps, [heads_] * 5)

    def test_a_first_line_of_verse_level_with_the_page_number(self):
        first = ["Now sleeps the mill", "Cold was the ford", "Nine herons rose", "Who lit the lamp", "The tide forgot"]
        ps = [page([ln(t, 100, 165), ln(str(30 + n), 860, 165, 40)]) for n, t in enumerate(first)]
        self.assert_kept(ps, first, [str(30 + n) for n in range(5)])

    def test_one_neighbour_is_not_enough(self):
        ps = [page() for _ in range(6)]
        for n in (2, 3):
            ps[n] = page([ln("A SAMPLE TITLE", 350, 165)])
        self.assert_kept(ps[2:4], ["A SAMPLE TITLE"] * 2)
        self.assert_kept(ps, [[], [], "A SAMPLE TITLE", "A SAMPLE TITLE", [], []])

    def test_a_row_of_two_short_pieces_is_not_one_head(self):
        """A table's heads or two columns of verse, printed on three pages only."""
        ps = [page() for _ in range(7)]
        for n in (2, 3, 4):
            ps[n] = page([ln("YEAR", 250, 165), ln("COST", 700, 165)])
        self.assert_kept(ps[2:5], [["YEAR", "COST"]] * 3)

    def test_a_last_line_close_to_the_text(self):
        ps = [page(bottom=[ln("THE COPPER SHORE", 380, 1308)]) for _ in range(6)]
        self.assert_kept(ps, ["THE COPPER SHORE"] * 6)

    def test_titles_at_different_heights(self):
        ps = [page([ln("A SAMPLE TITLE", 350, y)]) for y in (40, 110, 180, 40, 110, 180)]
        for p in ps:
            p["lines"][1:] = [ln(SENTENCE, 100, 330 + 45 * k, 800) for k in range(22)]
        pairs = [(o, analysis.analyze_page(n, o)) for n, o in enumerate(ps, 1)]
        for _, pa in pairs:
            pa.roles[0] = "body"  # as where one page alone can't tell
        self.assertEqual(analysis.recover_margin_lines(pairs), {})

    def test_a_refrain_in_the_middle_of_the_page(self):
        ps = [page(rows=0) for _ in range(6)]
        for p in ps:
            p["lines"] = [ln("SING, RIVER", 400, 640), *[ln(SENTENCE, 100, 760 + 45 * k, 800) for k in range(6)]]
        self.assert_kept(ps, ["SING, RIVER"] * 6)

    def test_short_labels_with_a_number_number_no_page(self):
        for label in ("Rule", "Night"):
            with self.subTest(label):
                tops = [f"{label} {k}" for k in range(31, 37)]
                pairs, _ = analyzed([page([ln(t, 100, 165)]) for t in tops])
                self.assertEqual([pa.printed for _, pa in pairs], [None] * 6)

    def test_two_pages_that_count_on_are_not_enough(self):
        ps = [page() for _ in range(6)]
        for n in (2, 3):
            ps[n] = page([ln(str(1914 + n), 480, 165, 60)])
        self.assert_kept(ps[:], [[], [], "1916", "1917", [], []])

    def test_a_page_of_lines_without_height(self):
        flat = {"width": W, "height": H, "lines": [ln("some words", 1, 50 * k, h=0) for k in range(8)]}
        analyzed([flat] * 3)


class TestHeadsWithAFlaw(unittest.TestCase):
    def test_a_page_number_misread_or_lost(self):
        for k, wrong in ((4, "4A"), (4, None), (3, "48")):
            with self.subTest(wrong):
                hs = heads()
                hs[k] = [hs[k][0]] + ([ln(wrong, hs[k][1]["box"][0], 163, 40)] if wrong else [])
                pairs, _ = analyzed([page(h) for h in hs])
                self.assertEqual(set(kept(pairs[k])), {SENTENCE})

    def test_a_head_at_the_side_with_the_number_at_the_foot(self):
        row = [ln("A Guide to Copper Shores", 100, 165), ln("Section I: Boats", 660, 165)]
        pairs, _ = analyzed([page(row, [ln(str(30 + k), 480, 1400, 40)]) for k in range(6)])
        self.assertEqual(set(kept(pairs[2])), {SENTENCE})

    def test_one_numbered_neighbour_does_not_make_a_head(self):
        tops = [
            ("A SAMPLE TITLE", "42"),
            ("THE SECOND CHAPTER", "43"),
            ("OTHER MATTERS", "44"),
            ("A SAMPLE TITLE", None),
        ]
        ps = [page([ln(t, 350, 165), *([ln(n, 860, 163, 40)] if n else [])]) for t, n in tops]
        pairs, _ = analyzed([*ps, page(), page()])
        self.assertIn("A SAMPLE TITLE", kept(pairs[3]))

    def test_a_number_above_the_scanners_stamp(self):
        stamp = ln("Digitized by Example", 350, 1480)
        pairs, _ = analyzed([page(bottom=[ln(str(30 + k), 480, 1350, 40), stamp], rows=22) for k in range(6)])
        self.assertEqual([pa.printed for _, pa in pairs], [str(30 + k) for k in range(6)])
        self.assertEqual(set(kept(pairs[2])), {SENTENCE})

    def test_a_recovered_head_is_no_heading(self):
        pairs = [(o, analysis.analyze_page(n, o)) for n, o in enumerate([page(h) for h in heads()], 1)]
        for _, pa in pairs:
            pa.roles[0], pa.heading_lines = "heading", [0]
        analysis.analyze_book(pairs, "pdf")
        self.assertEqual([pa.heading_lines for _, pa in pairs], [[]] * 8)

    def test_the_number_is_part_of_the_heads_line(self):
        pairs, _ = analyzed([page([ln(f"A SAMPLE TITLE {60 + k}", 350, 165)]) for k in range(6)])
        self.assertEqual([pa.printed for _, pa in pairs], [str(60 + k) for k in range(6)])
        self.assertEqual(set(kept(pairs[2])), {SENTENCE})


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

    def test_words_the_list_leaves_out(self):
        known = KNOWN | {"plan", "neighbor", "realize", "theater", "program", "travel", "catalog"}
        s = "the neighbour planned and the theatre of the programme realised to the website they had travelled near email"
        self.assertEqual(self.flags([page(sentence=s) for _ in range(5)], words=known), [])

    def test_a_word_broken_over_two_lines_is_not_two_misreadings(self):
        rows = [
            "the old house of the river and the bri-",
            "dge to where they had waited near the hou-",
            "se and the river",
        ]
        ps = [page() for _ in range(5)]
        for p in ps:
            p["lines"] = [ln(rows[k % 3], 100, 230 + 45 * k, 800) for k in range(24)]
        self.assertEqual(self.flags(ps), [])

    def test_misread_small_words_do_not_hide_the_book(self):
        for s in (
            "tbe old hause ot tbe riuer aud tbe lridge tu mhere tbey had maited near",
            "the 0ld h0use 0f the river and the br1dge t0 where they had wa1ted near",
        ):
            with self.subTest(s):
                self.assertEqual(len(self.flags([page(sentence=s) for _ in range(5)])), 1)

    def test_numbers_with_letters_are_not_misreadings(self):
        s = "the 4th of the river and the 2d house to the old bridge where they waited 10s near the 3rd"
        self.assertEqual(self.flags([page(sentence=s) for _ in range(5)]), [])

    def test_a_short_page_is_not_judged(self):
        self.assertEqual(self.flags([page(sentence=self.BAD, rows=3) for _ in range(5)]), [])

    def test_two_pages_in_five_make_the_book(self):
        for bad, flagged in ((3, 0), (4, 1)):
            with self.subTest(bad):
                ps = [page(sentence=self.BAD if k < bad else SENTENCE) for k in range(10)]
                self.assertEqual(len(self.flags(ps)), flagged)

    def test_the_flag_stops_the_book(self):
        from bookcap import validate

        self.assertIn("misread_text", validate.BLOCKING)


if __name__ == "__main__":
    unittest.main()
