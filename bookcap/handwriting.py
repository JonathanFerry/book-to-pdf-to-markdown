"""Handwriting kept out of the searchable text: a scanned book can hold a reader's
own pen marks on printed pages (a completed exam: answers circled or crossed out, "(pg. 79)" notes, a name
and a date). The page image keeps them as scanned; the text layer must not.

The pages are named per book (`options.handwriting_pages`, set with `bookcap redo --handwriting-pages`);
nothing here runs on other pages or books. For each such page OCR reads a copy with the pen strokes
whited out, and the text layer is drawn from that reading over the untouched picture.

Pen strokes are told from type by size: a printed letter, even a parenthesis or a descender, stands no
taller than about 1.7 of the page's usual letter (the median ink blob, an x-height); a pen's letters,
brackets, circles and crosses stand taller. Several equally tall blobs in a row are type set large (a
title), not a pen. What a pen stroke encloses or sits between (the letters inside a circle, "pg" inside
its brackets) goes with it."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from .util import word_chars

INK = 140


def _label(ink: np.ndarray):
    """8-connected components of a boolean image: (labels, [[y0, y1, x0, x1, pixels], ...]), label k+1 is
    component k (ends exclusive)."""
    h, w = ink.shape
    lab = np.zeros((h, w), np.int32)
    comps = []
    n = 0
    for y, x in zip(*np.nonzero(ink), strict=False):
        if lab[y, x]:
            continue
        n += 1
        lab[y, x] = n
        st, y0, y1, x0, x1, c = [(y, x)], y, y, x, x, 0
        while st:
            cy, cx = st.pop()
            c += 1
            if cy < y0:
                y0 = cy
            if cy > y1:
                y1 = cy
            if cx < x0:
                x0 = cx
            if cx > x1:
                x1 = cx
            for ny in (cy - 1, cy, cy + 1):
                if 0 <= ny < h:
                    for nx in (cx - 1, cx, cx + 1):
                        if 0 <= nx < w and ink[ny, nx] and not lab[ny, nx]:
                            lab[ny, nx] = n
                            st.append((ny, nx))
        comps.append([int(y0), int(y1) + 1, int(x0), int(x1) + 1, c])
    return lab, comps


def pen_mask(gray: np.ndarray) -> tuple[np.ndarray, dict]:
    """Pixels of pen strokes (and what they enclose) on a page of type. Returns (mask, stats)."""
    ink = gray < INK
    lab, comps = _label(ink)
    hs = np.array([c[1] - c[0] for c in comps if c[4] >= 20 and c[1] - c[0] > 8])
    if not len(hs):
        return np.zeros(gray.shape, bool), {"pen_blobs": 0}
    xh = float(np.median(hs))
    tall = [
        k for k, c in enumerate(comps) if c[4] >= 20 and c[1] - c[0] > 1.8 * xh and (c[3] - c[2]) < 0.5 * gray.shape[1]
    ]  # a rule across the page isn't a pen
    # type set large: five or more blobs of about one height in a row, tops and bottoms aligned
    big = set()
    for k in tall:
        y0, y1 = comps[k][0], comps[k][1]
        row = [
            j for j in tall if abs(comps[j][0] - y0) <= 0.12 * (y1 - y0) and abs(comps[j][1] - y1) <= 0.12 * (y1 - y0)
        ]
        if len(row) >= 5:
            big.update(row)
    pen = [k for k in tall if k not in big]
    # strokes near one another on a row make one mark ("(", "pg", "79", ")"); what lies inside goes with it
    groups: list[list[int]] = []
    boxes: list = []
    for k in sorted(pen, key=lambda k: comps[k][2]):
        y0, y1, x0, x1, _ = comps[k]
        for b, gr in zip(boxes, groups, strict=False):
            if x0 - b[3] <= 4.5 * xh and min(y1, b[1]) - max(y0, b[0]) > 0:
                b[0], b[1], b[2], b[3] = min(b[0], y0), max(b[1], y1), min(b[2], x0), max(b[3], x1)
                gr.append(k)
                break
        else:
            boxes.append([y0, y1, x0, x1])
            groups.append([k])
    # "inside" a mark: across its whole width, but only the height of its row of strokes (a tall bracket
    # reaching into the printed line above must not take that line's letters)
    inner = []
    for b, gr in zip(boxes, groups, strict=False):
        cy = float(np.median([(comps[k][0] + comps[k][1]) / 2.0 for k in gr]))
        hh = float(np.median([comps[k][1] - comps[k][0] for k in gr]))
        inner.append([max(b[0], cy - 0.6 * hh), min(b[1], cy + 0.6 * hh), b[2], b[3]])
    keep = np.zeros(len(comps) + 1, bool)
    for k in pen:
        keep[k + 1] = True
    for k, (y0, y1, x0, x1, _) in enumerate(comps):
        if keep[k + 1] or k in big:
            continue
        cy, cx = (y0 + y1) / 2.0, (x0 + x1) / 2.0
        if any(b[0] <= cy <= b[1] and b[2] <= cx <= b[3] for b in inner):
            keep[k + 1] = True
    mask = keep[lab]
    # the stroke's soft edge too (grey pixels a reader would still see as a faint pen line)
    mask = np.asarray(Image.fromarray(mask.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(5))) > 0
    mask &= gray < 235
    return mask, {
        "pen_blobs": len(pen),
        "pen_marks": len(boxes),
        "x_height_px": round(xh, 1),
        "marks": [[b[2], b[0], b[3] - b[2], b[1] - b[0]] for b in boxes],
    }


def erase_pen(src: Path, dst: Path) -> dict:
    """A copy of page image `src` at `dst` with its pen strokes whited out, for OCR only. The stats
    returned hold the pen marks' boxes ("marks", [x, y, w, h] in the image's pixels) and the x-height."""
    with Image.open(src) as im:
        rgb = np.asarray(im.convert("RGB")).copy()
    gray = np.asarray(Image.fromarray(rgb).convert("L"))
    mask, stats = pen_mask(gray)
    rgb[mask] = 255
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp.png")
    Image.fromarray(rgb).save(tmp)
    tmp.replace(dst)
    stats["pixels_erased"] = int(mask.sum())
    return stats


def drop_pen_words(ocr: dict, marks: list, xh: float, img_w: float | None = None) -> int:
    """What OCR still read of a pen mark on the erased copy (a date's digits written small, a page number
    beside its erased brackets): a word that is not a word of the language (nor a printed item number
    "12." at the start of its line) and lies mostly within a pen mark's reach (one and a half x-heights
    across, its own row), and the non-words right after it on its line, leave the text. Returns the
    number of words dropped."""
    import re

    from .ocrfix import known_word

    if not marks:
        return 0
    k = float(ocr.get("width") or img_w) / float(img_w) if img_w else 1.0  # image px -> OCR units
    reach = 1.5 * xh * k
    mk = [[m[0] * k - reach, m[1] * k, m[2] * k + 2 * reach, m[3] * k] for m in marks]

    def inside(b) -> bool:
        # the share of the word's width within reach of marks on its row (marks either side add up)
        cover = np.zeros(max(1, int(b[2])), bool)
        for m in mk:
            oy = min(b[1] + b[3], m[1] + m[3]) - max(b[1], m[1])
            if oy < 0.6 * b[3]:
                continue
            a, z = int(max(0.0, m[0] - b[0])), int(min(b[2], m[0] + m[2] - b[0]))
            if z > a:
                cover[a:z] = True
        return bool(cover.mean() >= 0.5)

    def wordlike(t: str, first: bool) -> bool:
        if first and re.fullmatch(r"\d{1,3}\.", t or ""):
            return True  # the question's own number
        letters = word_chars(t, digits=False, lower=False)
        if letters in ("a", "A", "I") and len(t) <= 2:
            return True  # the one-letter words
        return len(letters) >= 2 and known_word(letters)

    dropped = 0
    keep_lines = []
    for ln in ocr.get("lines", []):
        words = ln.get("words") or []
        out, prev = [], None
        for j, w in enumerate(words):
            b = w.get("box")
            if (
                b
                and not wordlike(w.get("text"), j == 0)
                and (inside(b) or (prev is not None and b[0] - (prev[0] + prev[2]) <= 1.5 * xh * k))
            ):
                prev = b
                dropped += 1
                continue
            prev = None
            out.append(w)
        if len(out) != len(words):
            if not out:
                continue
            ln["words"] = out
            ln["text"] = " ".join(w["text"] for w in out)
            x0 = min(w["box"][0] for w in out)
            x1 = max(w["box"][0] + w["box"][2] for w in out)
            ln["box"] = [x0, ln["box"][1], x1 - x0, ln["box"][3]]
            ln.pop("quad", None)
        keep_lines.append(ln)
    ocr["lines"] = keep_lines
    return dropped
