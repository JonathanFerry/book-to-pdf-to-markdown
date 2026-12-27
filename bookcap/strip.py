"""Lines a book's owner has asked to leave out of its permanent PDF (`bookcap strip-lines`): a line of text
some earlier handler stamped on the pages, such as a download site's name set on its own line. A matching
line is painted over with the paper around it and dropped from the page's text; the captured screens and
the saved page images are never changed, so the setting can be cleared and the book rebuilt as captured.

Only a whole line that reads exactly as given is removed, and only where the paper around it is plain: a
line that touches other print is left alone and reported."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from PIL import Image


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").strip()).casefold()


def matching_lines(ocr: dict | None, texts: list[str]) -> list[dict]:
    want = {_norm(t) for t in texts if _norm(t)}
    return [
        ln
        for ln in (ocr or {}).get("lines", []) + (ocr or {}).get("figure_lines", [])
        if ln.get("box") and _norm(ln.get("text", "")) in want
    ]


def _ring(im: Image.Image, x0: int, y0: int, x1: int, y1: int, w: int) -> list[tuple]:
    """The pixels of a band w wide just outside the rectangle."""
    W, H = im.size
    px: Any = im.load()
    out: list[Any] = []
    for y in range(max(0, y0 - w), min(H, y1 + w)):
        for x in range(max(0, x0 - w), min(W, x1 + w)):
            if x0 <= x < x1 and y0 <= y < y1:
                continue
            out.append(px[x, y])
    return out


def strip_page(image: Path, ocr: dict, texts: list[str], out_dir: Path) -> tuple[Path, dict, int, list[str]]:
    """(image to use, ocr to use, lines removed, reasons lines were kept). Unchanged inputs when nothing
    on the page matches."""
    hits = matching_lines(ocr, texts)
    if not hits:
        return image, ocr, 0, []
    with Image.open(image) as src:
        im = src.convert("RGB")
    sx = im.size[0] / float(ocr.get("width") or im.size[0])
    sy = im.size[1] / float(ocr.get("height") or im.size[1])
    removed, kept = [], []
    for ln in hits:
        x, y, w, h = ln["box"]
        pad = max(3, int(0.3 * h * sy))
        x0, y0 = int(x * sx) - pad, int(y * sy) - pad
        x1, y1 = int((x + w) * sx) + pad, int((y + h) * sy) + pad
        ring = _ring(im, x0, y0, x1, y1, max(4, pad))
        if not ring:
            kept.append(f"{ln.get('text')!r}: at the page edge")
            continue
        med = tuple(sorted(c[k] for c in ring)[len(ring) // 2] for k in range(3))
        off = sum(1 for c in ring if max(abs(c[k] - med[k]) for k in range(3)) > 24)
        if off > 0.02 * len(ring):
            kept.append(f"{ln.get('text')!r}: other print around it")
            continue
        im.paste(med, (max(0, x0), max(0, y0), min(im.size[0], x1), min(im.size[1], y1)))
        removed.append(ln)
    if not removed:
        return image, ocr, 0, kept
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / (Path(image).stem + ".png")
    im.save(dst)
    clean = copy.deepcopy(ocr)
    ids = {id(ln) for ln in removed}
    for key in ("lines", "figure_lines"):
        if key in clean:
            clean[key] = [c for c, o in zip(clean[key], ocr.get(key, []), strict=False) if id(o) not in ids]
    return dst, clean, len(removed), kept
