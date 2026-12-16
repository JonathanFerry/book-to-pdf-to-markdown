"""12-03: a "chapter two" link to a page that opens with the spelled number ("twO  Folding Charts", as OCR
reads it) passes the audit; a page that opens with another number still fails."""

import unittest

from bookcap import linkaudit
from tests.test_links_brackets_and_openers import page


class SpelledOpener(unittest.TestCase):
    def build(self, opener):
        pages = (
            [page("one", "Harbor and Then Where?", "text")]
            + [page("filler text", "more")] * 3
            + [page(opener, "Folding Charts", "text")]
            + [page("body", "as I noted in chapter two")]
        )
        placed = [{"page": len(pages), "text": "chapter two", "target": 5}]
        return linkaudit.audit(placed, pages)["problems"]

    def test_spelled_number_opener(self):
        self.assertEqual(self.build("twO"), [])

    def test_wrong_number_still_flagged(self):
        self.assertTrue(self.build("three"))


if __name__ == "__main__":
    unittest.main()
