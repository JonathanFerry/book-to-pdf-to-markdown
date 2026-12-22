"""contrib/library/reader_gaps.py: the lines a reader leaves out of a page's text are put back from the page's PDF,
only where the page shows exactly what is missing. Every page here is invented and laid out in the test."""

import collections
import contextlib
import importlib
import io
import json
import shutil
import sys
import unittest
from pathlib import Path

from tests import test_library_build as lb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "contrib" / "library"))
import reader_gaps as G  # noqa: E402

LEFT, TOP, STEP, LETTER = 50, 60, 20, 6
BODY = [
    "The keeper of the orchard walked along the frozen wall",
    "and counted every lantern twice before the bell rang.",
    "Nobody had told him that the river gate was open.",
]
MORE = [
    "In spring the children painted the ladders blue again,",
    "though the oldest of them said that green was better.",
    "The argument went on until supper and long after it.",
]


def line(text, row, x=LEFT, size=12, letter=LETTER):
    y = TOP + row * STEP
    return G.Line(x, y, x + letter * len(text), y + size, text)


def page(*rows, extra=()):
    """A page with one printed line per row; None leaves a row empty."""
    lines = [line(r, i) if isinstance(r, str) else r for i, r in enumerate(rows) if r]
    return G.Page(400, 800, lines + list(extra))


def one(paras, *rows, **kw):
    """Repair page 1 of a one-page book: (its paragraphs, [(kind, text)])."""
    out, ch = G.repair({1: paras}, [page(*rows)], **kw)
    return out[1], [(c.kind, c.text) for c in ch]


class LastMark(unittest.TestCase):
    """The paragraph that opens a page comes without its last character."""

    def ends(self, given, printed, *below, second=None, prose=None):
        """What the first paragraph `given` (its last line, after BODY) becomes, and the kinds of change."""
        paras = [" ".join(BODY) + " " + given, *([second] if second else []), prose or " ".join(MORE)]
        got, ch = one(paras, *BODY, printed, *below, *MORE)
        self.assertEqual(got[1:], paras[1:])
        return got[0].removeprefix(" ".join(BODY) + " "), [k for k, _ in ch]

    def test_a_full_stop(self):
        self.assertEqual(self.ends("He went home", "He went home."), ("He went home.", ["last mark"]))

    def test_a_closing_quote_in_the_books_own_form(self):
        self.assertEqual(self.ends("“He went home.", '"He went home."'), ("“He went home.”", ["last mark"]))

    def test_the_last_figure_of_a_notes_number(self):
        self.assertEqual(self.ends("He went home.1", "He went home.14"), ("He went home.14", ["last mark"]))

    def test_an_ellipsis_is_one_character(self):
        self.assertEqual(self.ends("He went home", "He went home..."), ("He went home…", ["last mark"]))

    def test_a_letter_of_a_word_broken_at_the_foot_of_the_page(self):
        got, ch = one([" ".join(BODY) + " The children painted the lad"], *BODY, "The children painted the ladd-")
        self.assertTrue(got[0].endswith("painted the ladd"), got)
        self.assertEqual([k for k, _ in ch], ["last mark"])

    def test_a_paragraph_that_is_whole_stays(self):
        for given, printed in (("He went home.", "He went home."), ("11", "11"), ("He went home", "He went home")):
            self.assertEqual(self.ends(given, printed), (given, []))

    def test_a_mark_that_is_a_paragraph_of_its_own(self):
        self.assertEqual(self.ends("He went home", "He went home ...", second="…"), ("He went home", []))

    def test_a_comma_only_before_a_quotation(self):
        self.assertEqual(self.ends("The keeper said", "The keeper said,"), ("The keeper said", ["unsure"]))
        quoted = "“" + " ".join(MORE) + "”"
        self.assertEqual(self.ends("The keeper said", "The keeper said,", prose=quoted)[0], "The keeper said,")

    def test_a_character_ocr_is_likely_to_have_misread_is_reported(self):
        for given, printed in (
            ("He went home", "He went home3"),  # a figure right after a letter
            ("He went home.", "He went home.!"),  # a note's number read as a mark
            ("He went home.2", "He went home.2?"),
        ):
            self.assertEqual(self.ends(given, printed), (given, ["unsure"]))

    def carried_over(self, end, first=MORE[0]):
        """Page 2 opens with a paragraph from page 1 that ends as `end`, in the reader's text and in the PDF's."""
        rows = [*BODY, end, first, *MORE[1:]]
        pages = {1: ["The bell rang again and"], 2: [" ".join([*BODY, end]), " ".join([first, *MORE[1:]])]}
        out, ch = G.repair(pages, [page("The bell rang again and"), page(*rows)])
        self.assertEqual(out, pages)
        return [c.text.split("[")[-1] for c in ch]

    def test_an_end_the_pdfs_text_layer_lacks_too_is_reported(self):
        self.assertEqual(self.carried_over("He went home"), ["its paragraph ends without a mark]"])
        self.assertEqual(self.carried_over("“He went home."), ["a quotation opens and does not close]"])
        self.assertEqual(self.carried_over("“He went home."[1:]), [])
        self.assertEqual(self.carried_over("“He went home.", "“In spring the children painted the ladders,"), [])

    def test_a_checked_page_is_left_alone(self):
        got, ch = one([" ".join(BODY)[:-1], " ".join(MORE)], *BODY, *MORE, checked={1})
        self.assertEqual((got[0], ch), (" ".join(BODY)[:-1], []))


