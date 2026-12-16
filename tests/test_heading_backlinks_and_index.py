"""12-02 evening, from the operator's review of two books: chapter headings set over
several lines link back to the contents, an index's A-Z bar links each letter to its section, an index's
short last page is still the index, and an index number opens the screen that shows the entry when the
printed page runs on past the screen it begins on."""

import unittest

from bookcap import pdfbuild
from tests.test_links_brackets_and_openers import page, run


def lined(*lines, x=136):
    p = page(*lines, x=x)
    for ln in p["ocr"]["lines"]:
        ln["box"][2] = 300  # short lines, as an index's are
    return p


class HeadingBackLinks(unittest.TestCase):
    def test_opener_with_number_and_split_title_links_back(self):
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
        back = [e for e in run(pages)["placed"] if e["target"] == 1 and e["page"] > 1]
        self.assertEqual(len(back), len(titles))
        self.assertEqual(back[1]["text"], "Paths That Cross the Paths")


class IndexLetters(unittest.TestCase):
    def test_letter_pages(self):
        pages = [
            lined(
                "INDEX",
                "absence, 13",
                "active learning, 186",
                "Almanac, 218",
                "Ansel, Marta, 33",
                "Aster, 23",
                "Arlow, 40",
            ),
            lined("B", "Bexley, Joan, 66", "bias, 24", "blind spots, 50", "Boston, 3", "brain, 9", "Brown, 12"),
            lined(
                "ivy, 23",
                "Jarvis's resistance to, 29",
                "IQ scores, 24",
                "Jules, 151",
                "jokes, 33",
                "judges, 70",
                "Jarrow, 12",
            ),
        ]
        pages[2]["ocr"]["lines"][1]["box"][0] = 203  # a sub-entry, indented
        got = pdfbuild.index_letter_pages(pages, {0, 1, 2})
        self.assertEqual(got["A"], 0)
        self.assertEqual(got["B"], 1)
        self.assertEqual(got["J"], 2)

    def test_short_last_page_is_still_the_index(self):
        full = lined(*[f"term number {k}, {k + 3}" for k in range(8)])
        tail = lined("Quiet Harbors (Lindell), 5", "Z", "Zellner, Ruth, 8")
        self.assertEqual(pdfbuild.index_pages([full, tail]), {0, 1})


class IndexRunOn(unittest.TestCase):
    def test_entry_on_the_screen_where_its_page_runs_on(self):
        index_page = lined("Hollis, Marena, 10")
        index_page["ocr"]["lines"][0]["words"] = [
            {"text": "Hollis,", "box": [136, 100, 80, 30]},
            {"text": "Marena,", "box": [220, 100, 90, 30]},
            {"text": "10", "box": [315, 100, 30, 30]},
        ]
        words = [{"page"}, {"the", "start", "of", "page", "ten"}, {"marena", "hollis", "was", "found"}]
        links = pdfbuild.index_links(index_page, {10: 1, 11: 2}, words)
        self.assertEqual(links[0]["target"], 2)
        # without the entry's words on the next screen: where the printed page begins
        self.assertEqual(pdfbuild.index_links(index_page, {10: 1, 11: 2}, [set(), set(), set()])[0]["target"], 1)


if __name__ == "__main__":
    unittest.main()


class IndexRunOnAudit(unittest.TestCase):
    """12-02 final build: four books stopped at the
    link audit, which wanted an index number to open the screen labelled with its printed page."""

    def test_index_link_to_the_screen_the_page_runs_on_to_passes(self):
        from bookcap import linkaudit

        pages = [lined("body text", "more body")] * 3 + [lined(*[f"term number {k}, 10" for k in range(8)])]
        labels = ["9", "10", "11", "idx"]
        ok = linkaudit.audit([{"page": 4, "text": "10", "target": 3}], pages, labels)["problems"]
        self.assertEqual(ok, [])  # page 10 begins on screen 2 and runs on to screen 3
        far = linkaudit.audit([{"page": 4, "text": "10", "target": 1}], pages, labels)["problems"]
        self.assertTrue(far)  # a screen before the page begins is still wrong

    def test_letter_whose_section_starts_on_the_bar_page_gets_no_link(self):
        bar = lined(
            "INDEX",
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
            "absence, 13",
            "active learning, 186",
            "Almanac, 218",
            "Ansel, 33",
            "Aster, 23",
            "Arlow, 40",
        )
        bar["ocr"]["lines"][1]["box"][2] = 600
        bar["links"] = [
            {"text": "A", "url": "", "box": [136, 140, 20, 30]},
            {"text": "B", "url": "", "box": [160, 140, 20, 30]},
        ]
        bsec = lined("B", "Bexley, 66", "bias, 24", "blind spots, 50", "Boston, 3", "brain, 9", "Brown, 12")
        rep = run([page("body"), bar, bsec])
        got = {e["text"]: e["target"] for e in rep["placed"] if e["page"] == 2 and len(e["text"]) == 1}
        self.assertNotIn("A", got)
        self.assertEqual(got.get("B"), 3)


class AlphabetBarTextLayer(unittest.TestCase):
    """12-02 final build: a book's A-Z bar links sat on the wrong letters ('F' on 'EG'): OCR had
    read the bar as two words with a letter doubled and one missing."""

    def test_bar_is_drawn_as_the_whole_alphabet(self):
        self.assertTrue(pdfbuild.alphabet_bar("ABCDEFGHIIKLMNOPQR STUVWXYZ"))
        self.assertFalse(pdfbuild.alphabet_bar("NATIONAL SECURITY AGENCY HQ"))
        ocr = {
            "width": 1000,
            "height": 400,
            "lines": [
                {
                    "text": "ABCDEFGHIIKLMNOPQR STUVWXYZ",
                    "box": [100, 100, 780, 30],
                    "words": [
                        {"text": "ABCDEFGHIIKLMNOPQR", "box": [100, 100, 540, 30]},
                        {"text": "STUVWXYZ", "box": [650, 100, 230, 30]},
                    ],
                }
            ],
        }
        ops, n = pdfbuild.text_layer_ops(ocr, 612, 245)
        self.assertIn(pdfbuild._hex(pdfbuild.ALPHABET), ops)


class HeadingBackToShorterEntry(unittest.TestCase):
    def test_heading_back_to_a_shorter_contents_entry_passes(self):
        from bookcap import linkaudit

        pages = [lined("Contents", "Introduction", "Thank You"), lined("THANK YOU FOR READING", "text")]
        probs = linkaudit.audit([{"page": 2, "text": "THANK YOU FOR READING", "target": 1}], pages)["problems"]
        self.assertEqual(probs, [])
