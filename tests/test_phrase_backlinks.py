"""12-03: notes that start with a blue phrase of the text they comment on
link back to where that phrase is printed; ~2,000 such links were dead. Placed in the text's order."""

import unittest

from tests.test_links_brackets_and_openers import page, run


class PhraseBackLinks(unittest.TestCase):
    def test_note_phrases_link_back_to_their_text(self):
        body = [
            page("people who really have patience tend to stay", "long after others quit the course"),
            page("a short page of filler text here"),
            page("the lazy and the stupid were labels", "that coaches gave too freely"),
            page("in the end the habit of practice wins"),
        ]
        notes = page(
            "really have patience: Interview with the author.",
            "lazy and the stupid: Survey data.",
            "habit of practice: See chapter notes.",
            links=[
                "really have patience: Interview with the author.",
                "lazy and the stupid: Survey data.",
                "habit of practice: See chapter notes.",
            ],
        )
        for ln, t in zip(
            notes["links"], ("really have patience:", "lazy and the stupid:", "habit of practice:"), strict=False
        ):
            ln["text"] = t
        rep = run(body + [notes])
        back = {e["text"]: e["target"] for e in rep["placed"] if e.get("kind") == "note"}
        self.assertEqual(back, {"really have patience:": 1, "lazy and the stupid:": 3, "habit of practice:": 4})


class NumberOnlyOpeners(unittest.TestCase):
    def test_chapter_entries_open_number_only_pages(self):
        pages = [
            page("Contents", "Chapter 1", "Chapter 2", "Chapter 3", links=["Chapter 1", "Chapter 2", "Chapter 3"]),
            page("1", "A low brick building of only twenty-two windows"),
            page("more of the first chapter goes here"),
            page("2", "Mrs. Hollis was left in the hall"),
            page("3", "Outside, by the fence, it was raining"),
        ]
        rep = run(pages)
        got = {e["text"]: e["target"] for e in rep["placed"] if e["page"] == 1}
        self.assertEqual(got, {"Chapter 1": 2, "Chapter 2": 4, "Chapter 3": 5})


if __name__ == "__main__":
    unittest.main()
