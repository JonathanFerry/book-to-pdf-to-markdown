"""Follow-ups from the 12-02 rebuild: note links are audited as notes wherever they sit (a notes page full
of numbers is not an index or a contents page), a "[>]" back link keeps its own text, and a footnote
printed under its own reference gets no link."""

import unittest

from bookcap import linkaudit
from tests.test_links_brackets_and_openers import page, run


class NoteLinksAuditedAsNotes(unittest.TestCase):
    def test_note_kind_is_checked_as_a_note(self):
        pages = [page("body text here"), page("19.", "A note", "20.", "Another note")]
        placed = [{"page": 2, "text": "19.", "target": 1, "kind": "note"},
                  {"page": 2, "text": "20.", "target": 2, "kind": "note"}]
        problems = linkaudit.audit(placed, pages)["problems"]
        self.assertEqual(len(problems), 1)                  # only the one that opens its own page
        self.assertIn("own page", problems[0])


class BackLinkText(unittest.TestCase):
    def test_bracket_back_link_keeps_its_text(self):
        body = [page("thanks to a survey at the library the group learned")]
        notes = page("[>] Thanks to a survey: Paula Brennick et al., Field Notes 212 (1988).", x=138)
        notes["links"] = [{"text": "[>]", "url": "", "box": [138, 100, 30, 30]}]
        notes["ocr"]["lines"][0]["words"] = [{"text": "[>]", "box": [138, 100, 30, 30]},
                                            {"text": "Thanks", "box": [175, 100, 60, 30]}]
        rep = run(body + [notes])
        self.assertEqual(rep["phrase_notes"]["linked"], 1)
        self.assertEqual([e["text"] for e in rep["placed"] if e.get("kind") == "note"], ["[>]"])


class FootnoteOnItsOwnPage(unittest.TestCase):
    def test_no_link_when_the_note_is_under_its_reference(self):
        pages = [page("a sentence that ends here.1 and more", "1.", "The footnote, a citation.", words=True)]
        pages[0]["links"] = [{"text": "1.", "url": "", "box": [100, 140, 600, 30]}]
        rep = run(pages)
        self.assertFalse([e for e in rep["placed"] if e.get("kind") == "note"])


if __name__ == "__main__":
    unittest.main()
