"""Figure regions on a page image, and the words of the text layer that belong to them.

Rule for the searchable text: only text that lies outside a figure is selectable,
that is body text, headings, captions and step numbers. Everything printed in a figure leaves the text
layer: a photo's lettering, a chart's labels, axis text and legends, a diagram's callouts, a slide's text.
Tables and worksheets are text and stay.

`ocrfix.separate_figure_text` already moves words with soft edges (type scaled into a picture). It misses
the labels the reader drew sharply, often only part of a figure (2 of a chart's 8 labels). This module
finds the figures themselves from the page image and moves the rest of their words:

1. **Figure regions.** On a grid of cells (1/90 of the page) a cell is graphic when ink that no OCR box
   explains is over 3%, when continuous tone (mid-grey or colour, not text) is over 35%, or when most of
   it is off the paper and not text. The grid is closed, opened (dotted column rules and hairlines go) and
   its components are typed: a flat-tone panel (a shaded box behind text), rules or a table (ink that is
   mostly long straight lines), a text block (a drawing mostly covered by text), a photo (tone or colour)
   or a drawing.
2. **Candidate lines.** A line of the text layer is a candidate when 60% of it lies in a photo or drawing
   ("inside"); when it is short, apart from any block of text and within 4 cells of one ("near"); or when
   it is one of 3 or more short lone lines round one ("cluster", callouts on leader lines).
3. **Moved.** A candidate moves when its figure is *confirmed*, since it already holds words the softness
   test moved: then all its labels go, except a caption-like line (6 or more words, a sentence's full
   stop, "Figure 3", a credit, larger type) that lies outside it. In a figure not confirmed that way only
   a candidate that isn't caption-like goes, and only when it lies inside the figure or beside it (level
   with it, where callouts sit; a caption sits above or below), and the figure isn't heavy with text (a
   table or slide reproduced as an image, whose words stay unless the softness test confirms it).

Checked against 670 lines judged by eye on their page images across 42 books (audit r10): 97% of the
lines moved are figure text. A line the rule gets wrong is put right per book with an `ocr_corrections`
entry ("drop" or "keep").

Plain numpy (no scipy): the grids are small (about 90 x 130 cells)."""

from __future__ import annotations

import re

import numpy as np

# ---------------------------------------------------------------- binary morphology on small grids


def _shift(m: np.ndarray, dy: int, dx: int) -> np.ndarray:
    out = np.zeros_like(m)
    h, w = m.shape
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = m[ys, xs]
    return out


def _dilate(m: np.ndarray) -> np.ndarray:
    """One step of dilation by the 4-neighbour cross (scipy.ndimage.binary_dilation's default)."""
    return m | _shift(m, 1, 0) | _shift(m, -1, 0) | _shift(m, 0, 1) | _shift(m, 0, -1)


