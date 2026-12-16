"""12-03 second exhaustive pass on one book: reconcile_lines still gave a compound broken at its own
hyphen a second one ("long-term-" / "-minded", 2,747 lines library-wide); a web address broken after a
slash was set whole on its first line and the next line repeated its end ("…/site/dailypost/" /
"dailypost/"), which also left "inactivel," beside it; and words on pages with no reader text kept OCR's
misread letters ("taced", "celebrotion")."""

import unittest

from bookcap.ocrfix import correct_confusions, reconcile_lines


def L(t):
    return {"text": t, "box": [0, 0, 800, 30], "words": [{"text": w, "box": [0, 0, 10, 30]} for w in t.split()]}


class CompoundAtBreakReconcile(unittest.TestCase):
    def test_no_second_hyphen(self):
        o = {"lines": [L("By March she was the most long-"), L("minded planner on the board apart from the treasurer")]}
        reconcile_lines(o, ["By March she was the most long-minded planner on the board apart from the treasurer"])
        self.assertEqual(o["lines"][1]["text"].split()[0], "minded")
        self.assertEqual(o["lines"][1]["words"][0]["text"], "minded")

    def test_plain_break_still_fixed(self):
        o = {"lines": [L("and it happened very fre-"), L("qnently in those years at the firm")]}
        reconcile_lines(o, ["and it happened very frequently in those years at the firm"])
        self.assertEqual(o["lines"][1]["words"][0]["text"], "quently")


class AddressAfterSlash(unittest.TestCase):
    TEXT = [
        "1. Read this notice www.example-news.com/id/40213377/site/dailypost/ [inactive], find the "
        "phone/e-mail/web details for Dana Whitlow and Ross"
    ]

    def test_address_split_as_printed(self):
        o = {
            "lines": [
                L("1. Read this notice www.example-news.com/id/40213377/site/"),
                L("dailypost/ inactivel, find the phone/e-mail/web details for Dana"),
                L("Whitlow and Ross"),
            ]
        }
        reconcile_lines(o, self.TEXT)
        self.assertEqual(o["lines"][0]["words"][-1]["text"], "www.example-news.com/id/40213377/site/")
        self.assertEqual([w["text"] for w in o["lines"][1]["words"][:2]], ["dailypost/", "[inactive],"])


class Confusions(unittest.TestCase):
    known = {"faced", "celebration", "lumber", "stacked", "shed", "does", "happen", "please", "count"}

    def unknown(self, words):
        return {w for w in words if w.lower() not in self.known}

    def test_rounded_type_misreads(self):
        o = {
            "lines": [
                L("taced lumber we stacked up by the old shed"),
                L("If celebrotion does happen, please count me in"),
            ]
        }
        made = correct_confusions([o], {"faced": 3}, self.unknown)
        self.assertEqual(o["lines"][0]["words"][0]["text"], "faced")
        self.assertEqual(o["lines"][1]["text"].split()[1], "celebration")
        self.assertEqual(len(made), 2)

    def test_two_fits_left(self):
        o = {"lines": [L("all my loue and more")]}
        correct_confusions([o], {"love": 5, "lone": 3}, lambda ws: {w for w in ws if w == "loue"})
        self.assertEqual(o["lines"][0]["text"], "all my loue and more")

    def test_fragment_after_break_left(self):
        o = {"lines": [L("he was demon-"), L("strating the move")]}
        correct_confusions([o], {}, lambda ws: {w for w in ws if w == "strating"})
        self.assertEqual(o["lines"][1]["text"], "strating the move")

    def test_word_the_checker_knows_left(self):
        o = {"lines": [L("more Info here")]}
        correct_confusions([o], {"into": 9}, lambda ws: set())
        self.assertEqual(o["lines"][0]["text"], "more Info here")


if __name__ == "__main__":
    unittest.main()
