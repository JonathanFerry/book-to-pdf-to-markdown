"""Where a highlight from an older copy of a book belongs, by the book's own text.

Apple's positions can't be compared between two copies of a book, so extract_books.py first puts an older copy's
highlight after the nearest shared one in its chapter. Two highlights close together can then stand in the wrong
order. Where the book has been captured, its page text says which comes first.
"""

import json
import pathlib

from bookcap.util import words


def squash(text):
    """The letters and digits only: copies differ in punctuation and spacing."""
    return "".join(words(text or ""))


def spot(text, book):
    """Where `text` (a highlight) starts in `book` (squashed), or None unless it is there exactly once."""
    s = squash(text)
    at = book.find(s) if len(s) >= 12 else -1
    return at if at >= 0 and book.find(s, at + 1) < 0 else None


def book_text(highlights, books):
    """The squashed text of the captured book these highlights are from: the record in the folder `books` that
    holds the most of them. "" when no record holds at least half, so a different book is never used."""
    wanted = [s for s in map(squash, highlights) if len(s) >= 30]
    best, found = "", 0
    for f in sorted(pathlib.Path(books).glob("*/pages.json")):
        text = ""
        for page in json.loads(f.read_text(encoding="utf-8")).get("pages", []):
            given = page.get("page_text") or ""
            text += squash(given if isinstance(given, str) else " ".join(x for x in given if x))
        hits = sum(s in text for s in wanted)
        if hits > found:
            best, found = text, hits
    return best if found and 2 * found >= len(wanted) else ""


def reorder(rows, added, book, text=lambda h: h["sel"], chapter=lambda h: h["ch"]):
    """`rows` (a book's highlights) with each of `added` moved to its place in `book`, inside its own chapter.
    The other rows keep their order. One that `book` doesn't hold exactly once stays where it is.
    Returns (rows, how many moved)."""
    before = [id(h) for h in rows]
    spots = {id(h): spot(text(h), book) for h in rows}
    placed = [h for h in rows if not any(h is a for a in added) or spots[id(h)] is None]
    for h in sorted((a for a in added if spots[id(a)] is not None), key=lambda a: spots[id(a)]):
        near = [
            (i, spots[id(o)]) for i, o in enumerate(placed) if chapter(o) == chapter(h) and spots[id(o)] is not None
        ]
        earlier = [i for i, at in near if at <= spots[id(h)]]
        if earlier:
            placed.insert(earlier[-1] + 1, h)
        elif near:
            placed.insert(near[0][0], h)
        else:  # nothing in its chapter to compare it with: leave the whole list as it was
            return rows, 0
    return placed, sum(a != id(b) for a, b in zip(before, placed, strict=True))
