"""12-03: a contents-page link to a long name the target page prints mid-text without its article passes
the audit ("The Northern Society of Garden Studies")."""

import unittest

from bookcap import linkaudit
from tests.test_links_brackets_and_openers import page


class ArticleDropped(unittest.TestCase):
    def test_long_name_without_its_article(self):
        titles = ["Introduction", "Rising Early", "Working Late", "Resting Well", "Ending Strong"]
        pages = (
            [page("Contents", *titles)]
            + [page(t, "the text of " + t.lower()) for t in titles]
            + [page("a study from", "Northern Society of Garden Studies, which found")]
        )
        placed = [{"page": 1, "text": t, "target": k + 2} for k, t in enumerate(titles)] + [
            {"page": 1, "text": "The Northern Society of Garden Studies", "target": len(pages)}
        ]
        problems = linkaudit.audit(placed, pages)["problems"]
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
