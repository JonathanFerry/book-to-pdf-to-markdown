"""A box or a picture set into both columns of a page, with the text running round it (magazines).

Beside it both columns are narrower: the left one's lines end early and the right one's start late, line after line
at the same place. What stands between them is the box's own text or a caption. Read with the columns it would be mixed
into both, a line at a time. Here it is told from them, for the search for the gutter (`columns._find_gutter`) and the
reading order (`columns.column_order`).
"""

from __future__ import annotations

import statistics
from typing import NamedTuple

Box = tuple[float, float, float, float]


def _box(line: dict) -> Box:
    x, y, w, h = line["box"][:4]
    return float(x), float(y), float(w), float(h)


class Narrow(NamedTuple):
    """A stretch of one column whose lines stop short of the gutter at the same place `edge`."""

    edge: float
    top: float
    bottom: float

    def beside(self, y: float, slack: float) -> bool:
        return self.top - slack <= y <= self.bottom + slack


class Inset(NamedTuple):
    left: Narrow
    right: Narrow
    lines: list[int]  # what stands between the two narrowed columns, in no order

    @property
    def top(self) -> float:
        return max(self.left.top, self.right.top)

    @property
    def bottom(self) -> float:
        return min(self.left.bottom, self.right.bottom)


def _narrowed(spans: list[tuple[float, float, float]], outer: float, inner: float, lh: float) -> list[Narrow]:
    """Where a column between `outer` (the page's margin) and `inner` (the gutter) is narrowed. `spans` holds every line
    of the page as (its end towards the margin, its end towards the gutter, the middle of its height), with x growing
    towards the gutter."""
    own = [s for s in spans if -1.5 * lh < s[0] - outer < 3.5 * lh]
    short = sorted((y, far) for _, far, y in own if far < inner - 2.5 * lh and far > outer + 3 * lh)
    full = sorted(y for _, far, y in own if abs(far - inner) < 1.5 * lh)  # not a line OCR read on across the box
    out: list[Narrow] = []
    for _ in range(4):
        best: list[tuple[float, float]] = []
        for _, edge in short:
            run: list[tuple[float, float]] = []
            for y, far in short:
                if abs(far - edge) > 0.6 * lh:
                    continue
                if run and (y - run[-1][0] > 8 * lh or any(run[-1][0] < f < y for f in full)):
                    run = []
                if not run or y - run[-1][0] > 0.5 * lh:
                    run.append((y, far))
                if len(run) > len(best):
                    best = list(run)
        if len(best) < 4:
            break
        top, bottom = best[0][0], best[-1][0]
        out.append(Narrow(statistics.median(far for _, far in best), top, bottom))
        short = [(y, far) for y, far in short if not top <= y <= bottom]
    return out


def find_insets(lines: list[dict], which: list[int], g: float, lh: float) -> list[Inset]:
    """The boxes and pictures set into both columns, among the lines `which` of a page with its gutter at `g`."""
    at = {i: _box(lines[i]) for i in which}
    wide = [b for b in at.values() if b[2] > 4 * lh]
    lefts = sorted(b[0] for b in wide if b[0] < g - 4 * lh)
    rights = sorted(b[0] + b[2] for b in wide if b[0] + b[2] > g + 4 * lh)
    if len(lefts) < 5 or len(rights) < 5:
        return []
    x0, x1 = lefts[len(lefts) // 10], rights[(9 * len(rights)) // 10]
    left = _narrowed([(x, x + w, y + h / 2) for x, y, w, h in at.values()], x0, g, lh)
    right = _narrowed([(-x - w, -x, y + h / 2) for x, y, w, h in at.values()], -x1, -g, lh)
    out: list[Inset] = []
    for a in left:
        for b in (n._replace(edge=-n.edge) for n in right):
            if min(a.bottom, b.bottom) - max(a.top, b.top) < 2 * lh:
                continue
            mine = []
            for i, (x, y, w, h) in at.items():
                mid = y + h / 2
                # just above and just below, only a line across the gutter is the box's: the columns have lines there too
                near = 2.5 * lh if x < g - lh and x + w > g + lh else 0.4 * lh
                lo = a.edge if a.beside(mid, near) else g
                hi = b.edge if b.beside(mid, near) else g
                if lo < hi and x >= lo - 0.3 * lh and x + w <= hi + 0.3 * lh:
                    mine.append(i)
            out.append(Inset(a, b, mine))
    return out
