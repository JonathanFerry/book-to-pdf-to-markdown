"""Pages set in two dense columns with a narrow gutter (19th-century part works, periodicals).

Vision reads some rows of such a page as one line right across the gutter. With enough of them the page looks like
a single column and is read straight across. The other rows show where the gutter is: their left halves end, and
their right halves start, at the same place down the page. If every row is joined, the page image shows it: a strip
that the rows leave blank. The joined rows are cut there, between two words, and the place is kept on the page
(`ocr["gutter"]`) for the reading order (`analysis.reading_order`).

Only scans and photographs come here. A reader app's own columns have their own rules.
"""

from __future__ import annotations

import copy
import statistics
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image

from .insets import Box, Inset, _box, find_insets

Section = tuple[list[int], list[int], list[int]]  # lines left, right, and across both columns before them


class Gutter(NamedTuple):
    """Where the left column's lines end and the right column's start, at the top of the page, and how far both move
    per unit down it."""

    end: float
    start: float
    tilt: float

    def at(self, y: float) -> tuple[float, float]:
        return self.end + self.tilt * y, self.start + self.tilt * y


def _tilt(edges: list[list[tuple[float, float]]], lh: float) -> float:
    """How far the page leans, as x per y, from where its columns' lines start and end: a scan a degree or two off
    moves each edge steadily down the page."""
    slopes = [
        (x - u) / (y - v) for at in edges for k, (x, y) in enumerate(at) for u, v in at[:k] if abs(y - v) > 5 * lh
    ]
    return max(-0.035, min(0.035, statistics.median(slopes))) if slopes else 0.0


