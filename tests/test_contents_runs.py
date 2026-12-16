"""Contents pages and link targets: a separate menu further on (a P.S. section's own list) keeps its own
reading order, and a contents entry can open a page that is itself a list of links ("Also by ...")."""

import unittest

import pikepdf

from bookcap import pdfbuild


def page(*lines, links=()):
    o = {
        "width": 850,
        "height": 1100,
        "lines": [{"text": t, "box": [100, 100 + 40 * i, 300, 30]} for i, t in enumerate(lines)],
    }
    return {
        "image": "/nonexistent.png",
        "dpi": 100,
        "ocr": o,
        "links": [{"text": t, "url": "", "box": [100, 100 + 40 * lines.index(t), 300, 30]} for t in links],
    }


def placed(pages):
    pdf = pikepdf.new()
    for _ in pages:
        pdf.add_blank_page(page_size=(612, 792))
    rep = pdfbuild.add_links(pdf, pages)
    return {(e["page"], e["text"]): e["target"] for e in rep["placed"]}


class ContentsRuns(unittest.TestCase):
    def test_a_later_menu_has_its_own_order(self):
        main = ("Contents", "Beginnings", "Middles", "Endings", "Extras", "Note from the Author", "Publisher Info")
        menu = ("Extras", "Note from the Author", "An Interview", "Reading Guide", "Further Reading", "More Titles")
        pages = [
            page("Cover"),
            page(*main, links=main[1:]),
            page("Beginnings", "body"),
            page("Middles", "body"),
            page("Endings", "body"),
            page(*menu, links=menu[1:]),
            page("Note from the Author", "body"),
            page("An Interview", "body"),
            page("Reading Guide", "body"),
            page("Further Reading", "body"),
            page("More Titles", "body"),
            page("Publisher Info", "address"),
        ]
        got = placed(pages)
        self.assertEqual(got[(2, "Extras")], 6)
        self.assertEqual(got[(2, "Note from the Author")], 7)
        self.assertEqual(got[(2, "Publisher Info")], 12)
        # the menu's entries open their own pages, not pages after the main contents' last target
        self.assertEqual(got[(6, "Note from the Author")], 7)
        self.assertEqual(got[(6, "An Interview")], 8)
        self.assertEqual(got[(6, "Further Reading")], 10)

    def test_entry_opens_a_list_of_links(self):
        main = ("Contents", "Beginnings", "Middles", "Endings", "Praise", "Also by the Author")
        also = ("Also by the Author", "Beginnings", "Middles", "Book Alpha", "Book Beta", "Book Gamma")
        pages = [
            page("Cover"),
            page(*main, links=main[1:]),
            page("Beginnings", "body"),
            page("Middles", "body"),
            page("Endings", "body"),
            page("Praise for the book", "a quote"),
            page("more praise", "a quote"),
            page(*also, links=also[1:]),
        ]
        got = placed(pages)
        self.assertEqual(got[(2, "Also by the Author")], 8)

    def test_contents_spread_over_two_pages_is_one_order(self):
        a = ("Contents", "Morning", "Noon", "Evening", "Night", "Dawn")
        b = ("Spring", "Summer", "Autumn", "Winter", "Morning Again")
        pages = [page(*a, links=a[1:]), page(*b, links=b)] + [page(t, "body") for t in a[1:] + b]
        got = placed(pages)
        self.assertEqual(got[(1, "Dawn")], 7)
        self.assertEqual(got[(2, "Spring")], 8)
        self.assertEqual(got[(2, "Morning Again")], 12)

    def test_chapter_openers_with_number_and_title_on_separate_lines(self):
        # "Chapter 2: Delta Epsilon" on the contents, "CHAPTER 2" / "Delta Epsilon" on the opener: the page is
        # still a contents page, every entry opens its chapter, and "chapter one" in the text follows it
        titles = [
            "Alpha Beta Gamma",
            "Delta Epsilon",
            "Zeta Eta Theta",
            "Iota Kappa",
            "Lambda Mu Nu",
            "Xi Omicron Pi",
            "Rho Sigma Tau",
            "Upsilon Phi Chi",
        ]
        toc = ("Contents", "Foreword", *[f"Chapter {n}: {t}" for n, t in enumerate(titles, 1)], "Notes")
        openers = [page(f"CHAPTER {n}", t, "body") for n, t in enumerate(titles, 1)]
        openers[-1] = page("CHAPTER 8", titles[-1], "as we saw in", "chapter one,", links=("chapter one,",))
        pages = [
            page(*toc, links=toc[1:]),
            page("Foreword", "body"),
            *openers,
            page("Notes", "1. A source", "2. Another", "3. A third"),
            page("Chapter 1", "1. Ref one", "2. Ref two", "3. Ref three"),
        ]
        got = placed(pages)
        self.assertEqual(got[(1, "Chapter 1: Alpha Beta Gamma")], 3)
        self.assertEqual(got[(1, "Chapter 8: Upsilon Phi Chi")], 10)
        self.assertEqual(got[(1, "Notes")], 11)
        self.assertEqual(got[(10, "chapter one,")], 3)  # not the notes page headed "Chapter 1"

    def test_notes_headings_that_repeat_the_titles_dont_take_the_entries(self):
        # the notes repeat "Epigraph" and the chapter titles as headings; the openers print the label and the
        # title on separate lines: the entries open the openers, and the order isn't thrown past the notes
        toc = (
            "Contents",
            "Epigraph",
            "INTRODUCTION | The Search Begins",
            "CHAPTER 1 | Alpha Beta Gamma",
            "CHAPTER 2 | Delta Epsilon Zeta",
            "CHAPTER 3 | Eta Theta Iota",
            "Notes",
        )
        pages = [
            page(*toc, links=toc[1:]),
            page("To see is to know.", "an old proverb"),
            page("INTRODUCTION", "The Search Begins", "body"),
            page("CHAPTER 1", "Alpha Beta Gamma", "body"),
            page("CHAPTER 2", "Delta Epsilon Zeta", "body"),
            page("CHAPTER 3", "Eta Theta Iota", "body"),
            page("NOTES", "Epigraph", "1. In a proverb book", "2. Another source", "3. A third source"),
            page("Chapter 1: Alpha Beta Gamma", "1. Ref one", "2. Ref two", "3. Ref three"),
            page("Chapter 2: Delta Epsilon Zeta", "1. Ref one", "2. Ref two", "3. Ref three"),
        ]
        got = placed(pages)
        self.assertNotEqual(got.get((1, "Epigraph")), 7)
        self.assertEqual(got[(1, "INTRODUCTION | The Search Begins")], 3)
        self.assertEqual(got[(1, "CHAPTER 1 | Alpha Beta Gamma")], 4)
        self.assertEqual(got[(1, "CHAPTER 2 | Delta Epsilon Zeta")], 5)
        self.assertEqual(got[(1, "CHAPTER 3 | Eta Theta Iota")], 6)
        self.assertEqual(got[(1, "Notes")], 7)

    def test_a_wrapped_entry_is_one_link(self):
        # "2. THE MYTH OF ... a Hundred" / "Years Later": the second line opens the entry's chapter
        def toc_page():
            lines = [
                ("Contents", 100),
                ("1. Alpha Beta Gamma Delta", 100),
                ("2. Epsilon Zeta Eta Theta Iota Kappa Lambda Mu Nu Xi Omicron", 100),
                ("Years Later", 140),
                ("3. Rho Sigma Tau", 100),
                ("4. Upsilon Phi Chi", 100),
                ("5. Psi Omega", 100),
                ("Afterword", 100),
            ]
            o = {
                "width": 850,
                "height": 1100,
                "lines": [
                    {"text": t, "box": [x, 100 + 40 * i, 700 if len(t) > 40 else 300, 30]}
                    for i, (t, x) in enumerate(lines)
                ],
            }
            return {
                "image": "/nonexistent.png",
                "dpi": 100,
                "ocr": o,
                "links": [{"text": ln["text"], "url": "", "box": ln["box"]} for ln in o["lines"][1:]],
            }

        pages = [
            toc_page(),
            page("1", "Alpha Beta Gamma Delta", "body"),
            page("2", "Epsilon Zeta Eta Theta Iota Kappa Lambda Mu Nu Xi Omicron Years Later", "body"),
            page("ten years later we met", "body"),
            page("3", "Rho Sigma Tau", "body"),
            page("4", "Upsilon Phi Chi", "body"),
            page("5", "Psi Omega", "body"),
            page("Afterword", "body"),
        ]
        got = placed(pages)
        self.assertEqual(
            got[(1, "Years Later")], got[(1, "2. Epsilon Zeta Eta Theta Iota Kappa Lambda Mu Nu Xi Omicron")]
        )
        self.assertEqual(got[(1, "Afterword")], 8)


if __name__ == "__main__":
    unittest.main()
