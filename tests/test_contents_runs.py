"""Contents pages and link targets: a separate menu further on (a P.S. section's own list) keeps its own
reading order, and a contents entry can open a page that is itself a list of links ("Also by ...")."""

import unittest

import pikepdf

from bookcap import pdfbuild


def page(*lines, links=()):
    o = {"width": 850, "height": 1100,
         "lines": [{"text": t, "box": [100, 100 + 40 * i, 300, 30]} for i, t in enumerate(lines)]}
    return {"image": "/nonexistent.png", "dpi": 100, "ocr": o,
            "links": [{"text": t, "url": "", "box": [100, 100 + 40 * lines.index(t), 300, 30]} for t in links]}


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
        pages = [page("Cover"), page(*main, links=main[1:]), page("Beginnings", "body"),
                 page("Middles", "body"), page("Endings", "body"), page(*menu, links=menu[1:]),
                 page("Note from the Author", "body"), page("An Interview", "body"), page("Reading Guide", "body"),
                 page("Further Reading", "body"), page("More Titles", "body"), page("Publisher Info", "address")]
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
        pages = [page("Cover"), page(*main, links=main[1:]), page("Beginnings", "body"),
                 page("Middles", "body"), page("Endings", "body"),
                 page("Praise for the book", "a quote"), page("more praise", "a quote"),
                 page(*also, links=also[1:])]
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

if __name__ == "__main__":
    unittest.main()