class StrayCopy(unittest.TestCase):
    """In place of a paragraph's one line on the page, the reader gives as many characters from the next line on."""

    def test_at_the_head_of_the_page(self):
        lost = "ladders in the frozen wall before the snow."
        got, ch = one([BODY[0][: len(lost)], " ".join(BODY), " ".join(MORE)], lost, *BODY, *MORE)
        self.assertEqual(got, [lost, " ".join(BODY), " ".join(MORE)])
        self.assertEqual([k for k, _ in ch], ["stray copy", "own line"])

    def test_at_the_foot_of_the_page(self):
        foot = "The river gate was the last thing on his mind"
        pages = {1: [" ".join(BODY), MORE[0][: len(foot)]], 2: [" ".join(MORE)]}
        out, ch = G.repair(pages, [page(*BODY, foot), page(*MORE)])
        self.assertEqual(out, {1: [" ".join(BODY), foot], 2: pages[2]})
        self.assertEqual(sorted(c.kind for c in ch), ["last line", "overrun"])

    def test_a_copy_stays_where_no_lost_line_can_be_put_back(self):
        paras = [BODY[0], " ".join(BODY), " ".join(MORE)]
        got, ch = one(paras, *BODY, *MORE)
        self.assertEqual(got, paras)
        self.assertNotIn("stray copy", [k for k, _ in ch])


class GivenTwice(unittest.TestCase):
    """A paragraph that holds others is given with their text in it, line under line, and then they come again."""

    ITEM, SECOND, THIRD = "1. Light the lanterns before dusk.", "Start at the river gate.", "Then climb to the mill."

    def cut(self, paras, *rows):
        got, ch = one([" ".join(BODY), *paras, " ".join(MORE)], *BODY, *rows, *MORE)
        self.assertEqual((got[0], got[-1]), (" ".join(BODY), " ".join(MORE)))
        return got[1:-1], ch

    def test_the_paragraphs_inside_a_list_item(self):
        rows = [self.ITEM, self.SECOND, self.THIRD]
        got, ch = self.cut(["\n".join(rows), self.SECOND, self.THIRD], *rows)
        self.assertEqual((got, ch), (rows, [("given twice", f"{self.SECOND} {self.THIRD}")]))

    def test_a_list_inside_a_list_item_that_has_no_text_of_its_own(self):
        rows = [self.ITEM, self.SECOND]
        got, ch = self.cut(["\n".join(rows), *rows], *rows)
        self.assertEqual((got, ch), (rows, [("given twice", " ".join(rows))]))

    def test_a_table_inside_a_list_item(self):
        cells = ["Lantern", "River gate", "Mill door", "Ladder"]
        inside = f"{self.ITEM}\n{cells[0]}\t \t{cells[1]}\n{cells[2]}\t \t{cells[3]}"
        got, ch = self.cut([inside, *cells], self.ITEM, *cells)
        self.assertEqual((got, [k for k, _ in ch]), ([self.ITEM, *cells], ["given twice"]))

    def test_a_line_the_book_prints_twice_stays_twice(self):
        got, ch = self.cut([f"{self.ITEM}\n{self.SECOND}", self.SECOND], self.ITEM, self.SECOND, self.SECOND)
        self.assertEqual((got, ch), ([f"{self.ITEM} {self.SECOND}", self.SECOND], []))

    def test_lines_that_do_not_come_again_at_once_stay(self):
        rows = [self.ITEM, self.SECOND, self.THIRD]
        got, ch = self.cut([f"{self.ITEM}\n{self.SECOND}", self.THIRD], *rows)
        self.assertEqual((got, ch), ([f"{self.ITEM} {self.SECOND}", self.THIRD], []))

    def test_a_checked_page_is_left_alone(self):
        paras = [f"{self.ITEM}\n{self.SECOND}", self.SECOND]
        got, ch = one(paras, self.ITEM, self.SECOND, checked={1})
        self.assertEqual((got, ch), ([f"{self.ITEM} {self.SECOND}", self.SECOND], []))


