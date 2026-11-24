"""The link audit flags links whose destination doesn't make sense, and passes ones that do."""

import unittest

from bookcap.linkaudit import audit


def page(*lines):
    return {"ocr": {"lines": [{"text": t} for t in lines]}}


class Audit(unittest.TestCase):
    def setUp(self):
        self.pages = [page("Book 08", "A. Author"),
                      page("Contents", "Prologue", "14 April 1905", "Interlude", "16 April 1905", "Epilogue"),
                      page("PROLOGUE", "In some distant arcade"), page("[book text removed]"),
                      page("INTERLUDE", "Book 08 and Smith"), page("[book text removed]"),
                      page("EPILOGUE", "The clock tower"), page("CHAPTER 5", "Love is patient")]

    def contents(self, **wrong):
        tg = {"Prologue": 3, "14 April 1905": 4, "Interlude": 5, "16 April 1905": 6, "Epilogue": 7, **wrong}
        return [{"page": 2, "text": t, "target": p} for t, p in tg.items()]

    def test_right_contents_pass(self):
        self.assertEqual(audit(self.contents(), self.pages)["problems"], [])

    def test_wrong_contents_entry_is_flagged(self):
        r = audit(self.contents(Interlude=6), self.pages)
        self.assertEqual(len(r["problems"]), 1)
        self.assertIn("'Interlude' opens p. 6", r["problems"][0])

    def test_back_links_and_chapters(self):
        placed = self.contents() + [{"page": 4, "text": "14 APRIL 1905", "target": 2},
                                    {"page": 3, "text": "5", "meaning": "chapter 5", "target": 8},
                                    {"page": 3, "text": "chapter eight", "target": 8}]
        probs = audit(placed, self.pages)["problems"]
        self.assertEqual(len(probs), 1)
        self.assertIn("doesn't start chapter 8", probs[0])

    def test_incomplete_address(self):
        r = audit([{"page": 1, "text": "www.10ofthose.-", "target": "http://www.10ofthose.-"}], self.pages)
        self.assertIn("incomplete address", r["problems"][0])

    def test_index_number_must_open_its_printed_page(self):
        idx = page(*[f"term{k}, {k + 10}" for k in range(7)])
        pages = [page("a"), page("b"), idx]
        placed = [{"page": 3, "text": "11", "target": 1}, {"page": 3, "text": "12", "target": 1}]
        probs = audit(placed, pages, ["10-11", "12-13", "x"])["problems"]
        self.assertEqual(len(probs), 1)
        self.assertIn("not printed page 12", probs[0])


if __name__ == "__main__":
    unittest.main()
