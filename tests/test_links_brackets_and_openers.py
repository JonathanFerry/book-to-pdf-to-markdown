"""12-02 link fixes: addresses printed in brackets, footnote numbers with a full stop, chapter openers that
print their number over the title, and notes keyed by a phrase of the text ("GO TO NOTE REFERENCE IN TEXT",
"[>]") instead of a number."""

import unittest

import pikepdf

from bookcap import pdfbuild


def page(*lines, links=(), x=100, words=False):
    o = {
        "width": 850,
        "height": 1100,
        "lines": [{"text": t, "box": [x, 100 + 40 * i, 600, 30]} for i, t in enumerate(lines)],
    }
    if words:
        for ln in o["lines"]:
            ln["words"] = [
                {"text": w, "box": [ln["box"][0] + 60 * k, ln["box"][1], 50, 30]}
                for k, w in enumerate(ln["text"].split())
            ]
    return {
        "image": "/nonexistent.png",
        "dpi": 100,
        "ocr": o,
        "links": [{"text": t, "url": "", "box": [x, 100 + 40 * lines.index(t), 600, 30]} for t in links],
    }


def run(pages):
    pdf = pikepdf.new()
    for _ in pages:
        pdf.add_blank_page(page_size=(612, 792))
    return pdfbuild.add_links(pdf, pages)


class BracketedAddresses(unittest.TestCase):
    def test_bare_address(self):
        self.assertEqual(pdfbuild.bare_address("(www.planbox.com)"), "www.planbox.com")
        self.assertEqual(pdfbuild.bare_address("Classfunders.org."), "Classfunders.org")
        self.assertEqual(pdfbuild.bare_address("(www.callbox.com.)"), "www.callbox.com")
        self.assertEqual(pdfbuild.bare_address("(www.focusmeter.-"), "www.focusmeter.-")
        self.assertIsNone(pdfbuild.bare_address("(newsbin.com, morningpost.com"))
        self.assertIsNone(pdfbuild.bare_address("next chapter"))

    def test_bracketed_address_is_a_web_link_but_not_a_broken_tail(self):
        pages = [
            page(
                "use a scheduler (www.planbox.com) to set it up",
                "take the short quiz at 7garden-",
                "tools.com. And if you want more",
            )
        ]
        pages[0]["links"] = [
            {"text": "(www.planbox.com)", "url": "", "box": [100, 100, 600, 30]},
            {"text": "tools.com.", "url": "", "box": [100, 180, 600, 30]},
        ]
        for _k, ln in enumerate(pages[0]["ocr"]["lines"]):
            ln["words"] = [
                {"text": w, "box": [100 + 70 * j, ln["box"][1], 60, 30]} for j, w in enumerate(ln["text"].split())
            ]
        targets = [e["target"] for e in run(pages)["placed"]]
        self.assertIn("http://www.planbox.com", targets)
        self.assertNotIn("http://tools.com", targets)


class NumberedOpeners(unittest.TestCase):
    def test_entry_finds_an_opener_with_its_number_above(self):
        titles = [
            ("Notes and Numbers", "How to Plant a Garden"),
            ("Paths That Cross the Paths", "Nothing Is Fixed"),
            ("Folding Maps", "Rain and Shelter"),
            ("Window Seats", "Being Patient Today"),
            ("The Edge of Town", "Ladders and Lanterns"),
            ("The Slow Path", "Collecting Pebbles"),
        ]
        toc = ("Contents", *[f"{a}: {b}" for a, b in titles])
        pages = [page(*toc, links=toc[1:])] + [
            page(str(n + 1), a, b.upper(), "These neighbours have gardens") for n, (a, b) in enumerate(titles)
        ]
        got = {e["text"]: e["target"] for e in run(pages)["placed"] if e["page"] == 1}  # (pages count from 1)
        for n, (a, b) in enumerate(titles):
            self.assertEqual(got[f"{a}: {b}"], n + 2)


class FootnoteNumbersWithAFullStop(unittest.TestCase):
    def test_note_number_with_full_stop_is_a_note(self):
        pages = [
            page("a sentence that ends here.1 and more", words=True),
            page("1.", "The note itself, a citation.", links=("1.",)),
        ]
        rep = run(pages)
        self.assertEqual(rep["notes"]["found"], 1)