class PutBack(unittest.TestCase):
    def test_a_lost_first_line_is_joined_to_its_paragraph(self):
        got, ch = one([" ".join(BODY[1:]), " ".join(MORE)], *BODY, *MORE)
        self.assertEqual(got, [" ".join(BODY), " ".join(MORE)])
        self.assertEqual(ch, [("first line", BODY[0])])

    def test_a_word_broken_at_the_end_of_the_lost_line_is_made_whole(self):
        rows = ["The keeper of the orchard walked along the frozen or-", "chard wall and counted every lantern twice."]
        got, _ = one(["chard wall and counted every lantern twice.", " ".join(MORE)], *rows, *MORE)
        self.assertTrue(got[0].startswith("The keeper of the orchard walked along the frozen orchard wall and"), got[0])

    def test_joining_keeps_a_hyphen_the_book_writes_and_adds_no_space_after_a_dash(self):
        voc = collections.Counter(["well-known", "well-known", "orchard"])
        self.assertEqual(G._join("the well-", "known keeper", voc), "the well-known keeper")
        self.assertEqual(G._join("the or-", "chard wall", voc), "the orchard wall")
        self.assertEqual(G._join("the non-", "European keepers", voc), "the non-European keepers")
        self.assertEqual(G._join("the wall—", "or what was left", voc), "the wall—or what was left")
        self.assertEqual(G._join("the wall", "—or what was left", voc), "the wall—or what was left")
        self.assertEqual(G._join("the wall", "and the gate", voc), "the wall and the gate")

    def test_a_lost_last_line_ends_the_page(self):
        got, ch = one([" ".join(BODY)], *BODY, MORE[0])
        self.assertEqual(got, [" ".join(BODY), MORE[0]])
        self.assertEqual(ch, [("last line", MORE[0])])

    def test_a_word_broken_at_the_foot_of_the_page_keeps_no_hyphen(self):
        got, _ = one([" ".join(BODY)], *BODY, "In spring the children painted the ladders blue be-")
        self.assertEqual(got[1], "In spring the children painted the ladders blue be")  # as the reader breaks it

    def test_a_lost_line_beside_a_link_label(self):
        layout = [page(*BODY, "Return to the contents", *(MORE if n == 2 else ())) for n in range(1, 5)]
        paras = {n: [" ".join(BODY), *([" ".join(MORE)] if n == 2 else [])] for n in range(1, 5)}
        got, ch = G.repair(paras | {2: [" ".join(BODY), " ".join(MORE[1:])]}, layout)
        self.assertEqual((got, [(c.page, c.kind, c.text) for c in ch]), (paras, [(2, "first line", MORE[0])]))

    def test_a_lost_line_beside_words_in_a_picture(self):
        fig = {1: [(LEFT - 5, TOP + 3 * STEP - 5, 380, 20)]}
        rows = [*BODY, "lanterns lit in each winter", *MORE]
        got, ch = one([" ".join(BODY), " ".join(MORE[1:])], *rows, figures=fig)
        self.assertEqual((got, ch), ([" ".join(BODY), " ".join(MORE)], [("first line", MORE[0])]))

    def test_an_entry_in_the_reading_list_of_every_chapter(self):
        entry, rest = "Pearson, A. (2000). Lanterns: Their Makers and Keepers,", "second edition, Orchard Press."
        rows = {n: [*BODY, entry, rest] if n % 3 == 2 else MORE for n in range(1, 15)}  # five chapters
        paras = {n: [" ".join(BODY), f"{entry} {rest}"] if n % 3 == 2 else [" ".join(MORE)] for n in rows}
        got, ch = G.repair(paras | {8: [" ".join(BODY), rest]}, [page(*rows[n]) for n in rows])
        self.assertEqual((got, [(c.page, c.kind, c.text) for c in ch]), (paras, [(8, "first line", entry)]))

    def test_a_lost_line_whose_letters_are_inside_another_line(self):
        ask = "D: Did he answer?"  # "and did he answer" has the same letters in a row
        got, ch = one(
            [" ".join(BODY), "And did he answer? " + " ".join(MORE)],
            *BODY,
            ask,
            "And did he answer?",
            *MORE,
        )
        self.assertIn(ask, got)
        self.assertEqual([k for k, _ in ch], ["own line"])

    def test_a_lost_line_beside_a_misread_word(self):
        # "copy of" is on both lines, and the word after it is misread on the second
        lost, below = (
            "The keeper kept just one copy of the old letter and one",
            "copy of a map of the wall in every lantern room.",
        )
        got, _ = one([" ".join(MORE), below, " ".join(BODY)], *MORE, lost, below.replace("of a", "of o"), *BODY)
        self.assertEqual(got, [" ".join(MORE), f"{lost} {below}", " ".join(BODY)])

    def test_a_short_line_stays_a_paragraph_of_its_own(self):
        rows = [*BODY, None, line("for the river children", 4, x=140), None, *MORE]
        got, ch = one([" ".join(BODY), " ".join(MORE)], *rows)
        self.assertEqual(got, [" ".join(BODY), "for the river children", " ".join(MORE)])
        self.assertEqual(ch, [("own line", "for the river children")])

    def test_a_first_line_with_a_tall_drop_cap(self):
        tall = G.Line(LEFT, TOP, LEFT + LETTER * len(BODY[0]), TOP + 34, BODY[0])
        got, ch = one([" ".join(BODY[1:]), " ".join(MORE)], tall, *BODY[1:], *MORE)
        self.assertEqual((got[0], ch), (" ".join(BODY), [("first line", BODY[0])]))

    def test_straight_quotes_become_the_books_own(self):
        rows = ['"Don\'t count the lanterns," the keeper of the wall said,', *BODY[1:]]
        got, _ = one(
            [" ".join(BODY[1:]), "“It’s late,” she said. “We’re done.”"], *rows, "“It’s late,” she said. “We’re done.”"
        )
        self.assertTrue(got[0].startswith("“Don’t count the lanterns,” the keeper of the wall said, and"), got[0])

    def test_an_answer_printed_twice_is_there_twice(self):
        rows = ["Is the first lantern lit?", "It is not lit.", "Is the second lantern lit?", "It is not lit.", *MORE]
        got, ch = one([*rows[:3], " ".join(MORE)], *rows)
        self.assertEqual(got, [*rows[:4], " ".join(MORE)])
        self.assertEqual(ch, [("repeated line", "It is not lit.")])

    def test_a_lost_line_that_ends_as_the_one_before_it(self):
        rows = ["Every lamp in the long orchard is lit.", "The lower gate is lit.", *MORE]
        got, ch = one([rows[0], " ".join(MORE)], *rows)
        self.assertEqual((got, ch), ([*rows[:2], " ".join(MORE)], [("own line", rows[1])]))
        rows = ["The lower gate is lit.", "The lower wall has no lamp at all.", *MORE]
        got, ch = one([*rows[1:2], " ".join(MORE)], *rows)
        self.assertEqual((got, ch), ([*rows[:2], " ".join(MORE)], [("own line", rows[0])]))

    def test_a_line_that_is_only_a_link(self):
        rows = [*BODY, "www.example.org/lanterns", *MORE]
        got, ch = one([" ".join(BODY), " ".join(MORE)], *rows, links={1: ["www.example.org/lanterns"]})
        self.assertEqual(got, [" ".join(BODY), "www.example.org/lanterns", " ".join(MORE)])
        self.assertEqual(ch, [("link", "www.example.org/lanterns")])

    def test_a_link_on_two_lines_is_one_paragraph(self):
        title = "The Second Orchard: A Longer History of the Lantern Keepers and Their Wall"
        got, ch = one([" ".join(BODY), " ".join(MORE)], *BODY, title[:43], title[44:], *MORE, links={1: [title]})
        self.assertEqual(got[1], title)
        self.assertEqual(ch, [("link", title)])


