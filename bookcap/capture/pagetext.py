"""The visible page's text, from the pieces a reader's accessibility tree gives.

`ax-texts` lists the tree's text elements and `ax-links` its links, each with its box. Two things need care:

- One piece of text can be listed twice (an element and the one inside it), while a book can print the same words
  twice on a page (an answer in a dialogue, the scale under each question of a form). A piece is dropped only when it
  has the same words as one already taken and lies in the same place; the same words elsewhere on the page are kept.
- A line that is nothing but a link (a web address, a title in a list of books) is listed only as a link. It is put
  in at its place when no piece of text covers it.
"""

from __future__ import annotations

from collections.abc import Callable

SLACK = 2.0  # points two boxes of the same text can differ by


def _box(item: dict) -> tuple[float, float, float, float] | None:
    """(left, top, right, bottom) in points, or None when the reader gave no usable box."""
    pos, size = item.get("position") or [], item.get("size") or []
    if len(pos) != 2 or len(size) != 2 or size[0] <= 0 or size[1] <= 0:
        return None
    return pos[0], pos[1], pos[0] + size[0], pos[1] + size[1]


def _inside(a, b) -> bool:
    """Whether box `a` is box `b` or lies in it."""
    return a[0] >= b[0] - SLACK and a[1] >= b[1] - SLACK and a[2] <= b[2] + SLACK and a[3] <= b[3] + SLACK


def _over(a, b) -> bool:
    """Whether two boxes share a line: they meet from side to side, and over half the height of the lower one."""
    across = min(a[2], b[2]) - max(a[0], b[0])
    down = min(a[3], b[3]) - max(a[1], b[1])
    return across > 0 and down > 0.5 * min(a[3] - a[1], b[3] - b[1])


def visible_text(
    texts: list[dict], links: list[dict], origin: tuple[float, float], furniture: Callable[[str], bool]
) -> list[str]:
    """The page's paragraphs, in the reader's order. `texts`: the items of `ax-texts`, with boxes on the screen.
    `links`: the page's links as the driver gives them, with boxes (`rect_pt`) in the window, whose top left corner is
    at `origin`. `furniture`: whether a piece is the window's and not the page's (its title, the page number). A
    heading's own value is left out: it is the heading's level (1 to 6), and its words are listed under it."""
    taken: list[tuple[str, tuple | None]] = []
    for t in texts:
        v = (t.get("value") or "").strip()
        if not v or furniture(v):
            continue
        if t.get("role") == "AXHeading" and v in tuple("123456"):
            continue
        box = _box(t)
        if any(v == w and (box is None or b is None or _inside(box, b)) for w, b in taken):
            continue
        taken.append((v, box))
    if any(b is None for _, b in taken):
        return [v for v, _ in taken]  # no boxes to place a link by: it stays among the page's links
    for ln in links:
        x, y, w, h = ln["rect_pt"]
        box = (x + origin[0], y + origin[1], x + origin[0] + w, y + origin[1] + h)
        v = " ".join((ln.get("text") or "").split())
        if not v or furniture(v) or any(b and _over(box, b) for _, b in taken):
            continue
        column = [(i, b[1]) for i, (_, b) in enumerate(taken) if b and min(b[2], box[2]) > max(b[0], box[0])]
        at = next((i for i, top in column if top >= box[1]), column[-1][0] + 1 if column else len(taken))
        taken.insert(at, (v, box))
    return [v for v, _ in taken]
