"""12-03: blue addresses the reader drew but the PDF left unlinked (Book 05): two addresses in one blue run,
"Hostels.com (www.hostels.com)", an address broken at a line end after an opening bracket
("(www.rescuetime.-" / "com)"), a bare name broken at its dot ("expowest.-" / "com)"); and an address
never keeps the bracket or comma after it."""

import unittest

from bookcap import pdfbuild


def run(words, x, y, h=30):
    boxes, cx = [], x
    for w in words:
        boxes.append([cx, y, 12 * len(w), h])
        cx += 12 * len(w) + 10
    return {"words": list(words), "wboxes": boxes, "box": [x, y, cx - x - 10, h]}


def line(text, x, y, h=30):
    r = run(text.split(), x, y, h)
    return {"text": text, "box": r["box"], "words": [{"text": w, "box": b} for w, b in zip(r["words"], r["wboxes"])]}


class AddressRuns(unittest.TestCase):
    def test_two_addresses_in_one_run_are_two_runs(self):
        runs = [run(["([book text removed])"], 100, 100)]
        pdfbuild._chain_addresses(runs, {"lines": [line("([book text removed])", 100, 100)]})
        texts = sorted(pdfbuild.bare_address(" ".join(r["words"])) for r in runs)
        self.assertEqual(texts, ["[book text removed]"])

    def test_bracketed_address_broken_at_line_end(self):
        ocr = {"lines": [line("tracker (www.rescuetime.-", 100, 100), line("com) or similar", 100, 140)]}
        runs = [run(["(www.rescuetime.-"], 280, 100), run(["com)"], 100, 140)]
        pdfbuild._chain_addresses(runs, ocr)
        self.assertEqual({r.get("address") for r in runs}, {"www.rescuetime.com"})
        self.assertFalse(any(r.get("incomplete") for r in runs))

    def test_bare_name_broken_at_its_dot(self):
        ocr = {"lines": [line("(www.expoeast.com, expowest.-", 100, 100), line("com) for", 100, 140)]}
        runs = [run(["(www.expoeast.com,", "expowest.-"], 100, 100), run(["com)"], 100, 140)]
        pdfbuild._chain_addresses(runs, ocr)
        self.assertIn("expowest.com", {r.get("address") for r in runs})

    def test_trailing_bracket_and_punctuation(self):
        self.assertEqual(pdfbuild.bare_address("www.nationalhardwareshow.com)"), "www.nationalhardwareshow.com")
        self.assertEqual(pdfbuild.bare_address("(www.skype.com.)"), "www.skype.com")
        self.assertEqual(pdfbuild.bare_address("en.wikipedia.org/wiki/X_(film)"), "en.wikipedia.org/wiki/X_(film)")
        self.assertEqual(pdfbuild.bare_address("(www.rescuetime.-"), "www.rescuetime.-")



class RealAddressesOnly(unittest.TestCase):
    def test_half_addresses_are_not_linked(self):
        for t in ("www.the", "www.fool.", "https://www.insidehighered.", "www.adweek.The", "www.alexa.com—Toolbar"):
            self.assertIsNone(pdfbuild.link_target(t, "", 0, []), t)

    def test_real_addresses_are(self):
        for t, u in (("www.bbc.co.uk/news", "http://www.bbc.co.uk/news"), ("gapm.io/xbl17.", "http://gapm.io/xbl17"),
                     ("5LoveLanguages.com/Premium", "http://5LoveLanguages.com/Premium")):
            self.assertEqual(pdfbuild.link_target(t, "", 0, []), ("uri", u))



class ContentsTargets(unittest.TestCase):
    def test_title_before_the_colon(self):
        lines = [{"contents"}, {"[book text removed]", "rough start"}]
        self.assertEqual(pdfbuild.link_target("[book text removed]", "", 0, lines), ("page", 1))

    def test_generic_or_numbered_prefix_is_not_used(self):
        lines = [{"contents"}, {"case study"}, {"habit 5"}]
        self.assertIsNone(pdfbuild.link_target("Case Study: The Boy", "", 0, lines))
        self.assertIsNone(pdfbuild.link_target("[book text removed]", "", 0, lines))


if __name__ == "__main__":
    unittest.main()