class Overrun(unittest.TestCase):
    def test_words_of_the_next_page_are_cut(self):
        paras = {1: [" ".join(BODY) + " In spring the children painted"], 2: [" ".join(MORE)]}
        got, ch = G.repair(paras, [page(*BODY), page(*MORE)])
        self.assertEqual(got, {1: [" ".join(BODY)], 2: [" ".join(MORE)]})
        self.assertEqual([(c.page, c.kind, c.text) for c in ch], [(1, "overrun", "In spring the children painted")])

    def test_a_paragraph_given_whole_on_both_pages_is_cut_even_where_the_print_is_misread(self):
        rest = " ".join(MORE)
        paras = {1: [f"{' '.join(BODY)} {rest}"], 2: [rest, "Then the bell rang."]}
        layout = [
            page(*BODY[:2], "Nobody had to1d hirn that the river gate was 0pen."),
            page(*MORE, "Then the bell rang."),
        ]
        got, ch = G.repair(paras, layout)
        self.assertEqual(got, {1: [" ".join(BODY)], 2: paras[2]})
        self.assertEqual([(c.page, c.kind) for c in ch], [(1, "overrun")])

    def test_a_word_broken_across_the_pages_is_cut_where_the_page_breaks_it(self):
        rest = "terns were all blue again and the oldest of the children was the first to say that it was a pity"
        pages = {1: [f"{' '.join(BODY)} By morning the lan{rest}."], 2: [f"{rest}.", " ".join(MORE)]}
        layout = [page(*BODY, "By morning the lan-"), page(rest[:50], rest[51:] + ".", *MORE)]
        got, ch = G.repair(pages, layout)
        self.assertEqual(got, {1: [f"{' '.join(BODY)} By morning the lan"], 2: pages[2]})
        self.assertEqual([(c.page, c.kind, c.text) for c in ch], [(1, "overrun", f"{rest}.")])

    def test_a_passage_the_book_prints_on_both_pages_stays(self):
        rest = " ".join(MORE)
        paras = {1: [" ".join(BODY), rest], 2: [rest, "Then the bell rang."]}
        self.assertEqual(G.repair(paras, [page(*BODY, *MORE), page(*MORE, "Then the bell rang.")]), (paras, []))

    def test_nothing_is_cut_that_the_next_page_would_not_have(self):
        paras = {1: [" ".join(BODY) + " In spring the children painted"], 2: ["An altogether different page of text."]}
        got, ch = G.repair(paras, [page(*BODY), page(*MORE)])
        self.assertEqual(got[1], paras[1])
        self.assertIn((1, "unsure"), [(c.page, c.kind) for c in ch])


