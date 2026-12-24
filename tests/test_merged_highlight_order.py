"""Highlights from an older copy of a book stand in the order of the book's text (contrib/highlights/book_order.py)."""

import json
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1] / "contrib" / "highlights"
sys.path.insert(0, str(HERE))
import book_order  # noqa: E402

FIRST = "The harbour was quiet before the boats came in."
SECOND = "Every rope had its own hook along the wall."
THIRD = "Nobody spoke until the last crate was counted."
FOURTH = "In winter the same wall was bare and white."
BOOK = book_order.squash(" ".join([FIRST, SECOND, THIRD, FOURTH]))


def row(text, ch="One"):
    return {"sel": text, "ch": ch}


class Reorder(unittest.TestCase):
    def order(self, rows, added, book=BOOK):
        out, moved = book_order.reorder(rows, added, book)
        return [h["sel"] for h in out], moved

    def test_an_added_highlight_moves_behind_the_one_printed_before_it(self):
        a, b, c = row(FIRST), row(SECOND), row(THIRD)
        self.assertEqual(self.order([a, c, b], [c]), ([FIRST, SECOND, THIRD], 2))

    def test_right_order_is_left_alone(self):
        a, b, c = row(FIRST), row(SECOND), row(THIRD)
        self.assertEqual(self.order([a, b, c], [b]), ([FIRST, SECOND, THIRD], 0))

    def test_added_before_everything_in_its_chapter(self):
        a, b = row(FIRST), row(SECOND)
        self.assertEqual(self.order([b, a], [a])[0], [FIRST, SECOND])

    def test_the_newer_copys_own_order_never_changes(self):
        a, b, d = row(FIRST), row(SECOND), row(FOURTH)
        self.assertEqual(self.order([b, a, d], [d]), ([SECOND, FIRST, FOURTH], 0))

    def test_words_the_book_lacks_or_prints_twice_stay_put(self):
        a, b = row(FIRST), row(SECOND)
        lost = row("These words are only in the older edition.")
        self.assertEqual(self.order([a, lost, b], [lost]), ([FIRST, lost["sel"], SECOND], 0))
        self.assertEqual(self.order([b, a], [a], BOOK + book_order.squash(FIRST)), ([SECOND, FIRST], 0))

    def test_it_stays_in_its_chapter(self):
        a, b, c = row(FIRST), row(THIRD, "Two"), row(SECOND, "Two")
        self.assertEqual(self.order([a, b, c], [b])[0], [FIRST, SECOND, THIRD])
        alone = row(FIRST, "Three")
        self.assertEqual(self.order([c, b, alone], [alone]), ([SECOND, THIRD, FIRST], 0))


class BookText(unittest.TestCase):
    def write(self, folder, name, pages):
        (folder / name).mkdir()
        (folder / name / "pages.json").write_text(json.dumps({"pages": [{"page_text": p} for p in pages]}))

    def test_the_record_with_the_highlights_is_used(self):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            self.write(d, "other", ["Something else entirely.", None])
            self.write(d, "this", [[FIRST, SECOND], THIRD + " " + FOURTH])
            self.assertEqual(book_order.book_text([FIRST, FOURTH], d), BOOK)

    def test_no_record_holds_half_of_them(self):
        with tempfile.TemporaryDirectory() as d:
            self.write(pathlib.Path(d), "other", [FIRST])
            self.assertEqual(book_order.book_text([FIRST, SECOND, THIRD, FOURTH], d), "")
            self.assertEqual(book_order.book_text([], d), "")


if __name__ == "__main__":
    unittest.main()