def _erode(m: np.ndarray, ky: int = 3, kx: int = 3) -> np.ndarray:
    # scipy's convention: outside the grid counts as set for erosion's border (border_value=0 is the
    # default there, which clears the border); we follow scipy's default, the border cleared
    o = np.ones_like(m)
    for dy in range(-(ky // 2), ky - ky // 2):
        for dx in range(-(kx // 2), kx - kx // 2):
            o &= _shift(m, dy, dx)
    return o


def _dilate_k(m: np.ndarray, ky: int, kx: int) -> np.ndarray:
    o = np.zeros_like(m)
    for dy in range(-(ky // 2), ky - ky // 2):
        for dx in range(-(kx // 2), kx - kx // 2):
            o |= _shift(m, -dy, -dx)
    return o


def _closing(m, k=3):
    return _erode(_dilate_k(m, k, k), k, k)


def _opening(m, k=2):
    return _dilate_k(_erode(m, k, k), k, k)


def _label(m: np.ndarray) -> tuple[np.ndarray, int]:
    """Connected components, 4-connected (scipy.ndimage.label's default)."""
    lab = np.zeros(m.shape, dtype=np.int32)
    n = 0
    h, w = m.shape
    for y0, x0 in zip(*np.nonzero(m), strict=False):
        if lab[y0, x0]:
            continue
        n += 1
        stack = [(y0, x0)]
        lab[y0, x0] = n
        while stack:
            y, x = stack.pop()
            for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= yy < h and 0 <= xx < w and m[yy, xx] and not lab[yy, xx]:
                    lab[yy, xx] = n
                    stack.append((yy, xx))
    return lab, n


def _fill_holes(m: np.ndarray) -> np.ndarray:
    """Background not reachable from the border becomes foreground."""
    h, w = m.shape
    pad = np.zeros((h + 2, w + 2), dtype=bool)
    pad[1:-1, 1:-1] = m
    lab, _ = _label(~pad)
    outside = lab == lab[0, 0]
    return ~outside[1:-1, 1:-1]


def _runs_at_least(m: np.ndarray, n: int, axis: int) -> np.ndarray:
    """Pixels on a run of set pixels at least n long along `axis` (a binary opening with a 1 x n line)."""
    a = m if axis == 1 else m.T
    h, w = a.shape
    out = np.zeros_like(a)
    pad = np.zeros((h, w + 2), dtype=np.int8)
    pad[:, 1:-1] = a
    d = np.diff(pad, axis=1)
    for y in np.nonzero(a.any(axis=1))[0]:
        st = np.nonzero(d[y] == 1)[0]
        en = np.nonzero(d[y] == -1)[0]
        for s, e in zip(st, en, strict=False):
            if e - s >= n:
                out[y, s:e] = True
    return out if axis == 1 else out.T


def _distance_within(m: np.ndarray, d: int) -> np.ndarray:
    """Euclidean distance (in cells) from each cell to the nearest cell of the mask; d + 1 where that is
    more than d."""
    dist = np.where(m, 0.0, float(d + 1))
    for dy in range(-d, d + 1):
        for dx in range(-d, d + 1):
            r = (dy * dy + dx * dx) ** 0.5
            if 0 < r <= d:
                dist = np.where(_shift(m, dy, dx) & (dist > r), r, dist)
    return dist


# ---------------------------------------------------------------- regions


def _ocr_boxes(ocr: dict) -> list:
    out = []
    for k in ("lines", "figure_lines"):
        for ln in ocr.get(k) or []:
            for w in ln.get("words") or [ln]:
                if w.get("box"):
                    out.append(w["box"])
    return out


def find_regions(img, ocr: dict, target: int = 700) -> list[dict]:
    """Figure regions of a page (see the module's notes). `img`: a PIL image of the page. Each region:
    kind (panel, rules, table, textblock, photo, drawing), box ([x, y, w, h] in OCR coordinates), mask
    (cells, holes filled), cell (cell size in OCR units), textcov (share of its box covered by text)."""
    im = img.convert("RGB")
    W0, H0 = im.size
    f = max(1, int(round(min(W0, H0) / target)))
    if f > 1:
        im = im.reduce(f)
    a = np.asarray(im).astype(np.int16)
    g = a.mean(axis=2)
    sat = a.max(axis=2) - a.min(axis=2)
    h, w = g.shape
    paper = float(np.percentile(g, 97))
    ink = g < paper - 70
    nonpaper = (g < paper - 25) | (sat > 45)
    oW, oH = float(ocr.get("width") or W0), float(ocr.get("height") or H0)
    sx, sy = w / oW, h / oH
    tm = np.zeros_like(ink)
    for x, y, bw, bh in _ocr_boxes(ocr):
        p = bh * 0.15
        x0, y0 = max(0, int((x - p) * sx)), max(0, int((y - p) * sy))
        x1, y1 = min(w, int((x + bw + p) * sx) + 1), min(h, int((y + bh + p) * sy) + 1)
        tm[y0:y1, x0:x1] = True
    c = max(4, min(h, w) // 90)
    gh, gw = h // c, w // c
    if gh < 3 or gw < 3:
        return []

    def cells(m):
        return m[: gh * c, : gw * c].reshape(gh, c, gw, c).mean(axis=(1, 3))

    nt_ink = cells(ink & ~tm)
    npf = cells(nonpaper)
    tone = cells(nonpaper & ~ink & ~tm)
    core = (nt_ink > 0.03) | (tone > 0.35) | ((npf > 0.6) & (cells(tm) < 0.5))
    core = _closing(core, 3)
    core = _opening(core, 2)
    lab, n = _label(_dilate(core))
    regions = []
    for i in range(1, n + 1):
        cm = (lab == i) & core
        if cm.sum() < 10:
            continue
        ys, xs = np.nonzero(cm)
        cy0, cy1, cx0, cx1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        bw_c, bh_c = cx1 - cx0, cy1 - cy0
        if bw_c * bh_c < 0.012 * gw * gh or bw_c < 4 or bh_c < 3:
            continue
        ry0, ry1, rx0, rx1 = cy0 * c, cy1 * c, cx0 * c, cx1 * c
        sub_tm = tm[ry0:ry1, rx0:rx1]
        sub_np = nonpaper[ry0:ry1, rx0:rx1] & ~sub_tm
        sub_ink = (ink & ~tm)[ry0:ry1, rx0:rx1]
        vals = g[ry0:ry1, rx0:rx1][sub_np]
        kind = None
        if vals.size and sub_np.mean() > 0.4:
            med = np.median(vals)
            if np.mean(np.abs(vals - med) <= 12) >= 0.85 and np.median(sat[ry0:ry1, rx0:rx1][sub_np]) < 200:
                kind = "panel"
        if kind is None and sub_ink.sum() > 0:
            # ink that is long thin straight lines (rules, a grid, a frame)
            L = max(8, int(0.3 * min(sub_ink.shape)))
            hl = _runs_at_least(sub_ink, L, 1) & ~_runs_at_least(sub_ink, 6, 0)
            vl = _runs_at_least(sub_ink, L, 0) & ~_runs_at_least(sub_ink, 6, 1)
            onrule = (hl | vl).sum() / sub_ink.sum()
            tonef = (nonpaper & ~ink & ~tm)[ry0:ry1, rx0:rx1].mean()
            if onrule > 0.5 and tonef < 0.15:
                kind = "table" if sub_tm.mean() > 0.12 else "rules"
        if kind is None:
            tonef = (nonpaper & ~tm)[ry0:ry1, rx0:rx1].mean()
            colorf = (sat[ry0:ry1, rx0:rx1] > 45).mean()
            kind = "photo" if (tonef > 0.45 or colorf > 0.25) else "drawing"
            if kind == "drawing" and sub_tm.mean() > 0.35:
                kind = "textblock"
        regions.append(
            {
                "kind": kind,
                "mask": _dilate(_fill_holes(cm)),
                "cell": (c / sx, c / sy),
                "box": [rx0 / sx, ry0 / sy, (rx1 - rx0) / sx, (ry1 - ry0) / sy],
                "textcov": float(sub_tm.mean()),
            }
        )
    return regions


def _frac_in(box, r) -> float:
    """Share of a box that lies in a region's mask (sampled on a 7 x 3 grid of points)."""
    x, y, w, h = box
    cx, cy = r["cell"]
    m = r["mask"]
    xs = np.linspace(x, x + w, 9)[1:-1] / cx
    ys = np.linspace(y, y + h, 5)[1:-1] / cy
    xi = np.clip(xs.astype(int), 0, m.shape[1] - 1)
    yi = np.clip(ys.astype(int), 0, m.shape[0] - 1)
    ok = (xs < m.shape[1])[None, :] & (ys < m.shape[0])[:, None]
    return float((m[np.ix_(yi, xi)] & ok).mean())


# ---------------------------------------------------------------- lines

NEAR_CELLS = 4
_CAPTION = re.compile(
    r"(?i)^\s*(fig(ure)?\.?\s*\d|table\s*\d|chart\s*\d|source|photo|credit|courtesy|©|\(c\)|chapter|part\s+\w+$)"
)
_FOLIO = re.compile(r"[•\-–_ ]*\d{1,3}[ l.]*")


def candidates(lines: list[dict], regions: list[dict], W: float, H: float) -> list[dict | None]:
    """For each line ({box, text}): None, or how it sits by a figure: flag (inside, near, cluster), the
    region, frac (share inside it) and the facts the rule weighs."""
    figs = [r for r in regions if r["kind"] in ("photo", "drawing")]
    if not figs:
        return [None] * len(lines)
    dists = [_distance_within(r["mask"], NEAR_CELLS) for r in figs]
    boxes = [ln["box"] for ln in lines]
    texts = [(ln.get("text") or "").strip() for ln in lines]
    hs = sorted(b[3] for b in boxes if b[3] > 0)
    lh = hs[len(hs) // 2] if hs else 20
    # lines stacked into blocks: vertically close, overlapping across
    n = len(lines)
    par = list(range(n))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    for i in range(n):
        bi = boxes[i]
        for j in range(i + 1, n):
            bj = boxes[j]
            gap = max(bj[1] - (bi[1] + bi[3]), bi[1] - (bj[1] + bj[3]))
            ov = min(bi[0] + bi[2], bj[0] + bj[2]) - max(bi[0], bj[0])
            if gap < 0.8 * lh and ov > 0.3 * min(bi[2], bj[2]):
                par[find(i)] = find(j)
    blk = [find(i) for i in range(n)]
    blk_n: dict[int, int] = {}
    blk_w: dict[int, int] = {}
    for i in range(n):
        blk_n[blk[i]] = blk_n.get(blk[i], 0) + 1
        blk_w[blk[i]] = blk_w.get(blk[i], 0) + len(texts[i].split())
    out: list[dict] = []
    for i, ((x, y, w, h), t) in enumerate(zip(boxes, texts, strict=False)):
        best: tuple[float, dict | None, float] = (0.0, None, 99.0)
        for fig, dt in zip(figs, dists, strict=False):
            fr = _frac_in((x, y, w, h), fig)
            cx, cy = fig["cell"]
            x0, x1 = max(0, int(x / cx)), min(dt.shape[1], int((x + w) / cx) + 1)
            y0, y1 = max(0, int(y / cy)), min(dt.shape[0], int((y + h) / cy) + 1)
            d = float(dt[y0:y1, x0:x1].min()) if x1 > x0 and y1 > y0 else 99.0
            if (fr, -d) > (best[0], -best[2]):
                best = (fr, fig, d)
        fr, r, d = best
        nw = len(t.split())
        para = blk_w[blk[i]] >= 9 or blk_n[blk[i]] >= 3
        margin = y < 0.06 * H or y + h > 0.95 * H
        folio = bool(_FOLIO.fullmatch(t))
        flag = None
        if r is not None and fr >= 0.6 and not (margin and folio):
            flag = "inside"
        elif r is not None and d <= NEAR_CELLS and nw <= 5 and w < 0.3 * W and not para and not margin and not folio:
            flag = "near"
        short = nw <= 4 and w < 0.25 * W and not para and not margin and not folio
        out.append(
            {
                "flag": flag,
                "region": r if flag else None,
                "frac": fr,
                "nwords": nw,
                "short": short,
                "hr": h / max(lh, 1e-6),
            }
        )
    # callouts on leader lines: 3 or more short lone lines round one figure (its box grown by 12% of the page)
    for r in figs:
        x, y, w, h = r["box"]
        gx, gy = 0.12 * W, 0.12 * H
        mem = [
            k
            for k, o in enumerate(out)
            if o["short"]
            and o["flag"] is None
            and boxes[k][0] >= x - gx
            and boxes[k][0] + boxes[k][2] <= x + w + gx
            and boxes[k][1] >= y - gy
            and boxes[k][1] + boxes[k][3] <= y + h + gy
        ]
        near = sum(
            1 for o in out if o["flag"] == "near" and o["region"] is not None and o["region"]["kind"] == r["kind"]
        )
        if len(mem) + near >= 3:
            for k in mem:
                out[k]["flag"] = "cluster"
                out[k]["region"] = r
    return [o if o["flag"] else None for o in out]


def caption_like(text: str, nwords: int, hr: float) -> bool:
    """A line that reads as a caption, a credit, a figure's number or a heading rather than a label."""
    t = (text or "").strip()
    return nwords >= 6 or t.endswith(".") or bool(_CAPTION.match(t)) or hr >= 1.45


def figure_lines_to_move(ocr: dict, img) -> list[dict]:
    """The lines of `ocr['lines']` printed in a figure of the page (see the module's notes)."""
    lines = [ln for ln in ocr.get("lines", []) if ln.get("box") and (ln.get("text") or "").strip()]
    if not lines:
        return []
    regions = find_regions(img, ocr)
    if not any(r["kind"] in ("photo", "drawing") for r in regions):
        return []
    W = float(ocr.get("width") or img.size[0])
    H = float(ocr.get("height") or img.size[1])
    cand = candidates(lines, regions, W, H)
    soft = [fl["box"] for fl in ocr.get("figure_lines", []) if fl.get("box") and not fl.get("dropped")]
    confirmed: dict[int, bool] = {}
    moved = []
    for ln, c in zip(lines, cand, strict=False):
        if c is None:
            continue
        r = c["region"]
        if id(r) not in confirmed:
            confirmed[id(r)] = any(_frac_in(b, r) >= 0.5 for b in soft)
        cap = caption_like(ln["text"], c["nwords"], c["hr"])
        if confirmed[id(r)]:
            ok = not cap or (c["flag"] == "inside" and c["nwords"] < 6)
        else:
            x, y, w, h = ln["box"]
            ry, rh = r["box"][1], r["box"][3]
            level = ry <= y + h / 2 <= ry + rh
            ok = not cap and r["textcov"] < 0.2 and (c["flag"] == "inside" or level)
        if ok:
            moved.append(ln)
    return moved
