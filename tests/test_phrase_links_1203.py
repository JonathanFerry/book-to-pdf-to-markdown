"""12-03: notes that start with a blue phrase of the text they comment on (Book 07, Book 21, Book 03)
link back to where that phrase is printed; ~2,000 such links were dead. Placed in the text's order."""

import unittest

from tests.test_links_1202c import page, run


class PhraseBackLinks(unittest.TestCase):
    def test_note_phrases_link_back_to_their_text(self):
        body = [page("people who really have grit tend to stay", "long after others quit the course"),
                page("a short page of filler text here"),
                page("the lazy and the stupid were labels", "that coaches gave too freely"),
                page("in the end the habit of practice wins")]
        notes = page("really have grit: Interview with the author.", "lazy and the stupid: Survey data.",
                     "habit of practice: See chapter notes.",
                     links=["really have grit: Interview with the author.", "lazy and the stupid: Survey data.",
                            "habit of practice: See chapter notes."])
        for ln, t in zip(notes["links"], ("really have grit:", "lazy and the stupid:", "habit of practice:")):
            ln["text"] = t
        rep = run(body + [notes])
        back = {e["text"]: e["target"] for e in rep["placed"] if e.get("kind") == "note"}
        self.assertEqual(back, {"really have grit:": 1, "lazy and the stupid:": 3, "habit of practice:": 4})


if __name__ == "__main__":
    unittest.main()
