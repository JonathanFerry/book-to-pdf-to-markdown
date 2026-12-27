"""Punctuation before a closing quote, read from the page's ink."""

from __future__ import annotations

import re

from PIL import Image

from .lines import measure_baselines
from .quotes import GARBAGE
from .reader_text import _rt_core, _rt_style, _rt_tokens

# ---------------------------------------------------------------- punctuation before a closing quote
# Vision reads the small mark before a curly closing quote badly: '."' comes out as one garbled run
# (removed by quotes.repair_quotes, taking the period with it), '.’' as "?'" (a statement made a question) or ".?'".
# The page shows which mark it is, so it is read from the ink: the trailing quote marks (small, high,
# taller than wide), then the glyph before them, whose shape and place against the baseline say
# period, comma, ! or ?. Only that mark is set; a quote is added only where OCR's own reading had a
# garbled run or a ?/! the ink does not show, and punctuation OCR read is never deleted.
_QP_NOTE = re.compile(r"[.,?!;:\"'\u201d\u2019][0-9]+$")
_QP_TAIL = re.compile(r"^(.*?)([.,?!;:—]*)([\"'”’]*)$", re.S)


def _ink_components(ink) -> list[list[int]]:
    """8-connected components of a small boolean array: [y0, y1, x0, x1, pixels] each (ends exclusive)."""
    import numpy as np

    h, w = ink.shape
    lab = np.zeros((h, w), np.int32)
    out, n = [], 0
    for y, x in zip(*np.nonzero(ink), strict=False):
        if lab[y, x]:
            continue
        n += 1
        lab[y, x] = n
        st, y0, y1, x0, x1, c = [(y, x)], y, y, x, x, 0
        while st:
            cy, cx = st.pop()
            c += 1
            y0, y1, x0, x1 = min(y0, cy), max(y1, cy), min(x0, cx), max(x1, cx)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < h and 0 <= nx < w and ink[ny, nx] and not lab[ny, nx]:
                        lab[ny, nx] = n
                        st.append((ny, nx))
        out.append([int(y0), int(y1) + 1, int(x0), int(x1) + 1, c])
    return out


def quote_tail_from_ink(gray, base: float, xh: float, tight: bool = False):
    """The end of a word: (mark before the closing quote, number of quote marks), read from a grayscale
    crop whose baseline is at row `base` (x-height `xh` px). The mark is "." "," "!" "?" "—" or ""
    (a letter). None when there is no closing quote or the shapes don't settle it."""
    import numpy as np

    bg = int(np.median(gray))
    ink = gray < min(150, bg - 70)
    comps = [c for c in _ink_components(ink) if c[4] >= max(3, int(0.02 * xh * xh))]
    # the baseline from the letters themselves (a measured line baseline can be off on a short line):
    # the bottom most letter-sized marks share, descenders left out; ties go to the higher one
    bots = [k[1] for k in comps if k[1] - k[0] >= 0.6 * xh and base - 0.5 * xh <= k[1] <= base + 0.6 * xh]
    if len(bots) >= 2:
        tol = max(1.0, 0.15 * xh)
        base = max(bots, key=lambda b: (sum(abs(b2 - b) <= tol for b2 in bots), -b))

    def quote_like(k):
        hh, ww = k[1] - k[0], k[3] - k[2]
        return (
            k[1] <= base - 0.45 * xh
            and k[0] <= base - 0.95 * xh
            and 0.25 * xh <= hh <= 0.85 * xh
            and ww <= 0.7 * xh
            and hh >= 1.05 * ww
        )

    comps.sort(key=lambda k: k[3])
    popped = []
    while comps and quote_like(comps[-1]):
        popped.append(comps.pop())
    # a mark standing over a dot is the stroke of a slanted ! or ?, not a quote
    if popped and comps:
        q = popped[-1]
        if any(
            k[1] - k[0] <= 0.5 * xh and k[0] > q[1] and min(q[3], k[3]) - max(q[2], k[2]) > 0.3 * (k[3] - k[2])
            for k in comps
        ):
            comps.append(popped.pop())
            comps.sort(key=lambda k: k[3])
    nq = len(popped)
    if not nq or not comps:
        return None
    # a closing quote sits against the mark or letter before it; one a word space away opens the next
    # word ("Lincoln, “he"): there is no closing quote here
    if tight and min(k[2] for k in popped) - max(k[3] for k in comps) > 0.5 * xh:
        return None
    groups: list[list] = []  # glyphs: components stacked over each other (! ? i)
    for c in sorted(comps, key=lambda k: k[2]):
        for g in groups:
            gx0, gx1 = min(k[2] for k in g), max(k[3] for k in g)
            if min(gx1, c[3]) - max(gx0, c[2]) > 0.5 * min(gx1 - gx0, c[3] - c[2]):
                g.append(c)
                break
        else:
            groups.append([c])
    groups.sort(key=lambda g: max(k[3] for k in g))
    g = sorted(groups[-1], key=lambda k: k[0])

    def dot(k):
        hh, ww = k[1] - k[0], k[3] - k[2]
        return hh <= 0.5 * xh and ww <= 0.55 * xh and hh <= 1.35 * ww and abs(k[1] - base) <= 0.3 * xh

    if len(g) == 1:
        y0, y1, x0, x1, _ = g[0]
        hh, ww = y1 - y0, x1 - x0
        if dot(g[0]):
            return ".", nq
        if y0 >= base - 0.5 * xh and y1 >= base + 0.15 * xh and hh <= 1.1 * xh and ww <= 0.55 * xh and hh > 1.35 * ww:
            return ",", nq
        if hh <= 0.3 * xh and ww >= 0.9 * xh and base - 0.85 * xh <= (y0 + y1) / 2 <= base - 0.1 * xh:
            return "—", nq
        return ("", nq) if hh >= 0.6 * xh else None
    if len(g) == 2:
        up, lo = g
        if dot(lo) and up[0] <= base - 1.1 * xh and up[1] <= base - 0.2 * xh:
            return ("!" if (up[3] - up[2]) <= 0.38 * xh else "?"), nq
    if any(dot(k) for k in g):
        return None  # a mark joined to a letter (italic): can't tell
    return ("", nq) if max(k[1] - k[0] for k in g) >= 0.6 * xh else None


