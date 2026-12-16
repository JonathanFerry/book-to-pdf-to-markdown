"""12-03: blue addresses the reader drew but the PDF left unlinked: two addresses in one blue run,
"Bunkrooms.com (www.bunkrooms.com)", an address broken at a line end after an opening bracket
("(www.focusmeter.-" / "com)"), a bare name broken at its dot ("fairsouth.-" / "com)"); and an address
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
    return {
        "text": text,
        "box": r["box"],
        "words": [{"text": w, "box": b} for w, b in zip(r["words"], r["wboxes"], strict=False)],
    }


class AddressRuns(unittest.TestCase):
    def test_two_addresses_in_one_run_are_two_runs(self):
        runs = [run(["(www.bookdepotco.com,", "www.partsrelay.com)"], 100, 100)]
        pdfbuild._chain_addresses(runs, {"lines": [line("(www.bookdepotco.com, www.partsrelay.com)", 100, 100)]})
        texts = sorted(pdfbuild.bare_address(" ".join(r["words"])) for r in runs)
        self.assertEqual(texts, ["www.bookdepotco.com", "www.partsrelay.com"])

    def test_bracketed_address_broken_at_line_end(self):
        ocr = {"lines": [line("tracker (www.focusmeter.-", 100, 100), line("com) or similar", 100, 140)]}
        runs = [run(["(www.focusmeter.-"], 280, 100), run(["com)"], 100, 140)]
        pdfbuild._chain_addresses(runs, ocr)
        self.assertEqual({r.get("address") for r in runs}, {"www.focusmeter.com"})
        self.assertFalse(any(r.get("incomplete") for r in runs))

    def test_bare_name_broken_at_its_dot(self):
        ocr = {"lines": [line("(www.fairnorth.com, fairsouth.-", 100, 100), line("com) for", 100, 140)]}
        runs = [run(["(www.fairnorth.com,", "fairsouth.-"], 100, 100), run(["com)"], 100, 140)]
        pdfbuild._chain_addresses(runs, ocr)
        self.assertIn("fairsouth.com", {r.get("address") for r in runs})

    def test_trailing_bracket_and_punctuation(self):
        self.assertEqual(pdfbuild.bare_address("www.regionaltoolfair.com)"), "www.regionaltoolfair.com")
        self.assertEqual(pdfbuild.bare_address("(www.callbox.com.)"), "www.callbox.com")
        self.assertEqual(pdfbuild.bare_address("en.wikipedia.org/wiki/X_(film)"), "en.wikipedia.org/wiki/X_(film)")
        self.assertEqual(pdfbuild.bare_address("(www.focusmeter.-"), "www.focusmeter.-")


class RealAddressesOnly(unittest.TestCase):
    def test_half_addresses_are_not_linked(self):
        for t in ("www.the", "www.pond.", "https://www.campusledger.", "www.adtrade.The", "www.rankmeter.com—Toolbar"):
            self.assertIsNone(pdfbuild.link_target(t, "", 0, []), t)

    def test_real_addresses_are(self):
        for t, u in (
            ("www.ndn.co.uk/news", "http://www.ndn.co.uk/news"),
            ("qrkt.io/abc12.", "http://qrkt.io/abc12"),
            ("7GardenTools.com/Premium", "http://7GardenTools.com/Premium"),
        ):
            self.assertEqual(pdfbuild.link_target(t, "", 0, []), ("uri", u))


class ContentsTargets(unittest.TestCase):
    def test_title_before_the_colon(self):
        lines = [{"contents"}, {"part one"}, {"the shaping of a sailor", "rough start"}]
        self.assertEqual(pdfbuild.link_target("Part One: The Shaping of a Sailor", "", 0, lines), ("page", 1))

    def test_generic_or_numbered_prefix_is_not_used(self):
        lines = [{"contents"}, {"case study"}, {"habit 5"}]
        self.assertIsNone(pdfbuild.link_target("Case Study: The Clerk", "", 0, lines))
        self.assertIsNone(pdfbuild.link_target("Habit 5: Listen Before You Answer", "", 0, lines))


if __name__ == "__main__":
    unittest.main()
