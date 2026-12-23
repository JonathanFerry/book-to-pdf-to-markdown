"""Shared page analysis for every route.

Input per page: an OCR-shaped JSON (from Vision, or converted from a PDF text
layer) with lines, word boxes and confidences, plus optionally the page image.
Output per page: reading order, line roles (header / footer / page number /
footnote / body), printed page number, and quality flags. Book level: running
heads, printed-page sequence, duplicate pages, boundary continuity.

Everything here is a heuristic and reports itself as one: a flag means "look
here", the absence of flags is not proof. Proof of capture completeness comes
from the capture engine's navigation evidence or from an independent page
sequence, never from this module alone.
"""

from __future__ import annotations

import hashlib
import re
import statistics
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from . import imaging
from .ocrfix import wordlist
from .ocrfix.columns import caption_tails, column_lines, column_order
from .util import word_chars

_CONFUSABLE = str.maketrans({"I": "1", "l": "1", "|": "1", "O": "0", "o": "0"})


def fix_digits(tok: str) -> str:
    """OCR often reads a folio '81' as '8I' or '1O'; repair a short token that is mostly digits."""
    if 1 <= len(tok) <= 4 and any(c.isdigit() for c in tok) and all(c.isdigit() or c in "IlO|o" for c in tok):
        return tok.translate(_CONFUSABLE)
    return tok


ROMAN_RE = re.compile(r"^(?=[ivxlcdm]+$)m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$", re.I)
NUM_RE = re.compile(r"^\d{1,4}$")
HEAD_NUM_RE = re.compile(r"^(?:(\d{1,4})\s+\S.*|.*\S\s+(\d{1,4}))$")
MATH_CHARS = set("∑∫√≈≠≤≥±×÷∞∂∆∇πσμλθβαγε∈∉⊂⊃∪∩→⇒⇔")
TERMINAL = tuple('.!?:;"”’)…')


def roman_to_int(s: str) -> int | None:
    if not s or not ROMAN_RE.match(s):
        return None
    vals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    s = s.lower()
    total = 0
    for i, ch in enumerate(s):
        v = vals[ch]
        if i + 1 < len(s) and vals[s[i + 1]] > v:
            total -= v
        else:
            total += v
    return total


def norm_letters(s: str) -> str:
    return word_chars(s)


@dataclass
class PageAnalysis:
    page: int  # 1-based position in the book's page sequence
    width: float
    height: float
    order: list[int]  # line indices in reading order
    roles: dict[int, str]  # line index -> role
    printed: str | None  # printed page label as seen ("81", "xii")
    printed_num: int | None  # numeric value (roman converted)
    printed_kind: str | None  # arabic | roman
    columns: int
    mean_conf: float
    low_conf_lines: list[int]
    chars: int
    flags: list[dict] = field(default_factory=list)
    figures: list[dict] = field(default_factory=list)
    heading_lines: list[int] = field(default_factory=list)
    printed_candidates: list = field(default_factory=list)

    def flag(self, kind: str, severity: str, detail: str, **extra) -> None:
        self.flags.append({"kind": kind, "severity": severity, "detail": detail, "page": self.page, **extra})


def _box(line: dict) -> tuple[float, float, float, float]:
    b = line.get("box") or [0, 0, 0, 0]
    return float(b[0]), float(b[1]), float(b[2]), float(b[3])


_MARK_ONLY = re.compile(r"^[\u2022\u00b7\u25aa\u25a0\u25cf_\-\u2013\u2014*|.,:;'\"]+$")


def text_box(line: dict) -> list:
    """A line's box from its first to its last word that is more than a mark: a bullet or a blank OCR
    read off a dotted rule or out of the gutter beside it isn't where the line's text starts."""
    x, y, w, h = _box(line)
    ws = [wd for wd in (line.get("words") or []) if wd.get("box") and (wd.get("text") or "").strip()]
    core = [wd for wd in ws if not _MARK_ONLY.match(wd["text"].strip())]
    if not core:
        return [x, y, w, h]
    x0 = min(wd["box"][0] for wd in core)
    x1 = max(wd["box"][0] + wd["box"][2] for wd in core)
    return [x0, y, max(1.0, x1 - x0), h]


def rule_marks(lines: list[dict], lh: float) -> list[float]:
    """Where a printed upright rule (a dotted line between columns) runs: OCR reads its dots as
    bullets at the start of the lines beside it, three or more one above another at one x, over at
    least four lines' height. Returns the rules' x positions. (A rule's dot is one mark: a run of dots
    before a phone number, "..", is the end of a dotted leader, not a rule.)"""
    marks = []
    for ln in lines:
        ws = [wd for wd in (ln.get("words") or []) if wd.get("box") and (wd.get("text") or "").strip()]
        if (
            len(ws) >= 2
            and len(ws[0]["text"].strip()) == 1
            and _MARK_ONLY.match(ws[0]["text"].strip())
            and not _MARK_ONLY.match(ws[1]["text"].strip())
        ):
            b = ws[0]["box"]
            marks.append((b[0] + b[2] / 2.0, b[1]))
    out = []
    for x, _ in sorted(marks):
        near = [m for m in marks if abs(m[0] - x) <= 0.3 * lh]
        if len(near) >= 3 and max(m[1] for m in near) - min(m[1] for m in near) >= 4 * lh:
            if not out or abs(out[-1] - x) > 0.3 * lh:
                out.append(x)
    return out