class LeaveAlone(unittest.TestCase):
    def same(self, paras, *rows, kinds=(), **kw):
        got, ch = one(paras, *rows, **kw)
        self.assertEqual(got, paras)
        self.assertEqual([k for k, _ in ch], list(kinds))

    def test_a_page_with_nothing_missing(self):
        self.same([" ".join(BODY), " ".join(MORE)], *BODY, *MORE)

    def test_a_line_the_reader_words_otherwise(self):
        misread = "Tne keeqer oi tne orcnard waiked aiong tne irozen waii"
        self.same([" ".join(BODY), " ".join(MORE)], misread, *BODY[1:], *MORE)

    def test_a_line_the_reader_has_on_the_page_beside(self):
        paras = {1: [" ".join(BODY)], 2: [MORE[0], " ".join(BODY[1:])]}
        got, ch = G.repair(paras, [page(*BODY, MORE[0]), page(*BODY[1:])])
        self.assertEqual((got, ch), (paras, []))

    def test_words_in_a_picture(self):
        fig = {1: [(LEFT - 5, TOP + 3 * STEP - 5, 380, 20)]}
        self.same([" ".join(BODY), " ".join(MORE)], *BODY, "lanterns lit in each winter", *MORE, figures=fig)

    def test_a_table_taken_for_a_picture_is_still_text(self):
        cells = ["Copper lanterns, thirty in all", "Glass lanterns, eleven in all", "Paper lanterns, a hundred"]
        box = {1: [(LEFT - 5, TOP + 3 * STEP - 5, 380, 4 * STEP)]}
        rows = [*BODY, *cells, "Lamps of every other sort"]
        self.same([" ".join(BODY), *cells], *rows, figures=box, kinds=["unsure"])  # reported, for a person to place

    def test_a_section_title_is_the_librarys_to_print(self):
        self.same([" ".join(MORE)], "The Winter of the Lanterns", *MORE, headings={1: ["The Winter of the Lanterns"]})
        rows = ["The Winter of the Lanterns", "and Other Orchard Stories", *MORE]
        self.same([" ".join(MORE)], *rows, headings={1: ["The Winter of the Lanterns and Other Orchard Stories"]})

    def test_running_heads_and_link_labels(self):
        layout = [page("Orchard Keepers of the North", *BODY) for _ in range(4)]
        paras = {n: [" ".join(BODY)] for n in range(1, 5)}
        self.assertEqual(G.repair(paras, layout), (paras, []))
        layout = [page(*BODY, "Return to the contents", *MORE) for _ in range(4)]
        paras = {n: [" ".join(BODY), " ".join(MORE)] for n in range(1, 5)}
        links = {n: ["Return to the contents"] for n in range(1, 5)}
        self.assertEqual(G.repair(paras, layout, links=links), (paras, []))

    def test_a_table_cell_is_reported_not_placed(self):
        cell = line("eleven lanterns in all", 3, x=220)
        rows = [*BODY, G.Line(LEFT, TOP + 3 * STEP, 180, TOP + 3 * STEP + 12, "Glass lanterns kept"), *MORE]
        got, ch = G.repair(
            {1: [" ".join(BODY), "Glass lanterns kept", " ".join(MORE)]}, [G.Page(400, 800, [*page(*rows).lines, cell])]
        )
        self.assertEqual(got[1], [" ".join(BODY), "Glass lanterns kept", " ".join(MORE)])
        self.assertEqual([c.kind for c in ch], ["unsure"])

    def test_a_few_words_the_page_has_elsewhere_are_not_added(self):
        rows = [*BODY[:2], "Nobody had told him to go by 5 mL.1", None, "5 mL.1", None, *MORE]
        self.same([" ".join(rows[:3]), " ".join(MORE)], *rows, kinds=["unsure"])

    def test_a_charts_title_beside_its_numbers_is_reported(self):
        rows = [*BODY, None, "Lanterns lit on an average day", "10", None, *MORE]
        self.same([" ".join(BODY), " ".join(MORE)], *rows, kinds=["unsure"])

    def test_two_lost_lines_together_are_reported(self):
        self.same([" ".join(BODY), MORE[2]], *BODY, *MORE, kinds=["unsure", "unsure"])

    def test_short_lines_are_reported_only_at_the_edge_or_as_an_address(self):
        both = [" ".join(BODY), " ".join(MORE)]
        self.same(both, *BODY, "lantern glass", *MORE)
        self.same(both, *BODY, "lanterns.org", *MORE, kinds=["unsure"])
        self.same(both, *BODY, *MORE, "lantern glass", kinds=["unsure"])

    def test_a_page_a_person_has_read_is_not_changed_or_reported(self):
        self.same([" ".join(BODY[1:]), " ".join(MORE)], *BODY, *MORE, "lantern glass", checked={1})
        paras = {1: [" ".join(BODY) + " In spring the children painted"], 2: [" ".join(MORE)]}
        self.assertEqual(G.repair(paras, [page(*BODY), page(*MORE)], checked={1}), (paras, []))


