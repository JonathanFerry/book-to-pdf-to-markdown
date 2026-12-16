"""12-03 fourth exhaustive pass on one book: word boxes a letter short or slid along the line
("human resources" boxed as "an resourc"), web addresses printed as plain text left unlinked, and a short
misread ("out ot it") on a page with no reader text."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pikepdf
from PIL import Image, ImageDraw

from bookcap.ocrfix import book_bigrams, correct_confusions, fit_word_boxes, wordlist
from bookcap.pdfbuild import _address_goes_on, _printed_url, link_printed_addresses


def L(t, y=0, h=30):
    return {"text": t, "box": [0, y, 800, h], "words": [{"text": w, "box": [0, y, 10, h]} for w in t.split()]}


class FitWordBoxes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.img = Path(self.tmp.name) / "p.png"
        im = Image.new("L", (600, 120), 255)
        d = ImageDraw.Draw(im)
        # three "words" of ink: 100-180, 200-330, 352-420 (spaces of 20 and 22 px), on a 40 px line
        for a, b in ((100, 180), (200, 330), (352, 420)):
            d.rectangle([a, 45, b, 70], fill=0)
        im.save(self.img)

    def tearDown(self):
        self.tmp.cleanup()

    def test_slid_boxes_snap_to_the_ink(self):
        o = {
            "width": 600,
            "height": 120,
            "lines": [
                {
                    "text": "one two three",
                    "box": [110, 40, 320, 40],
                    "words": [
                        {"text": "one", "box": [110, 40, 100, 40]},
                        {"text": "two", "box": [215, 40, 130, 40]},
                        {"text": "three", "box": [350, 40, 80, 40]},
                    ],
                }
            ],
        }
        self.assertEqual(fit_word_boxes(o, self.img), 1)
        spans = [(w["box"][0], w["box"][0] + w["box"][2]) for w in o["lines"][0]["words"]]
        for (a, b), (ia, ib) in zip(spans, ((100, 181), (200, 331), (352, 421)), strict=False):
            self.assertLessEqual(a, ia)
            self.assertGreaterEqual(b, ib)
            self.assertLess(ia - a, 3)
            self.assertLess(b - ib, 3)

    def test_unreadable_line_kept(self):
        o = {
            "width": 600,
            "height": 120,
            "lines": [
                {
                    "text": "a b c d e f",
                    "box": [100, 40, 320, 40],
                    "words": [{"text": c, "box": [100 + 50 * k, 40, 40, 40]} for k, c in enumerate("abcdef")],
                }
            ],
        }
        before = [w["box"][:] for w in o["lines"][0]["words"]]
        fit_word_boxes(o, self.img)
        self.assertEqual([w["box"] for w in o["lines"][0]["words"]], before)


class PrintedAddresses(unittest.TestCase):
    def test_breaks_without_hyphen(self):
        self.assertTrue(_address_goes_on("https://abc.", "org/2019/03/how-to-plan-a-garden-you-like."))
        self.assertTrue(_address_goes_on("www.example-news.com/id/40213377/site/", "dailypost/"))
        self.assertTrue(_address_goes_on("http://campusnews.abc.edu/archive/tidepools.", "htm."))
        self.assertFalse(_address_goes_on("http://wordlist.com/latin/318.htm", "71."))
        self.assertFalse(_address_goes_on("https://youtu.be/Xq7RtLmd2Pa?t=4m07s.", "t=4m07s."))
        self.assertFalse(_address_goes_on("www.qzplanner.com", "and"))

    def test_url(self):
        self.assertEqual(_printed_url("www.pondwalker.com)."), "http://www.pondwalker.com")
        self.assertIsNone(_printed_url("www.tidyhomeblog.comor"))
        self.assertIsNone(_printed_url("www.dailyharbor.com/us-news/town-meetings-amer-"))

    def test_linked_across_a_line_break(self):
        pdf = pikepdf.new()
        pdf.add_blank_page(page_size=(612, 792))
        o = {
            "width": 612,
            "height": 792,
            "lines": [
                L("see the site (www.tidyhome-", 100),
                L("blog.com/notes) for more", 140),
                L("Amazon.com sells it", 180),
            ],
        }
        for ln in o["lines"]:
            x = 50
            for w in ln["words"]:
                w["box"] = [x, ln["box"][1], 8 * len(w["text"]), 30]
                x += 8 * len(w["text"]) + 8
        n = link_printed_addresses(pdf, [{"ocr": o, "image": None}])
        self.assertEqual(n, 1)
        uris = {str(a.A.URI) for a in pdf.pages[0].obj.Annots}
        self.assertEqual(uris, {"http://www.tidyhomeblog.com/notes"})
        self.assertEqual(len(pdf.pages[0].obj.Annots), 2)


# A fixed word list, so the result does not depend on the system dictionary
# (Linux word lists include abbreviations such as "OT").
WORDS = {
    "please",
    "count",
    "me",
    "out",
    "of",
    "it",
    "at",
    "we",
    "went",
    "and",
    "again",
    "the",
    "room",
    "celebration",
    "does",
    "happen",
    "if",
}


@mock.patch.object(wordlist, "_DICT", WORDS)
class ShortMisread(unittest.TestCase):
    def test_out_ot_it(self):
        body = [L("we went out of it and out of it again and out of the room", 0) for _ in range(3)]
        vocab = {"of": 9, "at": 9, "it": 9, "out": 9}
        page = {"lines": [L("please count me out ot it", 0)]}
        made = correct_confusions(
            [page], vocab, lambda ws: {w for w in ws if w == "ot"}, book_bigrams([{"lines": body}])
        )
        self.assertEqual(page["lines"][0]["text"], "please count me out of it")
        self.assertEqual(made, [{"from": "ot", "to": "of"}])

    def test_capital_word_left(self):
        page = {"lines": [L("It celebration does happen", 0)]}
        correct_confusions([page], {"if": 9}, lambda ws: set(), book_bigrams([page]))
        self.assertEqual(page["lines"][0]["text"], "It celebration does happen")


if __name__ == "__main__":
    unittest.main()