def _spread(at: list[tuple[float, float]], tilt: float) -> float:
    """The narrowest band that holds three in five of an edge's points (the others: a paragraph's short last line,
    an indented quotation)."""
    s = sorted(x - tilt * y for x, y in at)
    n = -(-3 * len(s) // 5)
    return min(s[k + n - 1] - s[k] for k in range(len(s) - n + 1))


def _full_lines(at: list[tuple[float, float]], tilt: float, lh: float) -> list[int]:
    """The edge points `at` (x, y; x growing towards the gutter) of the lines that fill their column: the innermost ones
    that stand together, five or more. A picture that reaches in from the other column makes the lines beside it
    shorter, and there can be more of those."""
    v = [x - tilt * y for x, y in at]
    for x in sorted(v, reverse=True):
        near = [k for k, u in enumerate(v) if x - 0.8 * lh <= u <= x]
        if len(near) >= 5:
            return near
    return []


def _small_start(text: str) -> bool:
    letter = next((c for c in text if c.isalpha()), "")
    return letter.islower()


def _is_table(live: list[dict], lh: float) -> bool:
    """Cells of text side by side: every few rows, a blank band runs across the whole page."""
    rows: list[float] = []
    for y in sorted(_box(ln)[1] for ln in live):
        if not rows or y - rows[-1] > 0.5 * lh:
            rows.append(y)
    steps = [b - a for a, b in zip(rows, rows[1:], strict=False)]
    groups = [1]
    for d in steps:
        if d > 1.4 * statistics.median(steps):
            groups.append(1)
        else:
            groups[-1] += 1
    return len(groups) >= 4 and max(groups) <= 5


def find_gutter(ocr: dict) -> float | None:
    """The x of the gutter of a page set in two columns of running text, else None."""
    g = _find_gutter(ocr)
    return None if g is None else _middle(g, ocr)


def _middle(g: Gutter, ocr: dict) -> float:
    ys = [_box(ln)[1] for ln in ocr["lines"] if (ln.get("text") or "").strip() and ln.get("box")]
    return sum(g.at(statistics.median(ys))) / 2


def _find_gutter(ocr: dict) -> Gutter | None:
    """The gutter of a page set in two columns of running text, else None. Asks for at least five full lines
    in each column, ending and starting at the same place (so ragged lists, verse, tables and a contents page's
    numbers are not columns), three or more of them side by side, and running text in both."""
    live = [ln for ln in ocr.get("lines", []) if (ln.get("text") or "").strip() and ln.get("box")]
    if len(live) < 10:
        return None
    lh = statistics.median(_box(ln)[3] for ln in live)
    if lh <= 0:
        return None
    wide = [ln for ln in live if _box(ln)[2] > 8 * lh]
    if len(wide) < 10:
        return None
    starts = sorted(_box(ln)[0] for ln in wide)
    ends = sorted(_box(ln)[0] + _box(ln)[2] for ln in wide)
    x0, x1 = starts[len(starts) // 10], ends[(9 * len(ends)) // 10]
    width = x1 - x0
    half = [ln for ln in wide if 0.36 * width <= _box(ln)[2] <= 0.56 * width]
    left = [ln for ln in half if _box(ln)[0] < x0 + 0.1 * width]
    right = [ln for ln in half if _box(ln)[0] + _box(ln)[2] > x1 - 0.1 * width]
    if len(left) < 5 or len(right) < 5:
        return None
    le = [(_box(ln)[0] + _box(ln)[2], _box(ln)[1]) for ln in left]
    rs = [(_box(ln)[0], _box(ln)[1]) for ln in right]
    e, s = statistics.median(x for x, _ in le), statistics.median(x for x, _ in rs)
    tilt = _tilt([le, rs], lh)

    def edges_meet() -> bool:
        return -0.6 * lh <= s - e <= 4 * lh and max(_spread(le, tilt), _spread(rs, tilt)) <= 0.8 * lh

    if not edges_meet():
        # lines made shorter by a picture that reaches in from the other column say nothing about the gutter, nor about
        # the page's lean: the columns' outer edges do
        outer_ends = [(sum(_box(ln)[::2]), _box(ln)[1]) for ln in right]
        tilt = _tilt([[(_box(ln)[0], _box(ln)[1]) for ln in left], outer_ends], lh)
        left = [left[k] for k in _full_lines(le, tilt, lh)]
        right = [right[k] for k in _full_lines([(-x, -y) for x, y in rs], tilt, lh)]
        if not left or not right:
            return None
        le = [(_box(ln)[0] + _box(ln)[2], _box(ln)[1]) for ln in left]
        rs = [(_box(ln)[0], _box(ln)[1]) for ln in right]
        e, s = statistics.median(x for x, _ in le), statistics.median(x for x, _ in rs)
        tilt = _tilt([le, rs], lh)
        if not edges_meet():
            return None

    def beside(a, b):
        return sum(
            any(min(_box(p)[1] + _box(p)[3], _box(q)[1] + _box(q)[3]) > max(_box(p)[1], _box(q)[1]) for q in b)
            for p in a
        )

    if _is_table(live, lh):
        return None
    # a picture can fill either column for most of the page, so a few are enough
    if beside(left, right) < 3 or beside(right, left) < 3:
        return None
    if any(sum(_small_start(ln["text"]) for ln in side) < 0.3 * len(side) for side in (left, right)):
        return None
    # more columns than two (step captions side by side): most other lines then start somewhere else. Lines beside a box
    # set into both columns do too, and the box's own
    insets = find_insets(live, list(range(len(live))), (e + s) / 2, lh)
    boxed = {i for q in insets for i in q.lines}
    lone = [
        ln
        for i, ln in enumerate(live)
        if i not in boxed and _box(ln)[2] > 2 * lh and not (_box(ln)[0] < e - lh and sum(_box(ln)[::2]) > s + lh)
    ]
    edges = [statistics.median(_box(ln)[0] for ln in left), s]
    outer = statistics.median(_box(ln)[0] + _box(ln)[2] for ln in right)

    def at_edge(b: Box) -> bool:
        if b[0] > s - lh and abs(b[0] + b[2] - outer) < 1.5 * lh:  # beside a picture that reaches into this column
            return True
        beside_box = [q.right.edge for q in insets if q.right.beside(b[1] + b[3] / 2, 1.5 * lh)]
        return min(abs(b[0] - at) for at in edges + beside_box) < 3 * lh

    if sum(at_edge(_box(ln)) for ln in lone) < 0.6 * len(lone):
        return None
    end, start = (statistics.median(x - tilt * y for x, y in at) for at in (le, rs))
    return Gutter(end, start, tilt)


def _centred(line: dict, others: list[Box], lh: float, x0: float, x1: float) -> bool:
    """Whether a line across the gutter is set in the middle of the page, like a running head or a caption: it reaches
    neither column's outer edge, and none of `others` carries on its row. (OCR can break a column's line at a wide
    space and join only the rest of it to the other column. A running head's page number stands well apart.)"""
    x, y, w, h = _box(line)
    if x <= x0 + 4 * lh or x + w >= x1 - 4 * lh:
        return False
    row = [b for b in others if abs(b[1] + b[3] / 2 - y - h / 2) < 0.5 * lh]
    return not any(-0.5 * lh < gap < 2 * lh for b in row for gap in (x - b[0] - b[2], b[0] - x - w))


def _cut(
    line: dict, g: Gutter, lh: float, is_open: bool | None = None, slack: float = 0.8
) -> tuple[list[dict], list[dict]] | None:
    """The words of a line on each side of the gutter, when it can be two columns' lines joined: the left part ends
    and the right part starts where the columns do. `is_open` says whether the page is blank there (`_open_rows`).
    Without it, the space between the parts must be wider than the line's own. The caller sees to centred lines."""
    end, start = g.at(line["box"][1])
    mid = (end + start) / 2
    ws = [w for w in line.get("words") or [] if w.get("box")]
    a = [w for w in ws if w["box"][0] + w["box"][2] / 2 < mid]
    b = [w for w in ws if w["box"][0] + w["box"][2] / 2 >= mid]

    def is_rule(w: dict) -> bool:
        """The printed rule between the columns, read as a character: it stands between them, not in one's text."""
        x, _, wide, _ = w["box"]
        if w.get("text") in ("|", "\u00a6"):
            return x > end - lh and x + wide < start + lh
        return (
            w.get("text") in ("I", "l", "i", "j", "!", "/")
            and wide < 0.6 * lh
            and x > end + 0.1 * lh
            and x + wide < start
        )

    while a and is_rule(a[-1]):
        a.pop()
    while b and is_rule(b[0]):
        b.pop(0)
    if not a or not b or is_open is False:
        return None
    ends, starts = a[-1]["box"][0] + a[-1]["box"][2], b[0]["box"][0]
    if ends > end + slack * lh or starts < start - slack * lh:
        return None
    own = [q["box"][0] - p["box"][0] - p["box"][2] for side in (a, b) for p, q in zip(side, side[1:], strict=False)]
    if not is_open and starts - ends < max(0.6 * (start - end), 1.25 * statistics.median(own) if own else 0.0):
        return None  # a line set across both columns
    if starts > mid + 4 * lh and ends < mid - 4 * lh:
        return None  # a title set wide
    return a, b


def _ink(ocr: dict, image: Path) -> tuple[np.ndarray, float, float]:
    """Where the page image is dark, and its pixels per unit of the OCR's boxes."""
    with Image.open(image) as im:
        px = np.asarray(im.convert("L"), dtype=np.int16)
    kx = px.shape[1] / float(ocr.get("width") or px.shape[1])
    ky = px.shape[0] / float(ocr.get("height") or px.shape[0])
    return px < float(np.percentile(px, 95)) - 60, kx, ky


def _open_rows(ocr: dict, rows: list[int], g: Gutter, lh: float, image: Path) -> dict[int, bool]:
    """For each of the lines `rows`, whether the gutter is blank beside it, but for the printed rule: one thin stroke, often broken.
    Text set across both columns has a letter there. Empty when the gutter is too narrow to tell."""
    if g.start - g.end < 0.35 * lh:
        return {}
    dark, kx, ky = _ink(ocr, image)
    out = {}
    for i in rows:
        _, y, _, h = _box(ocr["lines"][i])
        end, start = g.at(y)
        y0, y1 = int((y + 0.15 * h) * ky), int((y + 0.85 * h) * ky)
        strip = dark[y0:y1, int((end + 0.1 * lh) * kx) : int((start - 0.1 * lh) * kx)]
        if not strip.size:
            continue
        inked = np.flatnonzero(strip.mean(axis=0) > 0.12)  # fainter than this is dirt on the scan
        out[i] = not len(inked) or bool(inked[-1] - inked[0] + 1 <= 0.25 * lh * kx)
    return out


def _part(line: dict, ws: list[dict]) -> dict:
    """One column's part of a joined line, with the height of its own words: on a tilted page the whole line's box is
    much taller."""
    x, y = min(w["box"][0] for w in ws), min(w["box"][1] for w in ws)
    r, low = max(w["box"][0] + w["box"][2] for w in ws), max(w["box"][1] + w["box"][3] for w in ws)
    new = {k: v for k, v in line.items() if k not in ("alternatives", "quad", "words", "text", "box")}
    new.update(text=" ".join(w["text"] for w in ws), words=ws, box=[x, y, r - x, low - y])
    new["quad"] = [x, y, r, y, r, low, x, low]
    new["repairs"] = [*(line.get("repairs") or []), {"kind": "column_cut", "from": line.get("text", "")}]
    return new


def _measured(ocr: dict, image: Path) -> dict:
    """A copy of the page with each word's box set from its ink: in a line read across the gutter, OCR's own boxes
    are only estimates, with every space alike."""
    from .lines import trim_to_ink
    from .reader_text import fit_word_boxes

    page = copy.deepcopy(ocr)
    trim_to_ink(page, image)
    fit_word_boxes(page, image)
    return page


def _blank_strip(ocr: dict, image: Path) -> Gutter | None:
    """A strip down the page that nearly every full line leaves blank, but for a printed rule: the gutter of a page
    whose lines OCR joined one and all. In text set across the page, word spaces don't line up like that. The scan
    may lean: the widest strip over a few slants is taken."""
    live = [ln for ln in ocr.get("lines", []) if (ln.get("text") or "").strip() and ln.get("box")]
    if len(live) < 12:
        return None
    lh = statistics.median(_box(ln)[3] for ln in live)
    x0, x1 = min(_box(ln)[0] for ln in live), max(_box(ln)[0] + _box(ln)[2] for ln in live)
    full = [_box(ln) for ln in live if _box(ln)[2] > 0.85 * (x1 - x0)]
    if len(full) < 12 or lh <= 0:
        return None
    dark, kx, ky = _ink(ocr, image)
    a, b = int((x0 + 0.35 * (x1 - x0)) * kx), int((x0 + 0.65 * (x1 - x0)) * kx)
    rows = [(y, dark[int((y + 0.15 * h) * ky) : int((y + 0.85 * h) * ky)]) for _, y, _, h in full]
    inked = [(y, band.mean(axis=0) > 0.12) for y, band in rows if band.size]
    width, found = 0.4 * lh * kx, None
    for k in range(-8, 9):
        tilt = k / 400
        shifted = [at[max(0, a + round(tilt * y * kx)) :][: b - a] for y, at in inked]
        if any(len(part) != b - a for part in shifted):
            continue
        blank = np.flatnonzero(np.mean(shifted, axis=0) <= 0.15)
        strips = np.split(blank, np.flatnonzero(np.diff(blank) > 0.25 * lh * kx) + 1)  # a rule is no wider than that
        best = max(strips, key=len)
        if len(best) > width:
            width, found = len(best), Gutter(float(a + best[0]) / kx, float(a + best[-1]) / kx, tilt)
    return found


def _is_gutter(page: dict, strip: Gutter) -> bool:
    """Whether the halves of a page's lines on each side of a blank strip are two columns of running text."""
    halves: list[dict] = []
    for ln in page["lines"]:
        middle = sum(strip.at(_box(ln)[1])) / 2 if ln.get("box") else 0.0
        ws = [w for w in ln.get("words") or [] if w.get("box") and w.get("text") not in ("|", "\u00a6")]
        sides = [[w for w in ws if (w["box"][0] + w["box"][2] / 2 < middle) == first] for first in (True, False)]
        halves += [_part(ln, side) for side in sides] if all(sides) else [ln]
    return _find_gutter({**page, "lines": halves}) is not None


def split_column_lines(ocr: dict, image: Path | None = None) -> int:
    """Cut the lines OCR read across the gutter of a two-column page, and note the gutter on the page. Returns the
    number of lines cut. Text set across both columns stays whole: its words don't leave the gutter free, and in a run of
    such lines most don't."""
    ocr.pop("gutter", None)
    at, page = _find_gutter(ocr), ocr
    if image and at:
        page = _measured(ocr, image)
        at = _find_gutter(page) or at
    elif image and (strip := _blank_strip(ocr, image)):
        page = _measured(ocr, image)
        at = strip if _is_gutter(page, strip) else None
    if at is None:
        return 0
    g = _middle(at, page)
    lines = page["lines"]
    live = [ln for ln in lines if (ln.get("text") or "").strip() and ln.get("box")]
    lh = statistics.median(_box(ln)[3] for ln in live)
    ocr["gutter"] = round(g, 1)
    x0, x1 = min(_box(ln)[0] for ln in live), max(_box(ln)[0] + _box(ln)[2] for ln in live)
    text = [i for i, ln in enumerate(lines) if ln in live]
    insets = find_insets(lines, text, g, lh)
    boxed = {i for q in insets for i in q.lines}  # a box across the gutter is not cut
    across = [i for i in text if i not in boxed and _box(lines[i])[0] < g - lh and sum(_box(lines[i])[::2]) > g + lh]
    across.sort(key=lambda i: _box(lines[i])[1])
    one_sided = [_box(lines[i]) for i in text if i not in boxed and i not in set(across)]
    runs: list[list[int]] = []
    for i in across:
        y, h = _box(lines[i])[1], _box(lines[i])[3]
        if runs:
            py = _box(lines[runs[-1][-1]])[1]
            between = any(py + 0.5 * h < b[1] + b[3] / 2 < y for b in one_sided)
            if y - py < 2.2 * lh and not between:
                runs[-1].append(i)
                continue
        runs.append([i])
    blank = _open_rows(page, across, at, lh, image) if image else {}
    clear = dict(blank)
    for i in across:
        # both columns' own text just above and just below: a line between them is theirs too, however it fills the gutter
        _, y, _, _ = _box(lines[i])
        near = {(b[1] < y, b[0] >= g - lh) for b in one_sided if 0.6 * lh < abs(b[1] - y) < 1.6 * lh and b[2] > 8 * lh}
        joined = [_box(lines[j])[1] for j in across if clear.get(j)]
        near |= {(by < y, right) for by in joined if 0.6 * lh < abs(by - y) < 1.6 * lh for right in (False, True)}
        if blank.get(i) is False and len(near) == 4:
            blank[i] = True
    cut: dict[int, tuple[list[dict], list[dict]]] = {}
    for run in runs:
        text = [i for i in run if not _centred(lines[i], one_sided, lh, x0, x1)]  # a head says nothing about the text
        parts = {i: c for i in text if (c := _cut(lines[i], at, lh, blank.get(i)))}
        # nor does one column's line whose box only leans into the gutter
        text = [i for i in text if i in parts or min(g - _box(lines[i])[0], sum(_box(lines[i])[::2]) - g) > 2 * lh]
        if len(parts) >= 0.7 * len(text):
            cut.update(parts)
    for q in insets:
        cut |= _cut_from_box(q, page, lh, image)
    if cut:
        out: list[dict] = []
        for i, ln in enumerate(ocr["lines"]):
            out += [_part(lines[i], side) for side in cut[i]] if i in cut else [ln]
        ocr["lines"] = out
    return len(cut)


def _cut_from_box(q: Inset, page: dict, lh: float, image: Path | None) -> dict[int, tuple[list[dict], list[dict]]]:
    """The lines beside a box set into both columns that OCR read on into it, cut where the box starts or ends."""
    own = [_box(page["lines"][i]) for i in q.lines if _box(page["lines"][i])[2] > 4 * lh]
    if len(own) < 3:
        return {}
    out = {}
    strips = (
        (q.left, Gutter(q.left.edge, min(b[0] for b in own), 0.0)),
        (q.right, Gutter(max(b[0] + b[2] for b in own), q.right.edge, 0.0)),
    )
    for part, at in strips:
        middle = (at.end + at.start) / 2
        rows = []
        for i, ln in enumerate(page["lines"]):
            if (ln.get("text") or "").strip() and ln.get("box"):
                x, y, w, h = _box(ln)
                if x < middle - 2 * lh and x + w > middle + 2 * lh and part.beside(y + h / 2, 0.5 * lh):
                    rows.append(i)
        blank = _open_rows(page, rows, at, lh, image) if image else {}
        for i in rows:
            # two lines of type of different sizes read as one: where its words stand is only roughly known
            if c := _cut(page["lines"][i], at, lh, blank.get(i), 1.5 if blank.get(i) else 0.8):
                out[i] = c
    return out


def _inside_columns(box: Box, one_sided: list[Box], g: float, lh: float) -> bool:
    """Whether both columns' own lines stand close above and close below a line."""
    near = {
        (b[1] < box[1], b[0] >= g - lh) for b in one_sided if 0.6 * lh < abs(b[1] - box[1]) < 1.6 * lh and b[2] > 8 * lh
    }
    return len(near) == 4


def _box_without_columns(ocr: dict) -> bool:
    """Whether text runs round a box on a page with too few full lines to show where its columns are."""
    which = [i for i, ln in enumerate(ocr.get("lines", [])) if (ln.get("text") or "").strip() and ln.get("box")]
    if not which:
        return False
    boxes = [_box(ocr["lines"][i]) for i in which]
    middle = (min(b[0] for b in boxes) + max(b[0] + b[2] for b in boxes)) / 2
    found = find_insets(ocr["lines"], which, middle, statistics.median(b[3] for b in boxes))
    return any(len(q.lines) >= 3 for q in found)


def mark_read_across(ocr: dict, image: Path) -> bool:
    """Note on the page (`ocr["read_across"]`) that its lines, as they finally stand, look like two columns read
    straight across, and return whether they do. OCR can skip many lines of such a page; the gutter isn't found
    then, and the skipped lines are read again across both columns. Nothing is changed: the page is for a person to
    look at. `analysis.analyze_page` raises the flag, unless it found the columns by its own rules, which know nothing
    of a box between them (`ocr["box_unread"]`)."""
    ocr.pop("read_across", None)
    ocr.pop("box_unread", None)
    if not ocr.get("gutter"):
        strip = None if _find_gutter(ocr) else _blank_strip(ocr, image)
        found = _find_gutter(ocr) is not None or (strip is not None and _is_gutter(_measured(ocr, image), strip))
        if _box_without_columns(ocr):
            found = ocr["box_unread"] = True
    else:
        text = [i for i, ln in enumerate(ocr["lines"]) if (ln.get("text") or "").strip() and ln.get("box")]
        lh = statistics.median(_box(ocr["lines"][i])[3] for i in text)
        g = ocr["gutter"]
        boxed = {i for q in find_insets(ocr["lines"], text, g, lh) for i in q.lines}
        live = [_box(ocr["lines"][i]) for i in text if i not in boxed]
        width = max(b[0] + b[2] for b in live) - min(b[0] for b in live)
        across = sum(b[0] < g - 2 * lh and b[0] + b[2] > g + 2 * lh and b[2] > 0.6 * width for b in live)
        one_sided = sum(b[2] > 4 * lh for b in live) - across  # two of these to a row
        found = across > 0.25 * (across + one_sided / 2) and _blank_strip(ocr, image) is not None
        # even one line left whole in the middle of the text splits both columns there, and their order is lost
        crossing = [b for b in live if b[0] < g - 2 * lh and b[0] + b[2] > g + 2 * lh]
        sides = [b for b in live if b[0] + b[2] <= g + lh or b[0] >= g - lh]
        found = found or any(_inside_columns(b, sides, g, lh) for b in crossing)
    if found:
        ocr["read_across"] = True
    return found


def _side(box: Box, g: float, lh: float) -> int:
    """0 for a line of the left column, 1 for the right one, 2 across both. On a scan that leans, a column's line can
    reach a little into the gutter."""
    x, _, w, _ = box
    if x + w <= g + lh:
        return 0
    if x >= g - lh:
        return 1
    return 2 if x + w > g + 0.1 * w and x < g - 0.1 * w else int(x + w / 2 >= g)


def _sides(lines: list[dict], which: list[int], g: float, lh: float) -> dict[int, int]:
    """`_side` of each of the lines `which`. A line that seems to run a little way over the gutter, where the other
    column has a line of its own in the same row, belongs to one column: a speck or a dirty edge made its box wider.
    The last line of a caption across both columns goes with it (`_tails`). A tall box that several rows of a column
    run out of is a misreading, not a title, and cuts no column; nor does a line without a letter or digit, which can be
    the pattern of a photo."""
    out = {i: _side(_box(lines[i]), g, lh) for i in which}
    for i in [i for i in which if out[i] == 2]:
        x, y, w, h = _box(lines[i])
        over = (g - x, x + w - g)
        less = int(over[1] < over[0])
        row = [_box(lines[j]) for j in which if out[j] == less]
        if over[less] < 2 * lh and any(abs(b[1] + b[3] / 2 - y - h / 2) < 0.5 * lh and b[2] > 4 * lh for b in row):
            out[i] = 1 - less
        elif not any(c.isalnum() for c in lines[i].get("text") or ""):
            out[i] = int(less == 0)
    for i in [i for i in which if out[i] == 2 and _box(lines[i])[3] > 2 * lh]:
        x, y, w, h = _box(lines[i])
        beside = [_box(lines[j]) for j in which if out[j] != 2]
        out_of_it = [
            b for b in beside if y < b[1] + b[3] / 2 < y + h and (b[0] < x < b[0] + b[2] or b[0] < x + w < b[0] + b[2])
        ]
        if out_of_it and max(b[1] for b in out_of_it) - min(b[1] for b in out_of_it) > 0.5 * lh:
            out[i] = int(x + w / 2 >= g)
    out |= dict.fromkeys(_tails(lines, which, out, lh), 2)
    return out


def _tails(lines: list[dict], which: list[int], side: dict[int, int], lh: float) -> dict[int, int]:
    """The shorter rows centred right under a line across both columns, in one piece or several: a caption's last lines.
    Each piece with the line above it."""
    out: dict[int, int] = {}
    for i in sorted((i for i in which if side[i] == 2), key=lambda i: _box(lines[i])[1]):
        x, y, w, h = _box(lines[i])
        while w > 0:
            under = []
            for j in (j for j in which if j != i and j not in out):
                a, b, c, d = _box(lines[j])
                inside = a > x + 0.3 * lh and a + c < x + w - 0.3 * lh
                if inside and -0.25 * lh < b + d / 2 - y - h / 2 and b - y - h < 0.5 * lh:
                    under.append(j)
            a, b, c, d = _extent([_box(lines[j]) for j in under]) if under else (0.0, 0.0, 0.0, 0.0)
            if not under or d > 2 * lh or abs(a + c / 2 - x - w / 2) > 1.5 * lh:
                break
            out |= dict.fromkeys(under, i)
            x, y, w, h = a, b, c, d
    return out


def caption_tails(lines: list[dict], g: float) -> dict[int, int]:
    """`_tails` of a page with a gutter at `g`: what stands at its foot can be the end of a caption."""
    live = [i for i, ln in enumerate(lines) if (ln.get("text") or "").strip() and ln.get("box")]
    lh = statistics.median(_box(lines[i])[3] for i in live) if live else 0.0
    return _tails(lines, live, {i: _side(_box(lines[i]), g, lh) for i in live}, lh)


def column_lines(lines: list[dict], g: float) -> set[int]:
    """The lines of a page with a gutter at `g` that are plainly one of its columns' text: in one column, with a line
    of that column close above or below that is long too. A running head, a page number or a printer's mark
    isn't: it stands apart, or is short."""
    live = [i for i, ln in enumerate(lines) if (ln.get("text") or "").strip() and ln.get("box")]
    if not live:
        return set()
    lh = statistics.median(_box(lines[i])[3] for i in live)
    sides: tuple[list[int], list[int], list[int]] = ([], [], [])
    boxed = {i for q in find_insets(lines, live, g, lh) for i in q.lines}
    for i, s in _sides(lines, [i for i in live if i not in boxed], g, lh).items():
        sides[s].append(i)
    out: set[int] = set()
    for side in sides[:2]:
        if not side:
            continue
        # OCR can give one printed line in pieces: what counts is the row
        rows = [(row, _extent([_box(lines[i]) for i in row])) for row in _row_groups(lines, side)]
        full = statistics.median(b[2] for _, b in rows)
        ys = [b[1] for _, b in rows]
        steps = [b - a for a, b in zip(ys, ys[1:], strict=False) if b - a > 0.5 * lh]
        close = min(1.8 * lh, 1.4 * statistics.median(steps)) if steps else 1.8 * lh
        for row, (_, y, w, h) in rows:
            near = [b for other, b in rows if other is not row and abs(b[1] - y) < close and b[2] > 0.6 * full]
            if near and (w > 0.6 * full or any(b[1] < y for b in near)) and w > 2 * h:
                out |= set(row)
    return out


def _joins(a: str, b: str) -> int:
    """How well text ending with line `a` runs on into line `b` (a capital says little: it can be a name)."""
    a, b = a.rstrip(" \"'\u201d\u2019)"), b.lstrip(" \"'\u201c\u2018(\u00ab")
    if not a or not b:
        return 0
    small = _small_start(b)
    if a[-1] in "-\u00ac":
        return 2 if small else -1
    if a[-1] in ".!?:":
        return -1 if small else 1
    return 1 if small else 0


def _heading_like(line: dict, lh: float) -> bool:
    """Whether a line between two sections looks like a heading: in capitals, or in larger type."""
    letters = [c for c in line.get("text") or "" if c.isalpha()]
    return len(letters) > 2 and (_box(line)[3] > 1.45 * lh or sum(c.isupper() for c in letters) > 0.7 * len(letters))


def _runs_on(up: Section, low: Section, lines: list[dict], lh: float, text: set[int]) -> bool:
    """Whether two columns go on down the page past what stands between two sections of it. `text` is the columns' own
    lines (`column_lines`): where both sections have them on both sides, the words in a picture are not a column's last or
    first."""
    own = [[i for i in side if i in text] for side in (*up[:2], *low[:2])]
    if all(own):
        up, low = (own[0], own[1], up[2]), (own[2], own[3], low[2])

    def t(i: int) -> str:
        return (lines[i].get("text") or "").strip()

    if bool(up[0]) != bool(up[1]):  # a picture fills one of them above, and its caption stands in the way
        s = 0 if up[0] else 1
        if len(_row_groups(lines, up[s])) < 3:  # the end of a paragraph across both columns, not a column
            return False
        return bool(low[s]) and _small_start(t(low[s][0])) and _joins(t(up[s][-1]), t(low[s][0])) > 0
    if not (up[0] and up[1] and low[0] and low[1]):
        return False

    down = _joins(t(up[0][-1]), t(low[0][0])) + _joins(t(up[1][-1]), t(low[1][0])) + _joins(t(low[0][-1]), t(up[1][0]))
    over = _joins(t(up[0][-1]), t(up[1][0])) + _joins(t(up[1][-1]), t(low[0][0])) + _joins(t(low[0][-1]), t(low[1][0]))
    bottom = max(_box(lines[i])[1] + _box(lines[i])[3] for i in up[0] + up[1])
    if min(_box(lines[i])[1] for i in low[0] + low[1]) - bottom <= 5 * lh:
        return down > over
    # a picture set into the page: the columns run on under it, unless the text above it came to its end, or the
    # words say otherwise, or say nothing and a heading stands there
    ends = [t(side[-1]).rstrip("\"'\u201d\u2019)")[-1:] in (".", "!", "?") for side in up[:2]]
    if not any(ends):
        return True
    if all(ends) and not any(_small_start(t(side[0])) for side in low[:2]):
        return False
    return down > over or (down == over and not any(_heading_like(lines[i], lh) for i in low[2]))


def _extent(boxes: list[Box]) -> Box:
    x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return x, y, max(b[0] + b[2] for b in boxes) - x, max(b[1] + b[3] for b in boxes) - y


def _row_groups(lines: list[dict], which: list[int]) -> list[list[int]]:
    """The lines row by row from top to bottom, and the pieces of one row from left to right."""
    rows: list[list[int]] = []
    for i in sorted(which, key=lambda i: _box(lines[i])[1] + _box(lines[i])[3] / 2):
        _, y, _, h = _box(lines[i])
        if rows:
            _, ry, _, rh = _box(lines[rows[-1][0]])
            if y + h / 2 - ry - rh / 2 < 0.4 * min(h, rh):
                rows[-1].append(i)
                continue
        rows.append([i])
    return [sorted(row, key=lambda j: _box(lines[j])[0]) for row in rows]


def _rows(lines: list[dict], which: list[int]) -> list[int]:
    return [i for row in _row_groups(lines, which) for i in row]


def _place(box: Inset, lines: list[dict], order: list[int], g: float, lh: float) -> int:
    """Where in `order` a box set into both columns is read: before the paragraph that starts nearest its top, so that
    it breaks no sentence. After the text when no paragraph starts beside it."""
    near: list[tuple[float, int]] = []
    for part, right in ((box.left, False), (box.right, True)):
        starts: list[tuple[float, float, int]] = []  # where the column's rows beside the box start
        for k, i in enumerate(order[1:], 1):
            x, y, _, h = _box(lines[i])
            _, py, _, ph = _box(lines[order[k - 1]])
            mid = y + h / 2
            if (x >= g) == right and part.beside(mid, 1.5 * lh) and mid - py - ph / 2 > 0.5 * lh:
                starts.append((x, mid, k))
        if starts:
            edge = sorted(starts)[len(starts) // 4][0]
            near += [(abs(mid - box.top), k) for x, mid, k in starts if 0.6 * lh < x - edge < 3.5 * lh]
    return min(near)[1] if near else len(order)


def column_order(lines: list[dict], body: list[int], g: float) -> list[int]:
    """`body` (line indices) of a page with a gutter at `g`, in reading order. A box set into both columns is read apart
    from them (`_place`), and so is the caption of a picture that fills one column and reaches into the other."""
    lh = statistics.median(_box(lines[i])[3] for i in body)
    boxes = [q for q in find_insets(lines, body, g, lh) if q.lines]
    boxed = {i for q in boxes for i in q.lines}
    text = [i for i in body if i not in boxed]
    past = _run_past(lines, text, g, lh)
    captions = {i for caption, _ in past for i in caption}
    order = _column_order(lines, [i for i in text if i not in captions], g, lh)
    for caption, filled in past:
        k = _place_caption(caption, filled, lines, order, g, lh)
        order[k:k] = caption
    for q in sorted(boxes, key=lambda q: q.top):
        k = _place(q, lines, order, g, lh)
        order[k:k] = _rows(lines, [i for i in q.lines if i not in order])
    return order


def _run_past(lines: list[dict], which: list[int], g: float, lh: float) -> list[tuple[list[int], int]]:
    """The lines across both columns that end neither, since one column's own text comes down beside them: the caption
    of a picture that fills the other column and reaches into this one. Each caption with the column filled: where both
    have text beside it, the one with fewer lines above it."""
    side = _sides(lines, which, g, lh)
    captions: list[list[int]] = []
    for i in sorted((i for i in which if side[i] == 2), key=lambda i: _box(lines[i])[1]):
        if captions and _box(lines[i])[1] - sum(_box(lines[captions[-1][-1]])[1:4:2]) < lh:
            captions[-1].append(i)
        else:
            captions.append([i])
    out = []
    for caption in captions:
        x, y, w, h = _extent([_box(lines[i]) for i in caption])
        over = [sum(side[i] == s and y - 12 * lh < _box(lines[i])[1] < y for i in which) for s in (0, 1)]
        for s in (0, 1) if over[0] >= over[1] else (1, 0):
            clear = [_box(lines[i]) for i in which if side[i] == s and _box(lines[i])[2] > 4 * lh]
            clear = [b for b in clear if b[0] + b[2] < x + 0.5 * lh or b[0] > x + w - 0.5 * lh]
            down = [b[1] + b[3] / 2 - y for b in clear]
            # four lines or more, down to beside it or on from there: not pieces of the caption itself
            if any(-0.5 * lh < d < h + 0.5 * lh for d in down) and sum(-6 * lh < d < h + 6 * lh for d in down) >= 4:
                for j in which:  # OCR can give a caption's rows in pieces
                    a, b, c, d = _box(lines[j])
                    inside = x - 0.5 * lh < a and a + c < x + w + 0.5 * lh
                    beside = side[j] == 1 - s and min(abs(a - x - w), abs(x - a - c)) < 2 * lh
                    if j not in caption and y < b + d / 2 < y + h and (inside or beside):
                        caption.append(j)
                out.append((_rows(lines, caption), 1 - s))
                break
    return out


def _place_caption(caption: list[int], filled: int, lines: list[dict], order: list[int], g: float, lh: float) -> int:
    """Where in `order` the caption of a picture that fills a column is read: like a box (`_place`), before the
    paragraph of that column that starts nearest the picture's top. A picture at the top of the column goes with the
    text under it: its caption is read after the heading there. After the text when no paragraph starts there."""
    top = _box(lines[caption[0]])[1]
    own = [(k, _box(lines[i])) for k, i in enumerate(order) if (_box(lines[i])[0] >= g) == bool(filled)]
    above = [b[1] + b[3] for _, b in own if b[1] + b[3] / 2 < top]
    if not own:
        return len(order)
    edge = sorted(b[0] for _, b in own)[len(own) // 4]
    if not above:
        end = sorted(b[0] + b[2] for _, b in own)[3 * len(own) // 4]
        place = {i: k for k, i in enumerate(order)}
        for row in _row_groups(lines, [order[k] for k, _ in own]):
            x, _, w, _ = _extent([_box(lines[i]) for i in row])
            if 0.6 * lh < x - edge < 3.5 * lh and end - x - w < 0.6 * lh:  # a heading's lines are centred
                return min(place[i] for i in row)
        return len(order)
    starts = [(abs(b[1] - max(above)), k) for k, b in own if 0.6 * lh < b[0] - edge < 3.5 * lh and b[2] > 4 * lh]
    if not starts:
        return len(order)
    k = min(starts)[1]
    own_places = [q for q, _ in own]
    while (n := own_places.index(k)) and own_places[n - 1] == k - 1:  # before a heading's first line, not its second
        a, b = lines[order[k - 1]], lines[order[k]]
        if not (_heading_like(a, lh) and _heading_like(b, lh) and _box(b)[1] - _box(a)[1] < 2.5 * lh):
            break
        k -= 1
    return k


def _column_order(lines: list[dict], body: list[int], g: float, lh: float) -> list[int]:
    """`column_order` of a page's own text. A line across both columns, or a blank
    band across the page, ends a section, whose left column is read before its right one. Columns that run on past
    a picture in the middle of the page (`_runs_on`) are read down the page, and its caption follows them."""

    def top(i: int) -> tuple[float, float]:
        return _box(lines[i])[1], _box(lines[i])[0]

    side = _sides(lines, body, g, lh)
    sections: list[Section] = [([], [], [])]
    bottom = None
    for i in sorted(body, key=top):
        _, y, _, h = _box(lines[i])
        s = side[i]
        if (sections[-1][0] or sections[-1][1]) and (s == 2 or (bottom is not None and y - bottom > 2.5 * lh)):
            sections.append(([], [], []))
        sections[-1][s].append(i)
        bottom = max(bottom or 0.0, y + h)
    text = column_lines(lines, g)
    if text:  # a first or last line that stands a little apart is as wide as the others; words in a picture aren't
        full = statistics.median(_box(lines[i])[2] for i in text)
        text |= {i for i in body if side[i] != 2 and _box(lines[i])[2] > 0.6 * full and _box(lines[i])[3] < 2 * lh}
    kept = sections[:1]
    for left, right, across in sections[1:]:
        if across or any(i in text for i in left + right) or not kept[-1][0] + kept[-1][1]:
            kept.append((left, right, across))
        else:  # words in a picture between two parts of the columns
            kept[-1] = (kept[-1][0] + left, kept[-1][1] + right, kept[-1][2])
    sections = [(_rows(lines, left), _rows(lines, right), _rows(lines, across)) for left, right, across in kept]
    out: list[int] = []
    cur, after = sections[0], []
    for nxt in sections[1:]:
        if _runs_on(cur, nxt, lines, lh, text):
            after += nxt[2]
            cur = (cur[0] + nxt[0], cur[1] + nxt[1], cur[2])
        else:
            out += [*cur[2], *cur[0], *cur[1], *after]
            cur, after = nxt, []
    return [*out, *cur[2], *cur[0], *cur[1], *after]