@unittest.skipUnless(shutil.which("pdftotext"), "needs poppler's pdftotext")
class InTheLibrary(unittest.TestCase):
    """The build puts a lost line in the book's file and says so; the coverage report names it."""

    setUp, tearDown, pdf_book, build = (
        lb.LibraryBuild.setUp,
        lb.LibraryBuild.tearDown,
        lb.LibraryBuild.pdf_book,
        lb.LibraryBuild.build,
    )

    def book(self, **page_1):
        from tests.test_ocr_pdf import make_text_pdf

        d = self.pdf_book()
        texts = [" ".join(BODY), " ".join(MORE), lb.sentence(3)]
        make_text_pdf(d / "output" / "The Glass Orchard by A. Author.pdf", texts, tmp=self.ws)
        first = G.read_layout(d / "output" / "The Glass Orchard by A. Author.pdf")[0].lines
        self.lost = first[0].text
        self.rest = " ".join(ln.text for ln in first[1:])
        pages = [{"index": 1, "page_text": [self.rest], "print_label": "1", **page_1}]
        pages += [{"index": i, "page_text": [texts[i - 1]], "print_label": str(i)} for i in (2, 3)]
        (d / "pages.json").write_text(json.dumps({"pages": pages}))
        return d

    def library_text(self):
        (f,) = self.text_dir.glob("*.md")
        return f.read_text()

    def test_a_lost_line_is_restored_and_named(self):
        self.book()
        err = self.build()
        self.assertIn(f"{self.lost} {self.rest}", self.library_text())
        self.assertIn(f"RESTORED glass-orchard PDF p. 1, first line: {self.lost}", err)
        sys.modules.pop("page_coverage", None)
        pc = importlib.import_module("page_coverage")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(pc.main([]), 0)
        self.assertIn(f"- PDF p. 1: restored line: first line, “{self.lost}”", out.getvalue())
        self.assertIn("| restored line | 1 |", out.getvalue())

    def test_last_marks_are_counted(self):
        d = self.book()
        index = json.loads((d / "pages.json").read_text())
        whole = f"{self.lost} {self.rest}"
        index["pages"][0]["page_text"] = [whole[:-1]]
        (d / "pages.json").write_text(json.dumps(index))
        err = self.build()
        self.assertIn(whole, self.library_text())
        self.assertIn("RESTORED glass-orchard: the last character of a page's first paragraph, pages: 1 ", err)
        self.assertNotIn("last mark", err)
        sys.modules.pop("page_coverage", None)
        pc = importlib.import_module("page_coverage")
        for argv, listed in (([], False), (["--all"], True)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(pc.main(argv), 0)
            self.assertIn("| last mark | 1 |", out.getvalue())
            self.assertEqual("- PDF p. 1: last mark: “" in out.getvalue(), listed)

    def test_text_given_twice_is_cut_and_named(self):
        d = self.book()
        index = json.loads((d / "pages.json").read_text())
        index["pages"][0]["page_text"] = [f"{self.lost}\n{self.rest}", self.rest]
        (d / "pages.json").write_text(json.dumps(index))
        err = self.build()
        self.assertEqual(self.library_text().count(self.rest), 1)
        self.assertIn(f"RESTORED glass-orchard PDF p. 1, given twice: {self.rest}", err)

    def test_a_checked_page_stays_as_it_is(self):
        self.book(page_text_checked=True)
        self.assertNotIn("RESTORED", self.build())
        self.assertNotIn(self.lost, self.library_text())

    def test_a_book_with_no_pdf_is_built_and_named(self):
        self.pdf_book()
        self.assertIn("IN DOUBT glass-orchard: not checked for lines the reader left out", self.build())

    def test_a_pdf_that_can_not_be_read_leaves_the_last_file(self):
        d = self.book()
        self.build()
        (d / "output" / "The Glass Orchard by A. Author.pdf").write_bytes(b"not a PDF")
        self.assertIn("its library file from the last build is kept unchanged", self.build())
        self.assertIn(self.lost, self.library_text())


if __name__ == "__main__":
    unittest.main()