def column_blocks(  # noqa: C901
    boxes: list, lh: float, H: float = 0.0, texts: list | None = None, rules: list | None = None
) -> list[list[int]] | None:
    """Blocks of a page laid out in columns, in reading order: column by column, and within a column
    block by block (the text above a line that spans the columns, then that line, then what is below).
    `boxes` are [x, y, w, h] (one per line, any units), `lh` the page's usual line height, `H` the page
    height (lines in its top or bottom tenth, a running head or folio, come first or last).

    A column gutter is an upright band at least half a line wide that no line crosses (one line in
    twelve may span it: a title across both columns), with at least three lines on each side, side by
    side over at least two lines of height, and the lines on each side mostly at least four line heights
    long (so a list's numbers, a speaker's labels or a contents page's page numbers are not a column)
    and, given the lines' `texts`, running text: at least three in ten of the lines with letters on each side starting with a
    small letter (a contents page's titles beside their chapter labels, or a table's rows, read across).
    Each side is split again (several step captions side by side). Returns None when the page has no
    such gutter: its lines keep the order they had."""
    ids = [i for i, b in enumerate(boxes) if b and b[2] > 0 and b[3] > 0]
    if len(ids) < 6 or lh <= 0:
        return None
    X0 = np.array([float(b[0]) if b else 0.0 for b in boxes])
    X1 = np.array([float(b[0]) + float(b[2]) if b else 0.0 for b in boxes])
    Y0 = np.array([float(b[1]) if b else 0.0 for b in boxes])
    Y1 = np.array([float(b[1]) + float(b[3]) if b else 0.0 for b in boxes])
    first = [re.search(r"[^\W\d_]", t or "") for t in (texts or [])]
    # a line's first letter is a small one starting a word: the "th" of a table's "95th" is a figure's
    # ending, not a line starting with a small letter (a row of percentiles taken for running text split
    # a table in two); a numbered item's "1. flexible" still is one
    LOW = (
        np.array(
            [
                bool(m and m.group(0).islower() and (m.start() == 0 or not t[m.start() - 1].isalnum()))
                for m, t in zip(first, texts or [], strict=False)
            ]
        )
        if texts is not None
        else None
    )
    LET = np.array([bool(m) for m in first]) if texts is not None else None

    def large(sel) -> bool:
        """At least half the lines set in type a quarter larger than the page's usual line or more."""
        return bool(np.mean((Y1[sel] - Y0[sel]) >= 1.25 * lh) >= 0.5)

    def running(sel) -> bool:
        """At least three lines in ten of those with letters start with a small letter."""
        n = int(LET[sel].sum())
        return n > 0 and LOW[sel].sum() >= 0.3 * n

    def gutter(sub: list[int], nested: bool = False):
        if len(sub) < (6 if not nested else 4):
            return None
        # inside a column found already, a short caption (two lines, a few words each, a name) is a column too
        least, wmin = (2, 2.5) if nested else (3, 4.0)
        s = np.array(sub)
        x0, x1 = X0[s], X1[s]
        w = x1 - x0
        cx = (x0 + x1) / 2.0
        best = None
        allowed = max(1, len(sub) // 12)
        for g in np.arange(x0.min() + lh, x1.max() - lh, lh / 4.0):
            cross = (x0 < g - 2) & (x1 > g + 2)
            # a line reaching only a little way over the gutter (a stray mark read with it, a box set a
            # letter wide) belongs to the side it mostly lies on; one well into both sides spans them
            lp, rp = g - x0, x1 - g
            to_left = cross & ((rp < 0.25 * w) | (rp < 2 * lh))
            to_right = cross & ~to_left & ((lp < 0.25 * w) | (lp < 2 * lh))
            span = cross & ~to_left & ~to_right
            pl, pr = ~cross & (cx < g), ~cross & (cx >= g)
            left, right = pl | to_left, pr | to_right
            if left.sum() < least or right.sum() < least or not pl.any() or not pr.any():
                continue
            if (to_left | to_right).sum() > max(allowed, len(sub) // 6):
                continue  # (a few lines indented over it: a paragraph's start)
            # lines across that run through a column (a column line just above one and another just below it)
            inside = False
            for i in s[span]:
                for side in (s[left], s[right]):
                    up = np.any((Y1[side] <= Y0[i] + 0.3 * lh) & (Y0[i] - Y1[side] <= 1.5 * lh))
                    dn = np.any((Y0[side] >= Y1[i] - 0.3 * lh) & (Y0[side] - Y1[i] <= 1.5 * lh))
                    if up and dn:
                        inside = True
                        break
                if inside:
                    break
            # more lines across than a title or two: only where they don't run through a column, as a
            # paragraph set full width over a picture with text wrapped beside it, or a caption under them
            if span.sum() > allowed:
                if inside:
                    continue
                # and the two sides must really stand side by side, a few lines each (not one short line
                # beside a page of text that all crosses the gap)
                lo_, ro_ = s[left], s[right]
                core_l = sum(1 for i in lo_ if np.any((Y0[ro_] < Y1[i]) & (Y1[ro_] > Y0[i])))
                core_r = sum(1 for i in ro_ if np.any((Y0[lo_] < Y1[i]) & (Y1[lo_] > Y0[i])))
                if min(core_l, core_r) < least:
                    continue
                # each side a column: a run of lines one under another, not lines dotted down the page (a
                # form's blanks at the ends of the lines across)
                if (
                    min(
                        max(len(r) for r in bands([int(i) for i in lo_])),
                        max(len(r) for r in bands([int(i) for i in ro_])),
                    )
                    < least
                ):
                    continue
            gap = x0[pr].min() - x1[pl].max()
            if gap < 0.5 * lh:
                continue
            if np.median(w[left]) < wmin * lh or np.median(w[right]) < wmin * lh:
                continue
            if LOW is not None and not nested and not (running(s[left]) and running(s[right])):
                # not running text on both sides: columns all the same when a printed rule runs down the
                # gutter, or when one side is running text and the other a title set large beside it
                ruled = any(x1[pl].max() <= r <= x0[pr].min() for r in (rules or []))
                titled = (running(s[left]) and large(s[right])) or (running(s[right]) and large(s[left]))
                if not (ruled or titled):
                    continue
            ly0, ly1 = Y0[s][left].min(), Y1[s][left].max()
            ry0, ry1 = Y0[s][right].min(), Y1[s][right].max()
            if min(ly1, ry1) - max(ly0, ry0) < min(2 * lh, 0.8 * min(ly1 - ly0, ry1 - ry0)):
                # not side by side: inside a column layout already found, blocks well apart across (the
                # last step's caption set higher than the others) are still read left to right
                if not (nested and gap >= lh):
                    continue
            # the most even split first (two columns before the narrow ones inside them), then the widest gap
            # (a gutter whose crossing lines run through a column is a worse one: a sidebar's long line)
            key = (int(inside), int(cross.sum()), -min(left.sum(), right.sum()), -gap)
            if best is None or key < best[0]:
                best = (key, [int(i) for i in s[left]], [int(i) for i in s[right]], [int(i) for i in s[span]])
        return best

    def bands(sub: list[int], gap: float = 0.6) -> list[list[int]]:
        """`sub` cut at every blank band at least `gap` lines high that runs across all of it."""
        out: list[list[int]] = []
        bottom = None
        for i in sorted(sub, key=lambda i: Y0[i]):
            if out and Y0[i] - bottom < gap * lh:
                out[-1].append(i)
                bottom = max(bottom, Y1[i])
            else:
                out.append([i])
                bottom = Y1[i]
        return out

    split = [False]
    later: list[list[int]] = []

    def cut(sub: list[int], depth: int, nested: bool = False) -> list[list[int]]:
        # parts of the page set well apart (a picture's height of blank paper across the whole width, as
        # between a heading block and the step captions under the photos) are read one after the other
        parts = bands(sub, 2.5) if depth < 8 else [sub]
        if len(parts) > 1:
            return [blk for part in parts for blk in cut(part, depth + 1, nested)]
        found = gutter(sub, nested) if depth < 8 else None
        if not found:
            return [sorted(sub, key=lambda i: (Y0[i], X0[i]))]
        split[0] = True
        _, left, right, span = found
        import os as _o

        if _o.environ.get("CBDBG"):
            print("  " * depth, "cut", nested, "L", sorted(left), "R", sorted(right), "S", sorted(span))
        # a table: rows of cells on both sides, each row set apart by blank space across the page; read
        # row by row, each row's cells left then right
        rows = bands(sub)
        L, R = set(left), set(right)
        shared = [r for r in rows if L & set(r) and R & set(r)]
        both = len(shared)
        # each row's cells start level with one another
        level = sum(
            1 for r in shared if abs(min(Y0[i] for i in r if i in L) - min(Y0[i] for i in r if i in R)) <= 0.5 * lh
        )
        # every break on either side shared by the other (two columns of text break together only now and then)
        if both >= 3 and both >= 0.8 * max(len(bands(left)), len(bands(right))) and level >= 0.8 * both:
            out: list[list[int]] = []
            for r in rows:
                out += sections(
                    [i for i in r if i in L],
                    [i for i in r if i in R],
                    [i for i in r if i not in L and i not in R],
                    lambda part: [sorted(part, key=lambda i: (Y0[i], X0[i]))],  # noqa: B023
                )
            return out
        # inside a column, a short narrow caption beside the text it sits in (a portrait's name) comes after
        # that text, not in the middle of its sentence
        if (
            left
            and right
            and nested
            and len(left) * 3 <= len(right)
            and np.median(X1[left] - X0[left]) < 0.6 * np.median(X1[right] - X0[right])
        ):
            # read at the end of the page: anywhere inside the text it would break a sentence (only what sits
            # beside that text; a heading above it stays where it is)
            top_, bot_ = min(Y0[i] for i in right), max(Y1[i] for i in right)
            beside = [i for i in left if Y0[i] >= top_ - 0.5 * lh and Y1[i] <= bot_ + 0.5 * lh]
            if beside:
                later.append(sorted(beside, key=lambda i: (Y0[i], X0[i])))
                left = [i for i in left if i not in beside]
        return sections(left, right, span, lambda part: cut(part, depth + 1, True))

    def sections(left, right, span, inner) -> list[list[int]]:
        """Left side, then right side, between the lines that span both (titles across the columns). A
        side's run of lines (no blank line's height inside it) stays whole, in the section it starts in:
        a heading set beside a sidebar doesn't cut the sidebar in two."""
        span = sorted(span, key=lambda i: Y0[i])
        edges = [Y0[i] for i in span]

        def sec(y):
            return sum(1 for e in edges if e <= y)

        parts: dict = {}
        for k, side in enumerate((left, right)):
            for run in bands(side):
                parts.setdefault((sec(min(Y0[i] for i in run)), k), []).extend(run)
        out: list[list[int]] = []
        for n in range(len(span) + 1):
            if n > 0:
                out.append([span[n - 1]])
            for k in (0, 1):
                if (n, k) in parts:
                    out += inner(parts[(n, k)])
        return out

    # a running head or folio: in the page's top or bottom tenth, a clear line's height from the lines
    # under (over) it, so a column's last line near the foot of the page stays in its column
    def apart(i, up: bool) -> bool:
        # lines on the same row (the head's other half) don't count
        near = [
            o
            for o in ids
            if o != i
            and X0[o] < X1[i]
            and X1[o] > X0[i]
            and min(Y1[o], Y1[i]) - max(Y0[o], Y0[i]) < 0.5 * min(Y1[o] - Y0[o], Y1[i] - Y0[i])
        ]
        if up:
            return all(Y0[o] - Y1[i] >= 0.5 * lh for o in near if Y0[o] >= Y0[i])
        return all(Y0[i] - Y1[o] >= 0.5 * lh for o in near if Y0[o] <= Y0[i])

    head = [i for i in ids if H and Y1[i] < 0.12 * H and apart(i, True)]
    foot = [i for i in ids if H and Y0[i] > 0.9 * H and i not in head and apart(i, False)]
    rest = [i for i in ids if i not in head and i not in foot]
    blocks = cut(rest, 0)
    if not split[0] or len(blocks) + len(later) <= 1:
        return None
    return (
        ([sorted(head, key=lambda i: (Y0[i], X0[i]))] if head else [])
        + blocks
        + later
        + ([sorted(foot, key=lambda i: (Y0[i], X0[i]))] if foot else [])
    )


def _rows_order(lines: list[dict], idx: list[int]) -> list[int]:
    """Lines top to bottom; lines on the same visual row left to right."""
    rows: list[list[int]] = []
    for i in sorted(idx, key=lambda i: (_box(lines[i])[1], _box(lines[i])[0])):
        x, y, w, h = _box(lines[i])
        if rows:
            rx, ry, rw, rh = _box(lines[rows[-1][0]])
            if abs((y + h / 2) - (ry + rh / 2)) < min(h, rh) * 0.4:
                rows[-1].append(i)
                continue
        rows.append([i])
    return [i for r in rows for i in sorted(r, key=lambda j: _box(lines[j])[0])]


def reading_order(
    lines: list[dict], W: float, H: float, roles: dict[int, str], rules: list | None = None, gutter: float | None = None
) -> tuple[list[int], int]:
    """_reading_order, with a picture's labels (lines marked "label" at OCR) read after the page's text."""
    labels = [i for i, ln in enumerate(lines) if ln.get("label") and (ln.get("text") or "").strip()]
    if not labels:
        return _reading_order(lines, W, H, roles, rules, gutter)
    keep = [ln if not ln.get("label") else {**ln, "text": ""} for ln in lines]
    order, cols = _reading_order(keep, W, H, roles, rules, gutter)
    return order + sorted(labels, key=lambda i: (_box(lines[i])[1], _box(lines[i])[0])), cols


def _reading_order(
    lines: list[dict], W: float, H: float, roles: dict[int, str], rules: list | None = None, gutter: float | None = None
) -> tuple[list[int], int]:
    """Order lines top-to-bottom, splitting the page into a header band, column
    sections and a footer band. Two columns are recognised when a vertical gutter
    near the centre is crossed by no body line and both sides hold text."""
    idx = [i for i in range(len(lines)) if lines[i].get("text", "").strip()]
    head = [i for i in idx if roles.get(i) in ("header", "page_number_top")]
    foot = [i for i in idx if roles.get(i) in ("footer", "page_number", "footnote")]
    body = [i for i in idx if i not in head and i not in foot]

    def top(i):
        return _box(lines[i])[1]

    if gutter and body:  # two dense columns (`ocrfix.columns`)
        body_order = column_order(lines, body, gutter)
        return sorted(head, key=lambda i: (top(i), _box(lines[i])[0])) + body_order + sorted(foot, key=top), 2

    # columns (two or more: step captions side by side, a sidebar beside the text), each read in turn (step captions side by side, a sidebar beside the text)
    hs = sorted(_box(lines[i])[3] for i in body if _box(lines[i])[3] > 0)
    if len(body) >= 6 and hs:
        blocks = column_blocks(
            [text_box(lines[i]) for i in body],
            hs[len(hs) // 2],
            texts=[lines[i].get("text") or "" for i in body],
            rules=list(rules or []) + rule_marks([lines[i] for i in body], hs[len(hs) // 2]),
        )
        if blocks:
            body_order = [i for blk in blocks for i in _rows_order(lines, [body[k] for k in blk])]
            return sorted(head, key=lambda i: (top(i), _box(lines[i])[0])) + body_order + sorted(foot, key=top), 2

    columns = 1
    if len(body) >= 10:
        best = None
        for frac in np.linspace(0.38, 0.62, 25):
            g = W * frac
            crossing = [i for i in body if _box(lines[i])[0] < g - 2 and _box(lines[i])[0] + _box(lines[i])[2] > g + 2]
            left = [i for i in body if _box(lines[i])[0] + _box(lines[i])[2] <= g + 2]
            right = [i for i in body if _box(lines[i])[0] >= g - 2]
            if len(left) >= 5 and len(right) >= 5 and len(crossing) <= max(1, len(body) // 12):
                score = min(len(left), len(right)) - 3 * len(crossing)
                if best is None or score > best[0]:
                    best = (score, g)
        if best:
            columns = 2
            g = best[1]
            spanning = sorted(
                [i for i in body if _box(lines[i])[0] < g - 2 and _box(lines[i])[0] + _box(lines[i])[2] > g + 2],
                key=top,
            )
            # Sections are delimited by spanning lines (titles across both columns).
            order: list[int] = []
            cuts = [-1e9] + [top(i) for i in spanning] + [1e9]
            for k in range(len(cuts) - 1):
                lo, hi = cuts[k], cuts[k + 1]
                if k > 0:
                    order.append(spanning[k - 1])
                sec = [i for i in body if i not in spanning and lo < top(i) <= hi + 0.01]
                lcol = sorted([i for i in sec if _box(lines[i])[0] + _box(lines[i])[2] / 2 < g], key=top)
                rcol = sorted([i for i in sec if _box(lines[i])[0] + _box(lines[i])[2] / 2 >= g], key=top)
                order += lcol + rcol
            return sorted(head, key=lambda i: (top(i), _box(lines[i])[0])) + order + sorted(foot, key=top), columns

    def key(i):
        x, y, w, h = _box(lines[i])
        return (round(y / max(h, 1) / 0.6), x)  # same visual row -> left to right

    body_sorted = sorted(body, key=lambda i: (top(i), _box(lines[i])[0]))
    # merge lines on the same visual row (overlapping vertically) left-to-right
    rows: list[list[int]] = []
    for i in body_sorted:
        x, y, w, h = _box(lines[i])
        if rows:
            rx, ry, rw, rh = _box(lines[rows[-1][0]])
            if abs((y + h / 2) - (ry + rh / 2)) < min(h, rh) * 0.4:
                rows[-1].append(i)
                continue
        rows.append([i])
    body_order = [i for r in rows for i in sorted(r, key=lambda j: _box(lines[j])[0])]
    return sorted(head, key=lambda i: (top(i), _box(lines[i])[0])) + body_order + sorted(foot, key=top), columns


def classify_roles(lines: list[dict], W: float, H: float) -> tuple[dict[int, str], str | None, list[int]]:
    roles, printed, headings, _ = classify_roles_ex(lines, W, H)
    return roles, printed, headings


def classify_roles_ex(lines: list[dict], W: float, H: float):
    """Roles plus printed-page candidates [(label, priority)]: 2 = a margin line that is only a
    number, 1 = a number at the start/end of a short margin line (running head)."""
    roles: dict[int, str] = {}
    printed: str | None = None
    cands: list[tuple[str, int]] = []
    heights = [_box(ln)[3] for ln in lines if ln.get("text", "").strip()]
    body_h = statistics.median(heights) if heights else 0
    headings: list[int] = []
    # Margin bands are judged two ways: against the image (full-bleed screenshots and PDF
    # pages) and against the text block plus a clear gap (photos, where the page does not
    # fill the frame).
    live = [i for i, ln in enumerate(lines) if ln.get("text", "").strip()]
    by_top = sorted(live, key=lambda i: _box(lines[i])[1])
    top_ids, bottom_ids = set(), set()
    if len(by_top) >= 6 and body_h:
        y0 = _box(lines[by_top[0]])[1]
        y1 = max(_box(lines[i])[1] + _box(lines[i])[3] for i in live)
        span = max(1.0, y1 - y0)
        tops = [_box(lines[i])[1] for i in by_top]
        steps = [b - a for a, b in zip(tops, tops[1:], strict=False) if b - a > body_h * 0.5]
        pitch = statistics.median(steps) if steps else body_h * 1.5
        first, second = (
            by_top[0],
            next((j for j in by_top[1:] if _box(lines[j])[1] > _box(lines[by_top[0]])[1] + body_h * 0.5), None),
        )
        if (
            second is not None
            and _box(lines[first])[1] < y0 + 0.08 * span
            and _box(lines[second])[1] - (_box(lines[first])[1] + _box(lines[first])[3]) > 1.3 * pitch
        ):
            top_ids = {i for i in live if abs(_box(lines[i])[1] - _box(lines[first])[1]) < body_h * 0.6}
        last = max(live, key=lambda i: _box(lines[i])[1])
        prev = max(
            (j for j in live if _box(lines[j])[1] < _box(lines[last])[1] - body_h * 0.5),
            default=None,
            key=lambda j: _box(lines[j])[1],
        )
        if (
            prev is not None
            and _box(lines[last])[1] > y1 - 0.08 * span
            and _box(lines[last])[1] - (_box(lines[prev])[1] + _box(lines[prev])[3]) > 1.3 * pitch
        ):
            bottom_ids = {i for i in live if abs(_box(lines[i])[1] - _box(lines[last])[1]) < body_h * 0.6}
    for i, ln in enumerate(lines):
        t = ln.get("text", "").strip()
        if not t:
            continue
        toks = t.split()
        if toks:
            toks[0], toks[-1] = fix_digits(toks[0]), fix_digits(toks[-1])
            t = " ".join(toks)
        x, y, w, h = _box(ln)
        in_top = y + h < H * 0.085 or i in top_ids
        in_bottom = y > H * 0.905 or i in bottom_ids
        short = len(t) <= 70
        if (in_top or in_bottom) and short and (NUM_RE.match(t) or roman_to_int(t)):
            roles[i] = "page_number" if in_bottom else "page_number_top"
            cands.append((t, 2, ("bottom" if in_bottom else "top") + "-alone"))
        elif in_top and short:
            roles[i] = "header"
            m = HEAD_NUM_RE.match(t)
            if m:
                cands.append((m.group(1) or m.group(2), 1, "top-head-" + ("start" if m.group(1) else "end")))
        elif in_bottom and short and h <= body_h * 1.1:
            roles[i] = "footer"
            m = HEAD_NUM_RE.match(t)
            if m and (m.group(1) or m.group(2)):
                cands.append((m.group(1) or m.group(2), 1, "bottom-foot-" + ("start" if m.group(1) else "end")))
        elif body_h and h >= body_h * 1.45 and len(t) < 90:
            roles[i] = "heading"
            headings.append(i)
        else:
            roles[i] = "body"
    # Footnotes: small lines in the lower part, starting with a marker.
    if body_h:
        for i, ln in enumerate(lines):
            if roles.get(i) == "body":
                x, y, w, h = _box(ln)
                t = ln["text"].strip()
                if y > H * 0.70 and h < body_h * 0.82 and re.match(r"^(\d{1,3}|[*†‡§])\s*\S", t):
                    roles[i] = "footnote"
    cands.sort(key=lambda c: -c[1])
    printed = cands[0][0] if cands else None
    return roles, printed, headings, cands


def settle_scan_roles(lines: list[dict], roles: dict[int, str], headings: list[int]) -> None:
    """Give a scan's running text back the role it lost (changes `roles` and `headings` in place).

    * A landscape page's columns end close to the paper's edge, where a page's foot stands. A line there that goes
      on from the line above it, at the same left edge and the same spacing, is the column's last line.
    * OCR sometimes returns a box much taller than its line, which alone reads as a heading. Letters no wider than
      the text's, in a line that a sentence runs into or on from, are text: a heading's are wider too.
    """
    live = [i for i, ln in enumerate(lines) if ln.get("text", "").strip()]
    text = [i for i in live if len(lines[i]["text"].strip()) >= 20]
    if len(text) < 4:
        return
    body_h = statistics.median(_box(lines[i])[3] for i in text)
    letter_w = statistics.median(_letter_width(lines[i]) for i in text)

    def next_line(i, down):
        """The line right under (or over) this one in its column, or None."""
        x, y, w, h = _box(lines[i])
        mid, best = y + h / 2, None
        for j in live:
            x2, y2, w2, h2 = _box(lines[j])
            step = (y2 + h2 / 2 - mid) * (1 if down else -1)
            if j == i or not 0.6 * body_h < step < 2 * body_h or abs(x2 - x) > 1.5 * body_h:
                continue
            if best is None or step < best[0]:
                best = (step, j)
        return best[1] if best else None

    def runs_on(i, down):
        """True when a sentence runs over between this line and the line of text next to it."""
        j = next_line(i, down)
        if j is None or roles.get(j) != "body":
            return False
        first, second = (i, j) if down else (j, i)
        return lines[second]["text"].strip()[:1].islower() and lines[first]["text"].strip()[-1:] not in ".!?:"

    for i in live:
        if roles.get(i) == "footer":
            above, t = next_line(i, False), lines[i]["text"].strip()
            if (
                above is not None
                and roles.get(above) == "body"
                and abs(_box(lines[i])[0] - _box(lines[above])[0]) < 0.5 * body_h
                and _letter_width(lines[above]) < 1.25 * letter_w
                and (t[:1].islower() or len(t) >= 20)
            ):
                roles[i] = "body"
    for i in list(headings):
        t = lines[i]["text"].strip()
        if _letter_width(lines[i]) < 1.25 * letter_w and len(t) >= 8 and (runs_on(i, True) or runs_on(i, False)):
            roles[i] = "body"
            headings.remove(i)


def _settle_roles(ocr: dict, roles: dict[int, str], headings: list[int], scan: bool) -> None:
    lines = ocr.get("lines", [])
    if scan:  # a reader app's screens have no paper edge, and their own rules
        settle_scan_roles(lines, roles, headings)
    if ocr.get("gutter"):
        # the first and last lines of two dense columns stand where a page's head and foot do
        for i in column_lines(lines, ocr["gutter"]):
            if roles.get(i) in ("header", "footer"):
                roles[i] = "body"
        for i, above in caption_tails(lines, ocr["gutter"]).items():
            if roles.get(i) == "footer" and roles.get(above) not in ("header", "footer"):
                roles[i] = "body"


def _letter_width(ln: dict) -> float:
    return _box(ln)[2] / max(1, len(ln["text"].strip()))


def _looks_like_picture(arr: np.ndarray) -> bool:
    """True for a page whose ink is a picture (a drawing, a photo), False for text OCR failed to read.
    Lines of type are bands of ink a line high separated by white gaps; a picture has at least one
    unbroken band of ink several lines tall, and little ink outside it."""
    ink = (arr < 160).mean(axis=1) > 0.004
    rows = np.where(ink)[0]
    if not len(rows):
        return False
    heights, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 2:
            heights.append(prev - start + 1)
            start = r
        prev = r
    heights.append(prev - start + 1)
    tallest = max(heights)
    # a tall unbroken band, and not much else: lines of unreadable text beside a picture stay a review item
    return tallest > 0.06 * arr.shape[0] and sum(heights) - tallest < 0.5 * tallest


def dominant_folio_class(pas) -> str | None:
    """Where this book prints its page numbers (e.g. 'top-head-end'), by weighted vote."""
    votes: dict[str, int] = {}
    for pa in pas:
        for c in pa.printed_candidates:
            if len(c) >= 3 and c[0].isdigit():
                votes[c[2]] = votes.get(c[2], 0) + c[1]
    if not votes:
        return None
    best = max(votes, key=votes.get)
    return best if votes[best] >= 4 else None


def filter_to_folio_class(pas) -> None:
    """Keep each page's candidates from the book's folio position when it has one there, so
    footnote numerals or list numbers elsewhere in the margins do not compete."""
    cls = dominant_folio_class(pas)
    if not cls:
        return
    for pa in pas:
        same = [c for c in pa.printed_candidates if len(c) < 3 or c[2] == cls or c[1] >= 5]
        if same:
            pa.printed_candidates = same
            pa.printed = same[0][0]
            n = same[0][0]
            if n.isdigit():
                pa.printed_num, pa.printed_kind = int(n), "arabic"


def analyze_page(
    page: int,
    ocr: dict,
    image: Path | None = None,
    crop=None,
    low_line: float = 0.5,
    low_page: float = 0.8,
    scan: bool = False,
) -> PageAnalysis:
    lines = ocr.get("lines", [])
    W, H = float(ocr.get("width", 1)), float(ocr.get("height", 1))
    roles, printed, headings, cands = classify_roles_ex(lines, W, H)
    _settle_roles(ocr, roles, headings, scan)
    order, columns = reading_order(lines, W, H, roles, [r["x"] for r in ocr.get("rules", [])], ocr.get("gutter"))
    confs = [float(ln.get("confidence", 1.0)) for ln in lines if ln.get("text", "").strip()]
    chars = sum(len(ln.get("text", "")) for ln in lines)
    mean_conf = float(np.mean(confs)) if confs else 0.0
    low = [i for i, ln in enumerate(lines) if ln.get("text", "").strip() and float(ln.get("confidence", 1)) < low_line]
    pnum, pkind = None, None
    if printed:
        if printed.isdigit():
            pnum, pkind = int(printed), "arabic"
        elif roman_to_int(printed):
            pnum, pkind = roman_to_int(printed), "roman"
    pa = PageAnalysis(
        page,
        W,
        H,
        order,
        roles,
        printed,
        pnum,
        pkind,
        columns,
        round(mean_conf, 4),
        low,
        chars,
        heading_lines=headings,
        printed_candidates=cands,
    )
    if columns == 2:
        pa.flag("multi_column", "info", "two-column layout detected; reading order is left column then right")
    if ocr.get("read_across") and (columns == 1 or ocr.get("gutter") or ocr.get("box_unread")):
        pa.flag(
            "columns_read_across", "review", "looks like two columns read straight across: check the order of the text"
        )
    if confs and mean_conf < low_page:
        pa.flag("low_confidence_page", "review", f"mean OCR confidence {mean_conf:.2f}")
    if low:
        pa.flag(
            "low_confidence_lines",
            "review" if len(low) > 2 else "warn",
            f"{len(low)} line(s) below {low_line}",
            lines=low[:50],
        )
    texts = [lines[i]["text"] for i in order]
    # Duplicated lines within the page (OCR doubling or overlapping capture)
    seen: dict[str, int] = {}
    for i in order:
        k = norm_letters(lines[i]["text"])
        if len(k) >= 25:
            if k in seen:
                pa.flag("duplicated_line", "warn", f"line repeated on the page: {lines[i]['text'][:60]!r}")
            seen[k] = i
    joined = " ".join(texts)
    if any(c in MATH_CHARS for c in joined) or re.search(r"\b[a-zA-Z]\s*[=<>]\s*[-\d(a-zA-Z]", joined):
        pa.flag("math_suspect", "review", "mathematical notation: verify against the page image")
    if _table_suspect(lines, W):
        pa.flag("table_suspect", "review", "table-like alignment: meaning depends on layout; verify against the image")
    if image is not None:
        try:
            arr = imaging.load_gray(image, crop)
            # Photos: measure ink inside the page, not on the surface around it.
            px0, py0, px1, py1 = imaging.page_region(arr)
            st = imaging.stats(arr[py0:py1, px0:px1])
            text_ink_expected = chars > 0
            if not text_ink_expected and st.ink_fraction > 0.01:
                if ocr.get("picture_page") or ocr.get("figure_lines") or _looks_like_picture(arr[py0:py1, px0:px1]):
                    # a drawing or photo: one solid block of ink, not the stripes of lines of type
                    pa.flag("picture_page", "info", f"page is a picture (ink {st.ink_fraction:.3f}, no text)")
                else:
                    pa.flag("ink_without_text", "review", f"page has ink ({st.ink_fraction:.3f}) but no OCR text")
            elif chars < 40 and st.ink_fraction > 0.03 and not ocr.get("picture_page"):
                # (a page that is a picture, such as a worksheet stored as an image, has little text by design)
                pa.flag("near_empty_ocr", "review", f"only {chars} characters recognised on an inked page")
            masked = arr.copy()
            if (px0, py0, px1, py1) != (0, 0, arr.shape[1], arr.shape[0]):
                bgv = int(np.median(arr[py0:py1, px0:px1]))
                masked[:py0, :] = bgv
                masked[py1:, :] = bgv
                masked[:, :px0] = bgv
                masked[:, px1:] = bgv
            figs = find_figures(masked, lines, W, H)
            picture = bool(ocr.get("picture_page"))
            if picture and figs:
                # a page that is one picture (a cover, an image title page, an advertisement): one figure
                x0 = min(f["bbox"][0] for f in figs)
                y0 = min(f["bbox"][1] for f in figs)
                x1 = max(f["bbox"][0] + f["bbox"][2] for f in figs)
                y1 = max(f["bbox"][1] + f["bbox"][3] for f in figs)
                figs = [
                    {
                        "bbox": [x0, y0, round(x1 - x0, 1), round(y1 - y0, 1)],
                        "area_frac": round((x1 - x0) * (y1 - y0) / (W * H), 4),
                    }
                ]
            if picture and not any(f["kind"] == "picture_page" for f in pa.flags):
                pa.flag("picture_page", "info", "page is a picture (its words are part of the image)")
            if (
                chars < 40
                and figs
                and not picture
                and not any(f["kind"] in ("ink_without_text", "near_empty_ocr", "picture_page") for f in pa.flags)
            ):
                # OCR found (almost) nothing: the "graphic" may just be unreadable text.
                pa.flag(
                    "ink_without_text" if chars == 0 else "near_empty_ocr",
                    "review",
                    f"OCR recognised {chars} characters but the page carries ink in {len(figs)} region(s)",
                    regions=[f["bbox"] for f in figs],
                )
            pa.figures = figs
            _flag_figures(pa)
            if st.blank and chars == 0:
                pa.flag("blank_page", "info", "blank page")
        except imaging.ImageInvalid as e:
            pa.flag("image_unreadable", "error", str(e))
    return pa


def _captions_only(lines: list, figures: list) -> bool:
    """Every text line on the page sits against a picture (just above, below or beside it, within a line
    and a half): a photo with its caption ("Coach Pat Doe, 2013." under his portrait)."""
    boxes = [f["bbox"] for f in figures if f.get("bbox")]
    ls = [ln for ln in lines if ln.get("box") and (ln.get("text") or "").strip()]
    if not boxes or not ls or len(ls) > 3:
        return False

    def against(lb, fb):
        x, y, w, h = lb
        fx, fy, fw, fh = fb
        gap = 1.5 * h
        over_x = min(x + w, fx + fw) - max(x, fx) > 0
        over_y = min(y + h, fy + fh) - max(y, fy) > 0
        return (over_x and (fy - gap <= y + h <= fy + 1 or fy + fh - 1 <= y <= fy + fh + gap)) or (
            over_y and (fx - gap <= x + w <= fx + 1 or fx + fw - 1 <= x <= fx + fw + gap)
        )

    return all(any(against(ln["box"], fb) for fb in boxes) for ln in ls)


def calm_display_pages(results: list, pictures: dict[int, list] | None = None) -> int:
    """A page with only a few words is not a reading problem when those words are display type: the cover,
    a title page, a part or chapter opener ("PART ONE" / "THE FIRST HARVEST"). Its near_empty_ocr
    flag becomes display_page (info) when the cover is the book's first page, or when the page's largest
    searchable line is at least 1.8 times the book's usual line height. A page whose few words are body-size
    (a table kept as a picture, text lost to OCR) keeps its flag. Returns the number calmed.
    `pictures`: {page: the pictures a PDF draws there, as boxes (x0, y0, x1, y1) in shares of the page}, when the
    source says where its images are. A picture found in the page's render can be a small part of a dark
    full-bleed photograph; the PDF's own boxes are exact, and a page calmed by them as a picture and its caption
    has them as its figures."""
    hs = sorted(
        ln["box"][3]
        for o, _ in results
        for ln in o.get("lines", [])
        if ln.get("box") and ln["box"][2] >= 0.4 * float(o.get("width") or 1)
    )
    if len(hs) < 50:
        return 0
    med = hs[len(hs) // 2]
    n = 0
    for o, pa in results:
        if not any(f["kind"] == "near_empty_ocr" for f in pa.flags):
            continue
        big = max((ln["box"][3] for ln in o.get("lines", []) if ln.get("box")), default=0)
        pic = sum(f.get("area_frac", 0) for f in (pa.figures or []))
        drawn = (pictures or {}).get(pa.page) or []
        drawn_share = sum((b[2] - b[0]) * (b[3] - b[1]) for b in drawn)
        if big < 1.8 * med and pa.page != 1 and pic < 0.35 <= drawn_share:
            pic = drawn_share
            _figures_from(pa, drawn)
        why = (
            "the cover"
            if pa.page == 1
            else f"display type ({big / med:.1f}x the usual line)"
            if big >= 1.8 * med
            else f"a picture ({pic:.0%} of the page) and its caption"
            if pic >= 0.35
            else f"a picture ({pic:.0%} of the page) and the caption beside it"
            if pic >= 0.1 and _captions_only(o.get("lines", []), pa.figures or [])
            else None
        )
        if not why:
            continue
        pa.flags = [f for f in pa.flags if f["kind"] != "near_empty_ocr"]
        pa.flag("display_page", "info", f"few words, all {why}")
        n += 1
    return n


def _flag_figures(pa: PageAnalysis) -> None:
    """A `figure` flag for each of the page's figures (in place of any it had)."""
    pa.flags = [f for f in pa.flags if f["kind"] != "figure"]
    for f in pa.figures:
        pa.flag(
            "figure",
            "review",
            f"non-text graphic {f['area_frac']:.0%} of page: needs image-based description",
            bbox=f["bbox"],
        )


def _figures_from(pa: PageAnalysis, boxes: list) -> None:
    """The page's figures (and their `figure` flags) are the given pictures (shares of the page)."""
    w, h = pa.width, pa.height
    pa.figures = [
        {
            "bbox": [round(x0 * w, 1), round(y0 * h, 1), round((x1 - x0) * w, 1), round((y1 - y0) * h, 1)],
            "area_frac": round((x1 - x0) * (y1 - y0), 4),
        }
        for x0, y0, x1, y1 in boxes
    ]
    _flag_figures(pa)


def _table_suspect(lines: list[dict], W: float) -> bool:
    """Many short lines whose left edges cluster into >= 3 columns across rows."""
    short = [ln for ln in lines if 0 < len(ln.get("text", "").strip()) <= 25]
    if len(short) < 9:
        return False
    xs = sorted(round(_box(ln)[0] / (W / 40)) for ln in short)
    clusters = {}
    for x in xs:
        clusters[x] = clusters.get(x, 0) + 1
    strong = [c for c, n in clusters.items() if n >= 3]
    rows = {}
    for ln in short:
        y = round(_box(ln)[1] / max(_box(ln)[3], 1))
        rows[y] = rows.get(y, 0) + 1
    multi_rows = sum(1 for v in rows.values() if v >= 3)
    return len(strong) >= 3 and multi_rows >= 3


def find_figures(arr: np.ndarray, lines: list[dict], W: float, H: float, min_frac: float = 0.025) -> list[dict]:
    """Ink regions not explained by OCR text boxes (diagrams, charts, photos)."""
    h, w = arr.shape
    sx, sy = w / max(W, 1), h / max(H, 1)
    bg = float(np.median(arr))
    ink = (bg - arr.astype(np.int16)) > 50 if bg > 100 else (arr.astype(np.int16) - bg) > 50
    mask = ink.copy()
    for ln in lines:
        x, y, bw, bh = _box(ln)
        x0, y0 = max(0, int((x - bh * 0.3) * sx)), max(0, int((y - bh * 0.3) * sy))
        x1, y1 = min(w, int((x + bw + bh * 0.3) * sx)), min(h, int((y + bh * 1.3) * sy))
        mask[y0:y1, x0:x1] = False
    cell = max(4, min(w, h) // 120)
    gh, gw = h // cell, w // cell
    if gh < 2 or gw < 2:
        return []
    grid = mask[: gh * cell, : gw * cell].reshape(gh, cell, gw, cell).mean(axis=(1, 3)) > 0.02
    # Dilate one cell so strokes of a diagram join into one region.
    g = grid.copy()
    g[1:, :] |= grid[:-1, :]
    g[:-1, :] |= grid[1:, :]
    g[:, 1:] |= grid[:, :-1]
    g[:, :-1] |= grid[:, 1:]
    seen = np.zeros_like(g)
    figs = []
    for y0 in range(gh):
        for x0 in range(gw):
            if not g[y0, x0] or seen[y0, x0]:
                continue
            stack = [(y0, x0)]
            seen[y0, x0] = True
            cells = []
            while stack:
                cy, cx = stack.pop()
                cells.append((cy, cx))
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if 0 <= ny < gh and 0 <= nx < gw and g[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            ys = [c[0] for c in cells]
            xs = [c[1] for c in cells]
            bw_c, bh_c = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            area = bw_c * bh_c / (gw * gh)
            if area >= min_frac and bw_c >= 6 and bh_c >= 4:
                # a shaded panel behind text (a quote box, a grey band) is one flat grey, not a picture
                ry0, ry1 = min(ys) * cell, (max(ys) + 1) * cell
                rx0, rx1 = min(xs) * cell, (max(xs) + 1) * cell
                sub = mask[ry0:ry1, rx0:rx1]
                vals = arr[ry0:ry1, rx0:rx1][sub]
                if (
                    vals.size
                    and sub.mean() >= 0.5
                    and 60 < np.median(vals) < 245
                    and np.mean(np.abs(vals.astype(np.int16) - int(np.median(vals))) <= 12) >= 0.85
                ):
                    continue  # mid grey, filling most of its area, all one tone: a panel, not a drawing
                ys_i, xs_i = np.nonzero(sub)
                if len(ys_i):
                    e = 2 * cell
                    hh, ww = sub.shape
                    on_edge = ((ys_i < e) | (ys_i >= hh - e) | (xs_i < e) | (xs_i >= ww - e)).mean()
                    if on_edge >= 0.85:
                        continue  # only a frame around text (a bordered quote or sidebar box), nothing drawn inside
                figs.append(
                    {
                        "bbox": [
                            round(min(xs) * cell / sx, 1),
                            round(min(ys) * cell / sy, 1),
                            round(bw_c * cell / sx, 1),
                            round(bh_c * cell / sy, 1),
                        ],
                        "area_frac": round(area, 4),
                    }
                )
    return figs


# ---------------------------------------------------------------- book level


def page_text_key(ocr: dict, pa: PageAnalysis) -> str:
    body = [ocr["lines"][i]["text"] for i in pa.order if pa.roles.get(i) in ("body", "heading", "footnote")]
    return norm_letters(" ".join(body))


def shingles(s: str, k: int = 24) -> set[str]:
    return {s[i : i + k] for i in range(0, max(0, len(s) - k + 1), 6)}


def resolve_printed(pas: list[PageAnalysis], reach: int = 3) -> None:
    """Choose each page's printed number from its candidates by local support.

    A candidate n on page i is supported by a nearby page j (|i-j| <= reach) that
    has a candidate m with m - n == j - i, i.e. the two pages agree they are a
    consecutive run. The best-supported candidate wins. Unsupported candidates are
    accepted only if they are the PDF's own page label. Runs on both
    sides of a missing page keep their numbers, so the gap stays visible; a
    numbered note or a year in a running head lacks support and is dropped."""

    def parse(t: str):
        if t.isdigit():
            return int(t), "arabic"
        r = roman_to_int(t)
        return (r, "roman") if r else (None, None)

    cands = []
    for pa in pas:
        cs = []
        for c in pa.printed_candidates:
            t, prio = c[0], c[1]
            n, kind = parse(t)
            if n is not None:
                cs.append((n, kind, prio, t))
        cands.append(cs)
    for i, pa in enumerate(pas):
        best, best_score = None, -1.0
        for n, kind, prio, t in cands[i]:
            support = 0
            for j in range(max(0, i - reach), min(len(pas), i + reach + 1)):
                if j == i:
                    continue
                d = pas[j].page - pa.page
                support += max((p2 for m, k2, p2, _ in cands[j] if k2 == kind and m - n == d), default=0)
            # An unsupported number is kept only when it is the PDF's own page label: a lone
            # margin number (a footnote, a list numeral) must not create a gap.
            ok = support >= 1 or prio >= 5
            score = support + prio * 0.1
            if ok and score > best_score:
                best, best_score = (n, kind, t), score
        if best:
            pa.printed_num, pa.printed_kind, pa.printed = best
        else:
            pa.printed_num = pa.printed = pa.printed_kind = None
    _drop_off_run(pas, cands)


def _drop_off_run(pas: list[PageAnalysis], cands: list, reach: int = 12) -> None:
    """A short run of numbers that disagrees with the pages around it on both sides is not the page
    number: figure pages that each carry one figure ("Figure 62" ... "Figure 65" three pages on) back
    each other up as a run. Such a page takes a candidate that agrees with the run around it, or none.
    A real missing page moves the numbers on one side only, so the gap it leaves stays visible."""
    offs = [
        (pa.page - pa.printed_num) if pa.printed_kind == "arabic" and pa.printed_num is not None else None for pa in pas
    ]
    for i, pa in enumerate(pas):
        if offs[i] is None:
            continue
        before = [offs[j] for j in range(max(0, i - reach), i) if offs[j] is not None]
        after = [offs[j] for j in range(i + 1, min(len(pas), i + reach + 1)) if offs[j] is not None]
        for o in set(before) & set(after):
            if o == offs[i]:
                continue
            main = before.count(o) + after.count(o)
            mine = before.count(offs[i]) + after.count(offs[i]) + 1
            if before.count(o) >= 2 and after.count(o) >= 2 and main >= 2 * mine + 2:
                fit = [c for c in cands[i] if c[1] == "arabic" and pa.page - c[0] == o]
                if fit:
                    n, kind, _, t = fit[0]
                    pa.printed_num, pa.printed_kind, pa.printed = n, kind, t
                else:
                    pa.printed_num = pa.printed = pa.printed_kind = None
                break


CONFUSABLE_SWAPS = [("f", "j"), ("j", "f"), ("t", "f"), ("f", "t"), ("l", "i"), ("i", "l"), ("t", "i"), ("i", "t")]


def flag_suspect_words(pages: list[tuple[dict, PageAnalysis]]) -> None:  # noqa: C901
    """Flag (never fix) two OCR failure modes measured in the live pilot, using macOS's spell
    checker (is this an English word?) and the book's own vocabulary as evidence:
    * possible_misread: an unknown word that becomes a known word by swapping one italic
      look-alike letter (f/j, t/f, l/i, t/i) — "fiscal" read as "jiscal" -> flag "fiscal";
      also a lone "t" (t've, t'm …) where "I" belongs. Pieces of words hyphenated across a
      line break are skipped.
    * possible_dropcap: a paragraph after a gap that opens with a capitalised fragment that is
      not a word but becomes one with a letter in front ("NCE" -> "ONCE", "HOMAS" -> "THOMAS").
    The page reviewer settles each from the page image."""
    from . import native

    vocab: dict[str, int] = {}
    for o, _ in pages:
        for ln in o.get("lines", []):
            for w in re.findall(r"[A-Za-z]+", ln.get("text", "")):
                vocab[w.lower()] = vocab.get(w.lower(), 0) + 1
    letters = "abcdefghijklmnopqrstuvwxyz"
    # collect candidates first, then ask the spell checker once
    cand_words, cand_frags, sites = set(), set(), []
    for o, pa in pages:
        lines = o.get("lines", [])
        prev_bottom, prev_hyphen = None, False
        for i in pa.order:
            if pa.roles.get(i) not in ("body", "footnote", "heading"):
                continue
            ln = lines[i]
            text = ln.get("text", "")
            x, y, w_, h = _box(ln)
            gap_before = prev_bottom is None or (y - prev_bottom) > 1.5 * h
            prev_bottom = y + h
            starts_after_hyphen = prev_hyphen
            prev_hyphen = text.rstrip().endswith("-")
            if "http" in text or "www." in text:
                continue
            toks = list(re.finditer(r"[A-Za-z]+", text))
            words = []
            for k, m in enumerate(toks):
                if k == 0 and starts_after_hyphen:
                    continue
                if text[m.end() :].strip() == "-":
                    continue
                if len(m.group(0)) >= 4:
                    words.append(m.group(0))
            cand_words.update(words)
            fm = re.match(r"^([A-Z]{1,9})(?=[\s,])", text)
            frag = (
                fm.group(1)
                if (fm and gap_before and len(text) > 20 and not ROMAN_RE.match(fm.group(1).lower()))
                else None
            )
            if frag:
                cand_frags.add(frag)
            sites.append((pa, i, text, words, frag))
    swaps, frag_opts = set(), set()
    # Spell checkers accept any ALL-CAPS word, so fragments are checked in lower case.
    unknown = native.spell_unknown(sorted(cand_words | {f.lower() for f in cand_frags}))
    unknown |= {f for f in cand_frags if f.lower() in unknown}
    for w in cand_words & unknown:
        lw = w.lower()
        for a, b in CONFUSABLE_SWAPS:
            swaps.update(lw[:k] + b + lw[k + 1 :] for k, ch in enumerate(lw) if ch == a)
    for f in cand_frags:
        if f in unknown or len(f) == 1:
            frag_opts.update(c + f.lower() for c in letters)
    pool = swaps | frag_opts
    unknown_swaps = native.spell_unknown(sorted(pool | {w.capitalize() for w in pool}))

    def known(w):
        return w not in unknown_swaps or w.capitalize() not in unknown_swaps  # "chris" -> "Chris"

    for pa, i, text, words, frag in sites:
        for w in words:
            if w not in unknown:
                continue
            lw = w.lower()
            good = []
            for a, b in CONFUSABLE_SWAPS:
                good += [lw[:k] + b + lw[k + 1 :] for k, ch in enumerate(lw) if ch == a]
            good = [g for g in good if known(g) and g in swaps]
            if good:
                best = max(good, key=lambda g: vocab.get(g, 0))
                pa.flag(
                    "possible_misread",
                    "warn",
                    f"'{w}' is not a word; maybe '{best}' (italic look-alike)",
                    lines=[i],
                    word=w,
                    suggestion=best,
                )
        if re.search(r"(?:^|\s)t(?:'(?:ve|m|d|ll))?(?=\s|$)", text):
            pa.flag("possible_misread", "warn", "a lone 't' where 'I' is expected", lines=[i], word="t", suggestion="I")
        if frag and (frag in unknown or len(frag) == 1) and frag.lower() not in ("a", "i"):
            opts = [c + frag.lower() for c in letters if known(c + frag.lower()) and (c + frag.lower()) in frag_opts]
            opts = [o_ for o_ in opts if vocab.get(o_, 0) >= 1] or opts
            if opts:
                best = max(opts, key=lambda o_: vocab.get(o_, 0))
                pa.flag(
                    "possible_dropcap",
                    "warn",
                    f"paragraph starts '{frag}': a large first letter may be unread (e.g. '{best.upper()}')",
                    lines=[i],
                    word=frag,
                    suggestion=best.upper(),
                )


def pages_per_screen(arabic: list[tuple[int, int]]) -> int:
    """2 when most adjacent images advance the printed number by exactly 2 (a two-page spread per screen), else 1."""
    steps = [
        (n2 - n1) / (p2 - p1) for (p1, n1), (p2, n2) in zip(arabic, arabic[1:], strict=False) if p2 > p1 and n2 > n1
    ]
    return 2 if steps and sum(1 for s in steps if s == 2) > 0.6 * len(steps) else 1


def facing_pages(pas: list[PageAnalysis]) -> list[int]:
    """The landscape images that show two facing pages of a book: two page numbers that follow each other, both at the
    head or both at the foot. Asks for two such images; numbers that only happen to follow each other are rarer."""
    out = []
    for pa in pas:
        at: dict[str, set[int]] = {}
        for label, _, place in (c for c in pa.printed_candidates if len(c) > 2 and c[0].isdigit()):
            at.setdefault(place.split("-")[0], set()).add(int(label))
        if pa.width > pa.height and any(n + 1 in ns for ns in at.values() for n in ns):
            out.append(pa.page)
    return out if len(out) >= 2 else []


_LABEL_WORD = re.compile(r"^(chapter|part|section|book|lesson|step|day|week|rule|unit|act|scene)$")


def _edge_rows(ocr: dict, top: bool, depth: int) -> list[list[int]]:
    """The first (or last) `depth` rows of a page: each the indexes of the lines that stand side by side."""
    lines = ocr.get("lines", [])
    live = [i for i, ln in enumerate(lines) if ln.get("text", "").strip()]
    if len(live) < 6:
        return []
    h = statistics.median(_box(lines[i])[3] for i in live)

    def mid(i):
        return _box(lines[i])[1] + _box(lines[i])[3] / 2

    rows: list[list[int]] = []
    left = sorted(live, key=mid, reverse=not top)
    while left and len(rows) < depth:
        row = [i for i in left if i == left[0] or abs(mid(i) - mid(left[0])) < 0.6 * h]
        rows.append(sorted(row, key=lambda i: _box(lines[i])[0]))
        left = [i for i in left if i not in row]
    return rows


def _folio(t: str) -> str:
    """A margin number without what is set around it: "[ 199 ]", "- 45 -"."""
    return fix_digits(re.sub(r"^[\s\[({\u2013\u2014-]+|[\s\])}\u2013\u2014-]+$", "", t))


def _page_number(t: str) -> int | None:
    """A margin number, arabic or roman ("[ 199 ]", "xiv")."""
    t = _folio(t)
    return int(t) if NUM_RE.match(t) else roman_to_int(t) if len(t) > 1 and t.islower() else None


_COUNTING = re.compile(
    r"^(?:[ivxlcdm]+|\d\S*|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\w*|\w*teen(?:th)?"
    r"|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|first|second|third|\w+th)$"
)


# the stamp a library's scan carries on every page; no printed book says it at a page's edge
_STAMP = re.compile(r"^(?:\W*[A-Z]\w+){0,2}\W*(?:Digiti[sz]ed by|DIGITI[SZ]ED BY)\b")


def _same_head(a: list[str], b: list[str]) -> bool:
    """Whether two margin texts are one running head, allowing for OCR slips. What counts in them must be equal:
    "SONNET XII" and "SONNET XIII" are two titles."""
    if len("".join(a)) < 4:
        return False
    if "".join(a) == "".join(b):
        return True
    if len(a) != len(b) or any(
        x != y and (_COUNTING.match(x) or _COUNTING.match(y)) for x, y in zip(a, b, strict=True)
    ):
        return False
    return (
        SequenceMatcher(None, "".join(a), "".join(b)).ratio() >= 0.85
        and min(SequenceMatcher(None, x, y).ratio() for x, y in zip(a, b, strict=True)) >= 0.6
    )


def recover_margin_lines(pages: list[tuple[dict, PageAnalysis]], reach: int = 4) -> dict[tuple[int, int], str | None]:
    """Running heads and page numbers that one page alone can't tell from its text: in a scan the head often
    stands well below the paper's edge with an ordinary gap under it. The neighbouring pages settle it:
    * the same words (nearly: OCR varies), in type of the same size at the same height, are the edge row of two
      other pages within `reach`, and the row looks like a head (`furniture` below), or
    * the row is a scanner's stamp ("Digitized by ..."), or
    * the row has a number standing apart, two neighbours' numbers count on with it, and no better page number
      does on that page.
    Anything less stays in the text: a head left in is untidy, a title or a line of verse left out is lost.
    Such lines become header/footer/page number, and their numbers candidates for the printed page.
    Returns {(index in `pages`, line index): the role the page alone gave it}."""
    rows: dict[tuple[int, bool, int], dict] = {}
    for n, (ocr, _) in enumerate(pages):
        W, H = float(ocr.get("width", 1)), float(ocr.get("height", 1))
        live = [ln for ln in ocr.get("lines", []) if ln.get("text", "").strip()]
        lh = statistics.median(_box(ln)[3] for ln in live) if live else 0.0
        if lh <= 0:
            continue
        left, right = min(_box(ln)[0] for ln in live), max(_box(ln)[0] + _box(ln)[2] for ln in live)
        for top, depth in ((True, 1), (False, 2)):
            edge = _edge_rows(ocr, top, depth + 1)
            for d, row in enumerate(edge[:depth]):
                lines = [ocr["lines"][i] for i in row]
                texts = [ln["text"].strip() for ln in lines]
                y = _box(lines[0])[1] / H
                if len(" ".join(texts)) > 70 or (y > 0.2 if top else y < 0.7):
                    break  # a line of the text
                words = re.findall(r"\w+", " ".join(texts).lower())
                toks = re.sub(r"[\[\](){}]", " ", " ".join(texts)).split() or [""]
                nums = {w: v for w, t in (("start", toks[0]), ("end", toks[-1])) if (v := _page_number(t)) is not None}
                alone = any(_page_number(t) is not None for t in texts)
                x0, x1 = _box(lines[0])[0], _box(lines[-1])[0] + _box(lines[-1])[2]
                # "CHAPTER 2", "PART IV" and "Rule 3" open pages of their own: the number is part of the title
                title = len(words) == 2 and bool(
                    _LABEL_WORD.match(words[0]) or (nums and not alone and x1 - x0 < 0.35 * W)
                )
                # the words of the head: not its number, even one that OCR misread ("14+")
                main = [ln for ln in lines if len(word_chars(ln["text"])) > 3 and not re.match(r"\W*\d", ln["text"])]
                letters = [c for ln in main for c in ln["text"] if c.isalpha()]
                m0, m1 = (_box(main[0])[0], _box(main[0])[0] + _box(main[0])[2]) if main else (x0, x1)
                centred = abs((m0 + m1) / 2 - (left + right) / 2) < 0.08 * W and m0 - left > 0.04 * W
                gap = None
                if not top and d + 1 < len(edge):
                    above = max(_box(ocr["lines"][i])[1] + _box(ocr["lines"][i])[3] for i in edge[d + 1])
                    gap = _box(lines[0])[1] - above
                rows[n, top, d] = {
                    "row": row, "nums": {} if title else nums, "words": words, "alone": alone, "y": y,
                    "core": re.findall(r"\w+", re.sub(r"^\W*\d\S*\s|\s\S*\d\W*$", " ", " ".join(texts)).lower()),
                    "h": statistics.median(_box(ln)[3] for ln in lines) / lh,
                    # capitals or centred; a foot also stands clear of the text. A row of several pieces with no
                    # number among them is a table's column heads, or verse in columns
                    "furniture": len(main) == 1
                    and (centred or sum(c.isupper() for c in letters) > 0.6 * len(letters))
                    and (top or (gap or 0) > lh),
                }  # fmt: skip

    def near(n, top):
        return [(k[0], rows[k]) for m in range(n - reach, n + reach + 1) if m != n for k in by_page.get((m, top), ())]

    by_page: dict[tuple[int, bool], list] = {}
    for k in rows:
        by_page.setdefault(k[:2], []).append(k)
    # the numbers that count on with the pages, and how many pages of the book each such count holds for
    offsets: dict[tuple[int, bool, int], dict[str, int]] = {}
    votes: dict[tuple[bool, int], set[int]] = {}
    for (n, top, d), r in rows.items():
        page = pages[n][1].page
        offsets[n, top, d] = {
            where: v - page
            for where, v in r["nums"].items()
            if len({m for m, o in near(n, top) if v - page in {x - pages[m][1].page for x in o["nums"].values()}}) >= 2
        }
        for off in offsets[n, top, d].values():
            votes.setdefault((top, off), set()).add(n)
    for (n, top, d), r in rows.items():
        pa = pages[n][1]
        # numbered poems, letters or years count on too: the page number is the count that most pages keep, or
        # between equals the one the page itself showed to be in the margin
        shown = {c[0] for c in pa.printed_candidates}
        weight = {
            (t, o): (len(votes[t, o]), str(o + pa.page) in shown)
            for (m, t, _), os in offsets.items()
            if m == n
            for o in os.values()
        }
        r["counted"] = {
            where: o + pa.page
            for where, o in offsets[n, top, d].items()
            if all(weight[top, o] > w for (_, q), w in weight.items() if q != o)
        }
        for where in r["counted"]:
            r["words"] = r["words"][1:] if where == "start" else r["words"][:-1]
    found: dict[tuple[int, int], str | None] = {}
    for (n, top, _), r in rows.items():
        ocr, pa = pages[n]
        counted = r["counted"]
        alike = [
            (m, o) for m, o in near(n, top) if abs(o["y"] - r["y"]) < 0.04 and 0.7 < o["h"] / r["h"] < 1.4
        ]  # fmt: skip
        same = {m for m, o in alike if _same_head(r["words"], o["words"])}
        # a head whose page number OCR misread or lost, among heads that have theirs
        same_head = {m for m, o in alike if o["counted"] and _same_head(r["core"], o["core"])}
        # a longer phrase at the top of three pages near this one is a running head wherever it stands
        phrase = top and len(same) >= 3 and len(r["words"]) >= (3 if len(r["row"]) == 1 else 6) and len(r["row"]) <= 2
        looks = r["furniture"] or bool(counted) or phrase
        stamp = any(_STAMP.match(ocr["lines"][i]["text"]) for i in r["row"])
        is_head = stamp or len(same_head) >= 2 or len(same) >= 2 and looks
        if not is_head and not (r["alone"] and counted):
            continue
        for i in r["row"]:
            number = _page_number(ocr["lines"][i]["text"]) in counted.values()
            if not number and not is_head:
                continue  # text level with the page number
            found[n, i] = pa.roles.get(i)
            pa.roles[i] = ("page_number_top" if top else "page_number") if number else ("header" if top else "footer")
        pa.heading_lines = [i for i in pa.heading_lines if (n, i) not in found]
        have = {c[0] for c in pa.printed_candidates}
        for where, v in counted.items():
            if v > 0 and str(v) not in have:
                kind = "alone" if r["alone"] else ("head-" if top else "foot-") + where
                pa.printed_candidates.append((str(v), 2 if r["alone"] else 1, f"{'top' if top else 'bottom'}-{kind}"))
                have.add(str(v))
    return found


# A page reads badly when more than 1 in 20 of its lower-case words are in no dictionary, and a book when 2 in 5 of
# its pages do. Measured: 80% of the pages of a book set in script type; at most 19% in 75 ordinary books.
BAD_PAGE_SHARE, BAD_BOOK_SHARE, MIN_PAGE_WORDS = 0.05, 0.4, 60
_COMMON = {"the", "of", "and", "to"}
_COMMON_MISREAD = {
    "tbe",
    "thc",
    "tlie",
    "tho",
    "thé",
    "tne",
    "ihe",
    "aud",
    "aad",
    "ond",
    "anb",
    "ot",
    "ol",
    "0f",
    "t0",
    "tu",
}
# words too new for the system's list (macOS's dates from 1934), or cut short
_NEW_WORDS = frozenset(
    [
        "app",
        "apps",
        "backup",
        "blog",
        "blogs",
        "broadband",
        "browser",
        "celebrity",
        "click",
        "clicked",
        "clicks",
        "config",
        "database",
        "databases",
        "debug",
        "debugger",
        "desktop",
        "dialog",
        "digital",
        "download",
        "downloaded",
        "downloads",
        "email",
        "emailed",
        "emails",
        "feedback",
        "file",
        "filename",
        "folder",
        "frontend",
        "backend",
        "gender",
        "guy",
        "guys",
        "hardware",
        "homepage",
        "internet",
        "keyboard",
        "laptop",
        "laptops",
        "login",
        "lifestyle",
        "logo",
        "mainstream",
        "metadata",
        "microchip",
        "network",
        "networking",
        "offline",
        "okay",
        "ok",
        "online",
        "option",
        "password",
        "passwords",
        "phone",
        "photo",
        "photos",
        "plugin",
        "podcast",
        "programmer",
        "programming",
        "runtime",
        "scenario",
        "server",
        "servers",
        "smartphone",
        "smartphones",
        "software",
        "spreadsheet",
        "startup",
        "teen",
        "teenage",
        "teenager",
        "teenagers",
        "teens",
        "television",
        "timeline",
        "tuple",
        "tv",
        "update",
        "updated",
        "updates",
        "upload",
        "user",
        "username",
        "users",
        "video",
        "videos",
        "web",
        "webpage",
        "website",
        "websites",
        "wifi",
        "workflow",
        "workplace",
        "workout",
    ]
)


def _reads_as_word(w: str) -> bool:
    """A word of the system's list, or one it leaves out: an inflected form with its last letter doubled
    ("planned"), a British spelling ("neighbour", "realise", "theatre"), or a word newer than the list."""
    if wordlist.known_word(w) or w in _NEW_WORDS:
        return True
    forms = (
        {re.sub(r"(.)\1(ed|ing|er|est)$", r"\1", w)} if re.search(r"([b-df-hj-np-tvz])\1(ed|ing|er|est)$", w) else set()
    )
    forms.add(re.sub(r"our(?=$|s$|ed$|ing$|er|ab|it|l|hood)", "or", w))
    forms.add(re.sub(r"is(?=e$|es$|ed$|ing$|er$|ers$|ation)", "iz", w))
    forms.add(re.sub(r"ys(?=e$|es$|ed$|ing$)", "yz", w))
    forms.add(re.sub(r"tre(s?)$", r"ter\1", w))
    forms.add(re.sub(r"ogue(s?)$", r"og\1", w))
    forms.add(re.sub(r"(gram)me(s?)$", r"\1\2", w))
    return any(f != w and wordlist.known_word(f) for f in forms)


def misread_pages(pages: list[tuple[dict, PageAnalysis]]) -> tuple[list[int], int]:
    """(pages whose words are too often not words, pages judged). OCR's own confidence can be near 1.0 on type it
    misreads throughout, so the words themselves are the evidence. English only: pages without the usual share
    of "the, of, and, to", or of their usual misreadings, aren't judged, nor any page where the system has no
    word list."""
    if not wordlist.dictionary():
        return [], 0
    bad, judged = [], 0
    known: dict[str, bool] = {}
    for ocr, pa in pages:
        text = "\n".join(ocr["lines"][i].get("text", "") for i in pa.order if pa.roles.get(i) in ("body", "footnote"))
        text = re.sub(r"\S*\w[-\u2010\u00ad]\n\S*", " ", text)  # a word broken over two lines: neither part is one
        ws = re.findall(r"(?<![\w'\u2019-])[a-z]{2,}(?![\w'\u2019-])", text)
        # "l1ke", "0f": letters and digits mixed, other than "4th", "2d", "10s", "3pm"
        mixed = re.findall(
            r"(?<![\w'\u2019-])(?=[a-z0-9]*[a-z])(?=[a-z0-9]*[0-9])(?!\d+[a-z]{1,2}\b)[a-z0-9]{2,}(?![\w'\u2019-])",
            text,
        )
        mixed += re.findall(r"(?<![\w'\u2019-])(?:0[fnr]|t0|1n|1t|1s)(?![\w'\u2019-])", text) if not mixed else []
        n = len(ws) + len(mixed)
        if n < MIN_PAGE_WORDS or sum(w in _COMMON or w in _COMMON_MISREAD for w in ws + mixed) < 0.06 * n:
            continue
        judged += 1
        for w in ws:
            if w not in known:
                known[w] = w not in _COMMON_MISREAD and _reads_as_word(w)
        if sum(not known[w] for w in ws) + len(mixed) > BAD_PAGE_SHARE * n:
            bad.append(pa.page)
    return bad, judged


def analyze_book(pages: list[tuple[dict, PageAnalysis]], route: str) -> dict:  # noqa: C901
    """Cross-page checks. Returns {"flags": [...], "printed_sequence": {...}, "running_heads": [...]}"""
    # A reader app's screens are cropped to the page and have their own rules (`ocrfix.mark_running_heads`)
    recovered = recover_margin_lines(pages) if route != "capture" else {}
    facing = facing_pages([pa for _, pa in pages]) if route != "capture" else []
    filter_to_folio_class([pa for _, pa in pages])
    resolve_printed([pa for _, pa in pages])
    if route != "pdf":  # OCR'd text only; a PDF's own text layer is not OCR
        flag_suspect_words(pages)
    flags: list[dict] = []
    if facing:
        flags.append(
            {
                "kind": "facing_pages",
                "severity": "review",
                "page": facing[0],
                "pages": facing,
                "detail": f"{len(facing)} images show two facing pages each (first: {facing[:5]}); "
                "only one of the two printed page numbers is cited. Split the scan into single pages",
            }
        )
    if route != "capture":  # those are checked against the app's own text (`readercheck`)
        bad, judged = misread_pages(pages)
        if judged and len(bad) >= max(2, BAD_BOOK_SHARE * judged):
            flags.append(
                {
                    "kind": "misread_text",
                    "severity": "review",
                    "detail": f"{len(bad)} of {judged} pages have many words that are not words (first: {bad[:5]}): "
                    "the text was probably misread; compare a page with its image",
                }
            )
    # Running heads: header/footer texts repeated (digits masked) on >= 3 pages.
    counts: dict[str, int] = {}
    on_page: dict[str, int] = {}  # counting only the lines their own page showed to be in the margin
    for n, (ocr, pa) in enumerate(pages):
        for i, role in pa.roles.items():
            if role in ("header", "footer"):
                k = re.sub(r"\d+", "#", norm_letters(ocr["lines"][i]["text"]))
                counts[k] = counts.get(k, 0) + 1
                if recovered.get((n, i), role) == role:
                    on_page[k] = on_page.get(k, 0) + 1
    heads = sorted(k for k, n in counts.items() if n >= 3)
    # A margin line is furniture only if it repeats across pages (running head) or carries the
    # page number; otherwise it is the page's own text (a chapter or section title on top).
    # A chapter's title can have the words of its running head, so recovered heads are no evidence here.
    head_set = {k for k, n in on_page.items() if n >= 3}
    sizes: dict[str, list[float]] = {}
    for n, (ocr, pa) in enumerate(pages):
        for i, role in pa.roles.items():
            if role == "header" and recovered.get((n, i), role) == role:
                k = re.sub(r"\d+", "#", norm_letters(ocr["lines"][i]["text"]))
                sizes.setdefault(k, []).append(_box(ocr["lines"][i])[3])
    for n, (ocr, pa) in enumerate(pages):
        for i, role in list(pa.roles.items()):
            if role in ("header", "footer") and (n, i) not in recovered:
                t = ocr["lines"][i]["text"]
                k = re.sub(r"\d+", "#", norm_letters(t))
                has_num = bool(HEAD_NUM_RE.match(t.strip())) and any(c.isdigit() for c in t)
                _, y0, _, h0 = _box(ocr["lines"][i])
                # a scan's title in much bigger type than its running head, or a line set well down the page
                title = (
                    route != "capture"
                    and role == "header"
                    and (h0 > 1.5 * statistics.median(sizes[k]) or y0 > 0.25 * float(ocr.get("height", 1)))
                )
                if (k not in head_set or title) and not has_num:
                    # a scan's foot that is no running foot is the page's last line, not a title
                    text = route != "capture" and role == "footer"
                    pa.roles[i] = "heading" if len(t) < 90 and not text else "body"
                    if pa.roles[i] == "heading":
                        pa.heading_lines.append(i)
    # Printed page sequence
    seq = [(pa.page, pa.printed_num, pa.printed_kind) for _, pa in pages]
    arabic = [(p, n) for p, n, k in seq if k == "arabic" and n is not None]
    gaps, dups, backwards = [], [], []
    offset_votes: dict[int, int] = {}
    for p, n in arabic:
        offset_votes[p - n] = offset_votes.get(p - n, 0) + 1
    offset = max(offset_votes, key=offset_votes.get) if offset_votes else None
    # Two-page spreads (a reader showing two pages per screen): printed numbers advance by 2 per image.
    # Detected from the book's own sequence: most adjacent images step by exactly 2 per image.
    ppi = pages_per_screen(arabic)
    for (p1, n1), (p2, n2) in zip(arabic, arabic[1:], strict=False):
        if n2 == n1:
            dups.append((p1, p2, n1))
        elif n2 < n1:
            backwards.append((p1, p2, n1, n2))
        elif (n2 - n1) > ppi * (p2 - p1) + (ppi - 1):
            gaps.append(
                {
                    "after_page": p1,
                    "before_page": p2,
                    "printed_from": n1,
                    "printed_to": n2,
                    "missing_printed": list(range(n1 + ppi, n2))[:50],
                }
            )
        elif (n2 - n1) < (p2 - p1) and route != "pdf":
            flags.append(
                {
                    "kind": "extra_pages",
                    "severity": "review",
                    "page": p2,
                    "detail": f"{p2 - p1} images between printed pages {n1} and {n2}: duplicate or inserted page?",
                }
            )
    for g in gaps:
        flags.append(
            {
                "kind": "printed_page_gap",
                "severity": "review",
                "page": g["before_page"],
                "detail": f"printed page numbers jump {g['printed_from']} -> {g['printed_to']}: "
                f"page(s) {g['missing_printed'][:10]} may be missing",
            }
        )
    for p1, p2, n in dups:
        flags.append(
            {
                "kind": "printed_page_repeat",
                "severity": "review",
                "page": p2,
                "detail": f"printed page {n} appears on pages {p1} and {p2} (duplicate or misread)",
            }
        )
    for _p1, p2, n1, n2 in backwards:
        flags.append(
            {
                "kind": "printed_page_backwards",
                "severity": "review",
                "page": p2,
                "detail": f"printed page goes backwards {n1} -> {n2}: wrong order?",
            }
        )
    # Duplicate pages anywhere (identical or near-identical body text)
    keys = []
    for ocr, pa in pages:
        keys.append(page_text_key(ocr, pa))
    by_hash: dict[str, int] = {}
    for (ocr, pa), k in zip(pages, keys, strict=False):
        if len(k) < 80:
            continue
        hsh = hashlib.sha1(k.encode()).hexdigest()
        if hsh in by_hash:
            first = by_hash[hsh]
            n = len(pages)
            # a publisher's page printed at the front and again at the back (a mailing-list ad, a notice):
            # the book really has it twice
            if first <= max(8, 0.05 * n) and pa.page >= n - max(15, 0.1 * n):
                flags.append(
                    {
                        "kind": "repeated_publisher_page",
                        "severity": "info",
                        "page": pa.page,
                        "detail": f"same text as page {first} (front and back matter)",
                    }
                )
            elif pa.page <= max(8, 0.05 * n) and len(ocr.get("lines", [])) <= 15:
                # a title page printed again after the praise and the publisher's notice (an ebook's front
                # matter): pages the reader numbered in sequence, a short page, both at the front
                flags.append(
                    {
                        "kind": "repeated_publisher_page",
                        "severity": "info",
                        "page": pa.page,
                        "detail": f"same text as page {first} (title page repeated in the front matter)",
                    }
                )
            else:
                flags.append(
                    {
                        "kind": "duplicate_page",
                        "severity": "review",
                        "page": pa.page,
                        "detail": f"same text as page {first}",
                    }
                )
        else:
            by_hash[hsh] = pa.page
    sh = [shingles(k) for k in keys]
    for i in range(len(pages) - 1):
        a, b = sh[i], sh[i + 1]
        if len(a) > 10 and len(b) > 10:
            j = len(a & b) / len(a | b)
            if 0.5 < j < 0.999:
                flags.append(
                    {
                        "kind": "near_duplicate_neighbours",
                        "severity": "review",
                        "page": pages[i + 1][1].page,
                        "detail": f"pages {pages[i][1].page} and {pages[i + 1][1].page} share {j:.0%} of their text",
                    }
                )
    # Boundary continuity (screen captures: overlapping lines at a boundary)
    for i in range(len(pages) - 1):
        (o1, p1), (o2, p2) = pages[i], pages[i + 1]
        b1 = [o1["lines"][j]["text"] for j in p1.order if p1.roles.get(j) == "body"]
        b2 = [o2["lines"][j]["text"] for j in p2.order if p2.roles.get(j) == "body"]
        if b1 and b2:
            tail = {norm_letters(t) for t in b1[-3:] if len(norm_letters(t)) > 20}
            headl = {norm_letters(t) for t in b2[:3] if len(norm_letters(t)) > 20}
            if tail & headl:
                flags.append(
                    {
                        "kind": "boundary_overlap",
                        "severity": "warn",
                        "page": p2.page,
                        "detail": f"text repeated across the boundary of pages {p1.page}/{p2.page}",
                    }
                )
    return {
        "flags": flags,
        "running_heads": heads,
        "printed_sequence": {
            "numbered_pages": len(arabic),
            "offset": offset,
            "gaps": gaps,
            "pages_per_screen": ppi,
            "repeats": len(dups),
            "backwards": len(backwards),
        },
    }
