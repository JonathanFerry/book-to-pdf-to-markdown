"""A strip of the facing page at the edge of a scan.

A book scanned open, one page to a picture, often shows the facing page's margin side: the last letters of its
lines, cut off by the edge of the picture. OCR reads them as short lines of this page, and they are mixed into its text
a scrap at a time; they can also hide that the page is set in columns.

The scraps are told by where they stand: hard against the edge, some of them cut by it, with a clear band the whole way
down between them and the page's own text. A note or a line number in the margin has paper around it, and a row of
numbers never counts.

Only scans and photographs come here. The page's picture is never changed: OCR reads a copy with the strip blank, and
what only the first reading has of the page's own words is kept.
"""

from __future__ import annotations

import itertools
import statistics
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image

from .insets import _box


class Strip(NamedTuple):
    """The facing page's strip: everything beyond the line from `top` to `bottom`, its places at the head and the foot
    of the picture, as shares of the picture's width."""

    right: bool  # at the right edge of the picture, else at the left one
    top: float
    bottom: float
    scraps: list[str]


def _edge(at: list[tuple[float, float]], lh: float) -> tuple[float, float]:
    """The line x = a + b * y that just clears the inner ends `at` (x, y) of the scraps, x growing into the page."""
    slopes = [(x - u) / (y - v) for k, (x, y) in enumerate(at) for u, v in at[:k] if abs(y - v) > 5 * lh]
    b = max(-0.035, min(0.035, statistics.median(slopes))) if len(at) >= 5 and slopes else 0.0
    return max(x - b * y for x, y in at) + 0.4 * lh, b


def _cut_off(rows: list[tuple[float, float]], strip: np.ndarray) -> int:
    """How many of the scraps' rows (top, bottom in pixels) have ink at the very edge. `strip` holds the picture's
    outer tenth, the edge itself first."""
    dark = strip[:, : max(2, strip.shape[1] // 22)].min(axis=1) < 0.72 * np.percentile(strip, 90)
    return sum(bool(dark[int(a) : int(b) + 1].any()) for a, b in rows)


def facing_strip(ocr: dict, image: Path, least: int = 3, sides: tuple[bool, ...] = (False, True)) -> Strip | None:
    """The strip of the facing page this page's picture shows on one of `sides` (True: the right one), else None. Asks
    for `least` scraps."""
    live = [ln for ln in ocr.get("lines", []) if (ln.get("text") or "").strip() and ln.get("box")]
    width, height = float(ocr.get("width") or 0), float(ocr.get("height") or 0)
    if len(live) < 10 or not width or not height:
        return None
    lh = statistics.median(_box(ln)[3] for ln in live)
    for right in sides:
        # (distance from the edge of a line's near and far end, top, height)
        spans = []
        for ln in live:
            x, y, w, h = _box(ln)
            spans.append((width - x - w, width - x, y, h) if right else (x, x + w, y, h))
        scraps = [k for k, (near, far, _, _) in enumerate(spans) if near < 0.6 * lh and far < 0.1 * width]
        if len(scraps) < least:
            continue
        a, b = _edge([(spans[k][1], spans[k][2]) for k in scraps], lh)
        scraps = [k for k, (_, far, y, _) in enumerate(spans) if far < a + b * y]  # a paragraph's first line too
        if sum(any(c.isdigit() for c in live[k]["text"]) for k in scraps) > len(scraps) / 2:
            continue  # line numbers
        own = [s for k, s in enumerate(spans) if k not in scraps]
        # a line OCR read on from a scrap into the page starts at the edge too; more than a few, and it is the page's
        # own text that stands there
        joined = [s for s in own if s[0] < 0.6 * lh]
        if len(joined) > len(scraps) / 3 or len(own) - len(joined) < 5:
            continue
        if any(near < a + b * y + lh for near, _, y, _ in own if near >= 0.6 * lh):
            continue
        with Image.open(image) as im:
            g = np.asarray(im.convert("L"))
        s = g.shape[0] / height
        edge = (g[:, ::-1] if right else g)[:, : max(4, int(0.1 * g.shape[1]))]
        rows = [(spans[k][2] * s, (spans[k][2] + spans[k][3]) * s) for k in scraps]
        if _cut_off(rows, edge) < max(min(2, least), len(scraps) / 3):
            continue
        ends = (a, a + b * height)
        top, bottom = ((width - e if right else e) / width for e in ends)
        return Strip(right, top, bottom, [live[k]["text"].strip() for k in scraps])
    return None


def facing_strips(pages: list[tuple[dict, Path]]) -> dict[int, Strip]:
    """The strips found on a book's pages (OCR, picture), by place in the list. In a book with three such pages, one or
    two scraps on the same side of another page are enough."""
    found = {k: s for k, (ocr, image) in enumerate(pages) if (s := facing_strip(ocr, image))}
    sides = tuple(right for right in (False, True) if sum(s.right == right for s in found.values()) >= 3)
    if sides:
        rest = ((k, facing_strip(*page, least=1, sides=sides)) for k, page in enumerate(pages) if k not in found)
        found |= {k: s for k, s in rest if s}
    return found


def keep_missed(ocr: dict, before: dict, strip: Strip) -> list[str]:
    """Add to `ocr`, read from the copy without the strip, the words that only the first reading `before` has: Vision can
    pass over a short line or the end of one in one picture of a page and not in the other. Returns them."""
    lines = ocr["lines"]
    live = [_box(ln)[3] for ln in before.get("lines", []) if ln.get("box")]
    lh = statistics.median(live) if live else 0.0
    read = [_box(w) for ln in lines for w in ln.get("words") or [ln]]
    width, height = float(before["width"]), float(before["height"])

    def missed(word: dict) -> bool:
        x, y, w, h = _box(word)
        cx, cy = x + w / 2, y + h / 2
        edge = (strip.top + (strip.bottom - strip.top) * cy / height) * width
        if (x + w > edge if strip.right else x < edge) or not any(c.isalnum() for c in word.get("text") or ""):
            return False
        return not any(a < cx < a + c and b - 0.1 * lh < cy < b + d + 0.1 * lh for a, b, c, d in read)

    kept = []
    for ln in before.get("lines", []):
        for lost, group in itertools.groupby(ln.get("words") or [ln], missed):
            words = list(group)
            if not lost:
                continue
            boxes = [_box(w) for w in words]
            x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
            box = [x, y, max(b[0] + b[2] for b in boxes) - x, max(b[1] + b[3] for b in boxes) - y]
            text = " ".join(w["text"] for w in words)
            piece = {"text": text, "box": box, "confidence": ln.get("confidence", 0.0), "first_reading": True}
            if ln.get("words"):
                piece["words"] = [dict(w) for w in words]
            lines.append(piece)
            kept.append(text)
    return kept


def blank_strip(image: Path, strip: Strip, dst: Path) -> Path:
    """A copy of the page's picture at `dst` with the facing page's strip blank."""
    with Image.open(image) as im:
        g = np.asarray(im if im.mode in ("L", "RGB") else im.convert("RGB")).copy()
    h, w = g.shape[:2]
    x = (strip.top + (strip.bottom - strip.top) * np.arange(h) / h) * w
    cols = np.arange(w)[None, :]
    g[cols > x[:, None] if strip.right else cols < x[:, None]] = 255
    dst.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(g).save(dst)
    return dst