def restore_quote_punctuation(ocr: dict, image_path) -> int:
    """Set the mark before each closing quote from the page's ink (see above). Run after repair_quotes,
    on lines with a measured baseline. Records a `quote_punct` repair per change; returns how many."""
    import numpy as np

    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    # the page's usual x-height: a line of one short word measures its own badly ("harder?'" -> 10 for 17)
    xhs = sorted(
        ln["x_height"] for ln in ocr.get("lines", []) if ln.get("x_height") and len(ln.get("words") or []) >= 3
    )
    page_xh = xhs[len(xhs) // 2] if xhs else None
    n = 0
    for ln in ocr.get("lines", []):
        ws = ln.get("words") or []
        base, xh = ln.get("baseline"), ln.get("x_height")
        if not ws or not base or not xh:
            continue
        if page_xh and len(ws) < 3 and abs(xh - page_xh) > 0.25 * page_xh:
            xh = page_xh
        garbled_line = any(r.get("kind") == "garbled_quote" for r in ln.get("repairs", []))
        raw = (ln.get("text_raw") or "").split()
        gmap = [bool(GARBAGE.search(t)) for t in raw] if len(raw) == len(ws) else None
        for wi, w in enumerate(ws):
            t = w.get("text", "")
            core, op, oq = _QP_TAIL.match(t).groups()  # type: ignore[union-attr]  # (matches any text)
            if not core or not core[-1].isalnum() or not w.get("box") or _QP_NOTE.search(core):
                continue  # (a footnote number after the quote: 'said."12')
            gw = garbled_line and (gmap[wi] if gmap else True)
            if not (op or oq or gw) or ".." in op or "…" in op or "—" in op:
                continue
            x, y, bw, bh = w["box"]
            nxt = ws[wi + 1]["box"][0] if wi + 1 < len(ws) and ws[wi + 1].get("box") else x + bw + 2.0 * xh
            x0, x1 = max(x, x + bw - 4 * xh), min(x + bw + (2.0 if gw else 0.8) * xh, nxt - 1)
            y0, y1 = base - 1.9 * xh, base + 0.8 * xh
            crop = g[max(0, int(y0 * sy)) : int(y1 * sy), max(0, int(x0 * sx)) : int(x1 * sx)]
            if crop.size == 0 or crop.shape[1] < 3:
                continue
            # (no quote OCR read: the one in the ink must sit against the word, not open the next one)
            r = quote_tail_from_ink(crop, (base - max(0.0, y0)) * sy, xh * sy, tight=not oq)
            if r is None:
                continue
            p_, nq = r
            if (not p_ and op) or (op and op[-1] == p_):
                continue  # never delete punctuation OCR read; agreed: leave it
            if op and not (
                (op[-1] in "?!," and p_ == ".")  # "?'" / ",\"" for ".'"
                or (len(op) >= 2 and op[-1] in "?!" and op[-2] == p_)  # "that,?": the ? was the quote
                or (op in ("?", "!") and p_ in ("?", "!"))
            ):  # "?!"
                continue  # never a "." made a "?", nor a "?" a "," ("You?," titles)
            if not oq and not gw and not (set(op) & set("?!") and p_ != op[-1:]):
                continue  # a quote is added only where OCR's reading was garbled
            qs = oq or {1: "'", 2: '"', 3: "'\""}.get(nq)
            if not qs:
                continue
            if op in ("?", "!") and p_ in ("?", "!") and p_ != op:
                p_ = op + p_  # "?!"
            new = core + p_ + qs
            if new == t:
                continue
            toks = ln.get("text", "").split(" ")
            idx = [i for i, tk in enumerate(toks) if tk == t]
            if len(toks) == len(ws) and toks[wi] == t:
                toks[wi] = new
            elif len(idx) == 1:
                toks[idx[0]] = new
            else:
                continue  # can't place it in the line's text: leave both alone
            ln.setdefault("text_raw", ln.get("text", ""))
            ln["text"] = " ".join(toks)
            w["text"] = new
            ln.setdefault("repairs", []).append({"kind": "quote_punct", "from": t, "to": new})
            n += 1
    return n


def _comma_like(ink, k) -> bool:
    """A component shaped like a curly quote's mark or a comma: its ink heavier in its top half (the
    round head), the thin tail below."""
    y0, y1, x0, x1, _ = k
    sub = ink[y0:y1, x0:x1]
    h = y1 - y0
    top, bot = sub[: h // 2].sum(), sub[h - h // 2 :].sum()
    return top >= 1.3 * max(1, bot)


def closing_double_after_single(gray, base: float, xh: float):
    """Whether the ink at the right of a grayscale crop ends in ’ ” : a single closing quote, then a
    double one (two comma-like marks side by side, of the single's size, at the top of the letters),
    with nothing after it. `base` is the baseline row, `xh` the x-height in px. Returns the double
    quote's right edge in px, or None."""
    import numpy as np

    bg = int(np.median(gray))
    ink = gray < min(150, bg - 70)
    comps = [c for c in _ink_components(ink) if c[4] >= max(3, int(0.02 * xh * xh))]
    bots = [k[1] for k in comps if k[1] - k[0] >= 0.6 * xh and base - 0.5 * xh <= k[1] <= base + 0.6 * xh]
    if len(bots) >= 2:
        tol = max(1.0, 0.15 * xh)
        base = max(bots, key=lambda b: (sum(abs(b2 - b) <= tol for b2 in bots), -b))

    def mark(k):
        hh, ww = k[1] - k[0], k[3] - k[2]
        return (
            k[1] <= base - 0.45 * xh
            and k[0] <= base - 0.95 * xh
            and 0.25 * xh <= hh <= 0.85 * xh
            and ww <= 0.7 * xh
            and hh >= 1.05 * ww
            and _comma_like(ink, k)
        )

    # (a descender of the line above reaching into the crop's top is not on this line)
    comps = sorted((k for k in comps if k[1] > base - 1.5 * xh), key=lambda k: (k[3], k[2]))
    if len(comps) < 4:
        return None
    a, b = comps[-2], comps[-1]  # the double quote's two marks
    s = comps[-3]  # the single quote
    before = comps[-4]  # the mark or letter before it
    if not (mark(a) and mark(b) and mark(s)) or mark(before):
        return None
    ha, hb, hs_ = a[1] - a[0], b[1] - b[0], s[1] - s[0]
    if not (
        b[2] - a[3] <= 0.45 * xh
        and b[2] >= a[3] - 0.05 * xh
        and abs(a[0] - b[0]) <= 0.2 * xh
        and min(ha, hb) >= 0.75 * max(ha, hb)
    ):
        return None  # not a pair: two marks of one size, side by side
    if not (0.75 * max(ha, hb) <= hs_ <= 1.33 * min(ha, hb) and abs(s[0] - a[0]) <= 0.3 * xh):
        return None  # the single quote is the same glyph, as high
    gap = a[2] - s[3]
    if not (0.05 * xh <= gap <= 1.5 * xh):
        return None  # a space's width or less after the single
    if s[2] - before[3] > 0.6 * xh:
        return None  # the single closes the word: against its last mark
    # nothing above or below the pair's span past the single (a stacked mark: not a quote)
    if any(k is not a and k is not b and k is not s and k[3] > s[2] and k[1] > base - 1.5 * xh for k in comps):
        return None
    return b[3]


def outer_quote_from_ink(ocr: dict, page_text, image_path) -> int:
    """The outer quote of a nested close the reader's text left out ('said.’' where the page prints
    'said.’ ”'): a line ending in sentence punctuation and a single closing quote, whose word the
    reader's text has with no double quote after it, takes ” where the ink just right of it is one
    (closing_double_after_single). Run after reconcile_lines, on reader-text pages. Returns lines changed."""
    import numpy as np

    if not page_text:
        return 0
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s))]
    cand = []
    for ln in ocr.get("lines", []):
        ws = ln.get("words") or []
        if not ws or not ln.get("box") or not ws[-1].get("box"):
            continue
        t = ws[-1].get("text", "")
        if not re.search(r"\w[.,!?]\u2019$", t) or not ln.get("text", "").endswith(t):
            continue
        st = _rt_style(t)
        occ = [i for i, b in enumerate(B) if _rt_style(b) == st or _rt_style(b).endswith(st) and len(_rt_core(st)) >= 3]
        # (the reader's text has the word, never with a double quote after it)
        if not occ or any(i + 1 < len(B) and B[i + 1][:1] in '”"' for i in occ):
            continue
        cand.append(ln)
    if not cand:
        return 0
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    lines = ocr.get("lines", [])
    meas = {id(lin): (lin.get("baseline"), lin.get("x_height")) for lin in lines}
    if any(not all(meas[id(lin)]) for lin in cand):
        # (lines not measured yet: measured on a copy, the page's lines left as they are)
        import copy

        tmp = copy.deepcopy({"width": ocr.get("width"), "height": ocr.get("height"), "lines": lines})
        measure_baselines(tmp, image_path)
        meas = {id(lin): (t.get("baseline"), t.get("x_height")) for lin, t in zip(lines, tmp["lines"], strict=False)}
    # the page's usual x-height: a line of a word or two measures its own badly (as in
    # restore_quote_punctuation)
    xhs = sorted(
        v[1] for lin, v in ((lin, meas[id(lin)]) for lin in lines) if v[1] and len(lin.get("words") or []) >= 3
    )
    page_xh = xhs[len(xhs) // 2] if xhs else None
    n = 0
    for ln in cand:
        base, xh = meas[id(ln)]
        if (not base or not xh) and page_xh:
            # (a line the measure skipped, its box too tall for its few letters: the baseline is where
            # most of its letters end)
            lx, ly, lw, lh = ln["box"]
            r0 = max(0, int((ly + 0.3 * lh) * sy))
            reg = g[
                r0 : min(g.shape[0], int((ly + 1.1 * lh) * sy)),
                max(0, int(lx * sx)) : min(g.shape[1], int((lx + lw) * sx)),
            ]
            if reg.size:
                bg_ = int(np.median(reg))
                xp = page_xh * sy
                bots = [
                    k[1]
                    for k in _ink_components(reg < min(150, bg_ - 70))
                    if 0.6 * xp <= k[1] - k[0] <= 1.6 * xp and k[4] >= 0.1 * xp * xp
                ]
                if len(bots) >= 2:
                    tol = max(1.0, 0.15 * xp)
                    bb = max(bots, key=lambda b_: (sum(abs(b2 - b_) <= tol for b2 in bots), -b_))
                    if sum(abs(b2 - bb) <= tol for b2 in bots) >= 2:
                        base, xh = (r0 + bb) / sy, page_xh
        if not base or not xh:
            continue
        if page_xh and len(ln["words"]) < 3 and abs(xh - page_xh) > 0.25 * page_xh:
            xh = page_xh
        w = ln["words"][-1]
        lx, _, lw, _ = ln["box"]
        right = max(lx + lw, w["box"][0] + w["box"][2])
        x0 = max(w["box"][0], right - 5 * xh)
        x1 = right + 3 * xh
        y0, y1 = base - 1.9 * xh, base + 0.8 * xh
        c0, c1 = max(0, int(x0 * sx)), min(g.shape[1], int(x1 * sx))
        crop = g[max(0, int(y0 * sy)) : min(g.shape[0], int(y1 * sy)), c0:c1]
        if crop.size == 0 or crop.shape[1] < 3:
            continue
        end = closing_double_after_single(crop, (base - max(0.0, y0)) * sy, xh * sy)
        # (the crop reaches well past the pair: nothing after it on the line)
        if end is None or c0 + end + 1.0 * xh * sx > c1:
            continue
        t = w["text"]
        w["text"] = t + " \u201d"
        ln.setdefault("text_raw", ln.get("text", ""))
        ln["text"] = ln["text"] + " \u201d"
        ln.setdefault("repairs", []).append({"kind": "outer_quote_ink", "from": t, "to": w["text"]})
        n += 1
    return n