class PhraseKeyedNotes(unittest.TestCase):
    def test_note_key_after_back_link(self):
        lines = [
            {"text": "Prologue", "box": [400, 100, 120, 30]},
            {
                "text": 'The longer you wait: Ada Merrow, "Habitual Delay Patterns," Journal 86 (2004):',
                "box": [136, 140, 700, 30],
            },
            {"text": "162-73.", "box": [195, 180, 80, 30]},
            {"text": "GO TO NOTE REFERENCE IN TEXT", "box": [195, 220, 300, 30]},
        ]
        self.assertEqual(pdfbuild.note_key(lines, 3, [195, 220, 300, 30]), "the longer you wait")

    def test_note_key_skips_an_address_line(self):
        lines = [
            {"text": "GO TO NOTE REFERENCE IN TEXT", "box": [136, 60, 300, 30]},
            {
                "text": 'Bike rentals tend to rise: Tom Varley, "How to Plan Spring Weekends,"',
                "box": [136, 100, 700, 30],
            },
            {"text": "https://www.example.org/improve-your-club/", "box": [136, 140, 500, 30]},
            {"text": "GO TO NOTE REFERENCE IN TEXT", "box": [136, 180, 300, 30]},
        ]
        self.assertEqual(pdfbuild.note_key(lines, 3, [136, 180, 300, 30]), "bike rentals tend to rise")

    def test_note_key_when_the_back_link_opens_the_note(self):
        lines = [{"text": "[>] Lakeside College study: Nora Pell and Owen Gratz,", "box": [138, 100, 700, 30]}]
        self.assertEqual(pdfbuild.note_key(lines, 0, [138, 100, 30, 30]), "lakeside college study")

    def test_targets_keep_the_order_of_the_text(self):
        pages = [
            page("the longer you wait the harder", "nothing here"),
            page("ordinary text and a later idea", "the longer you wait says nothing"),
            page("people who sleep well at night rest"),
        ]
        keys = ["the longer you wait", "a later idea", "people who sleep well at night", "not in the book anywhere"]
        got = pdfbuild.phrase_note_targets(keys, pages, range(0, 3))
        self.assertEqual([g[0] if g else None for g in got], [0, 1, 2, None])

    def test_a_phrase_found_only_out_of_order_stays_unlinked(self):
        pages = [page("early words first"), page("middle words"), page("late words")]
        got = pdfbuild.phrase_note_targets(["late words", "middle words", "early words first"], pages, range(0, 3))
        self.assertEqual(sum(1 for g in got if g), 1)

    def test_phrase_broken_with_a_hyphen(self):
        pages = [page("the analysis of commu-", "ter patterns shows")]
        got = pdfbuild.phrase_note_targets(["analysis of commuter patterns"], pages, range(0, 1))
        self.assertEqual(got[0][0], 0)

    def test_back_links_are_linked_to_their_phrase(self):
        body = [
            page("Introduction", "the longer you wait the harder you start"),
            page("we are quiet savers most of the time"),
        ]
        notes = page(
            "NOTES",
            "Prologue",
            "The longer you wait: Ada Merrow, Journal 86 (2004).",
            "GO TO NOTE REFERENCE IN TEXT",
            "we're quiet savers: Lena Ostrow, Daily Budgets (Harbor, 2013).",
            "GO TO NOTE REFERENCE IN TEXT",
            x=136,
        )
        notes["ocr"]["lines"][1]["box"][0] = 400  # the section heading is centred
        for k in (3, 5):
            notes["ocr"]["lines"][k]["box"][0] = 195  # the back link is indented
        notes["links"] = [
            {"text": "GO TO NOTE REFERENCE IN TEXT", "url": "", "box": [195, 100 + 40 * k, 300, 30]} for k in (3, 5)
        ]
        rep = run(body + [notes])
        self.assertEqual(rep["phrase_notes"]["found"], 2)
        # "we're quiet savers" normalises to "we re quiet savers", not in the text: left unlinked
        self.assertEqual(rep["phrase_notes"]["linked"], 1)
        self.assertNotIn("GO TO NOTE REFERENCE IN TEXT", rep["unresolved"])


if __name__ == "__main__":
    unittest.main()
