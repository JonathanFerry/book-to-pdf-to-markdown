"""Clean pages of a scanned book (decided 2026-12-03): a scan should read like a born-digital PDF
(e.g. a scanned workbook or manual): white paper, straight lines of text, nothing of the scanner's edge or what
lay under the page, the text block centred on pages of one size with running heads at one height.

Each page is evened out (the paper's own shade divided away, then stretched to white), cleared of solid
dark bands along its edges (a scanner's lid, a gutter's shadow), straightened by the angle that makes its
lines of text sharpest, unwarped where its lines bow toward the spine (a photographed page, a book pressed
on a scanner), and cut to its text block. The book is then laid out again: every block on a
page of the book's usual size, centred across, its top at the book's usual top margin.

The page's own content is never redrawn: pictures, handwriting and stray marks inside the text block stay
as scanned."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

INK = 140


def whiten(a: np.ndarray) -> np.ndarray:
    """Even the background: divide by the paper's shade (a wide max-then-blur), then paper -> white."""
    im = Image.fromarray(a)
    bg = np.asarray(im.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.GaussianBlur(25))).astype(float)
    out = np.clip(a.astype(float) / np.maximum(bg, 1) * 255, 0, 255)
    out = np.clip((out - 40) * 255 / (235 - 40), 0, 255)
    return out.astype(np.uint8)


def clear_edges(a: np.ndarray, frac: float = 0.06, dens: float = 0.6) -> np.ndarray:
    """Solid dark bands along an edge (a scanner's lid, a shadow, a table under the page): whitened.
    Text near an edge is far less dense than a band, so a running head or a column's first letters stay."""
    a = a.copy()
    h, w = a.shape
    m = a < INK
    for axis in (0, 1):
        n = w if axis == 0 else h
        prof = m.mean(axis=axis)
        lim = int(n * frac)
        for side in (0, 1):
            idx = range(lim) if side == 0 else range(n - 1, n - 1 - lim, -1)
            # the band runs in from the edge itself (a lighter row or two inside it allowed): a thick rule
            # printed near the edge, with the page's own text beyond it, is not one
            last, light = None, 0
            for k in idx:
                if prof[k] > dens:
                    last, light = k, 0
                else:
                    light += 1
                    if light > 2:
                        break
            if last is not None:
                sl = slice(0, last + 3) if side == 0 else slice(max(0, last - 2), n)
                if axis == 0:
                    a[:, sl] = 255
                else:
                    a[sl, :] = 255
    return a


def skew_angle(a: np.ndarray, rng: float = 3.0, step: float = 0.1) -> float:
    """The rotation (degrees) that makes the rows of text sharpest: the largest change between
    neighbouring rows' ink."""
    small = Image.fromarray(a).resize((max(1, a.shape[1] // 3), max(1, a.shape[0] // 3)))
    best, score = 0.0, -1.0
    for d in np.arange(-rng, rng + 1e-9, step):
        r = np.asarray(small.rotate(float(d), resample=Image.BILINEAR, fillcolor=255))
        p = (r < INK).sum(1).astype(float)
        s = float(((p[1:] - p[:-1]) ** 2).sum())
        if s > score:
            best, score = float(d), s
    return round(best, 2)


def _line_period(prof: np.ndarray) -> float | None:
    """The spacing of lines of text, from the profile's autocorrelation (its first peak)."""
    p = prof - prof.mean()
    if not p.any():
        return None
    ac = np.correlate(p, p, "full")[len(p) - 1 :]
    ac = ac / (ac[0] or 1)
    for k in range(4, min(len(ac) - 1, 400)):
        if ac[k] > 0.2 and ac[k] >= ac[k - 1] and ac[k] >= ac[k + 1]:
            return float(k)
    return None


def _rel_shift(p: np.ndarray, q: np.ndarray, lim: int) -> tuple[int, float]:
    """k that best lines q up with p: q(y + k) ~ p(y), and how alike the two are there (0-1)."""
    best, score = 0, -np.inf
    p = p - p.mean()
    q = q - q.mean()
    n = len(p)
    for k in range(-lim, lim + 1):
        a = p[max(0, -k) : n - max(0, k)]
        b = q[max(0, k) : n - max(0, -k)] if k >= 0 else q[0 : n + k]
        if len(a) != len(b) or not len(a):
            continue
        sc = float((a * b).sum())
        if sc > score:
            best, score = k, sc
    den = float(np.sqrt((p * p).sum() * (q * q).sum())) or 1.0
    return best, score / den


def warp_shifts(a: np.ndarray, strips: int = 16, bands: int = 3):
    """Per band of rows, the vertical shift (px) of the text at each column: lines that bow toward a
    book's spine (a photographed or face-down-scanned page) shift smoothly across the page. A band whose
    shifts don't follow a smooth curve (columns set at their own heights, a picture) gets none.
    Returns (band_centres, shifts[bands][W]) or None when nothing is bent."""
    h, w = a.shape
    m = (a < INK).astype(float)
    sw = w // strips
    centres_x = np.array([(i + 0.5) * sw for i in range(strips)])
    out, centres_y, curv = [], [], []
    for bi in range(bands):
        y0, y1 = bi * h // bands, (bi + 1) * h // bands
        profs = [m[y0:y1, i * sw : (i + 1) * sw].sum(1) for i in range(strips)]
        inked = [p.sum() > 0.02 * sw * (y1 - y0) * 0.05 for p in profs]
        per = _line_period(sum(profs))
        shifts = np.full(strips, np.nan)
        if per and sum(inked) >= strips // 2:
            lim = max(1, int(per * 0.45))
            mid = strips // 2
            while mid < strips and not inked[mid]:
                mid += 1
            if mid < strips:
                shifts[mid] = 0.0
                for rng in (range(mid + 1, strips), range(mid - 1, -1, -1)):
                    prev = mid
                    for i in rng:
                        if not inked[i]:
                            continue
                        k, sim = _rel_shift(profs[prev], profs[i], lim)
                        if sim < 0.6:
                            # not the same lines (another column set at its own heights, a picture, a
                            # strip that only grazes the text): left unmeasured
                            continue
                        shifts[i] = shifts[prev] + k
                        prev = i
        ok = ~np.isnan(shifts)
        row = np.zeros(w)
        if ok.sum() >= max(5, strips // 2):
            xs, ys = centres_x[ok], shifts[ok]
            c = np.polyfit(xs, ys, 2)
            fit = np.polyval(c, xs)
            resid = float(np.sqrt(((fit - ys) ** 2).mean()))
            curve = np.polyval(c, np.arange(w))
            span = float(fit.max() - fit.min())
            # a smooth bow of a few pixels or more; the straight part of it was the page's tilt (already
            # taken out) and is kept out here too
            lin = np.polyfit(xs, ys, 1)
            bow = float(np.abs(fit - np.polyval(lin, xs)).max())
            if resid <= 1.5 and span >= 2 and bow >= 1.5:
                row = curve - curve[w // 2]
                curv.append(np.sign(c[0]))
        out.append(row)
        centres_y.append((y0 + y1) / 2)
    # a page bows the same way down its whole height: at least two bands, one direction
    if len(curv) < 2 or len(set(curv)) > 1:
        return None
    return np.array(centres_y), np.array(out)


def dewarp(a: np.ndarray):
    """Lines bowed toward the spine set straight: each column moved up or down by its band's curve.
    Returns (image, largest shift in px)."""
    ws = warp_shifts(a)
    if ws is None:
        return a, 0.0
    cy, rows = ws
    h, w = a.shape
    yy = np.arange(h)
    # the shift at every pixel: across the bands, linearly by row
    D = np.empty((h, w))
    for x in range(0, w):
        D[:, x] = np.interp(yy, cy, rows[:, x])
    src = np.clip(yy[:, None] + D, 0, h - 1)
    y0 = np.floor(src).astype(int)
    f = src - y0
    y1 = np.minimum(y0 + 1, h - 1)
    af = a.astype(float)
    cols = np.arange(w)[None, :]
    out = af[y0, cols] * (1 - f) + af[y1, cols] * f
    return out.astype(np.uint8), float(np.abs(rows).max())


def _thin(m: np.ndarray, gap: int = 4) -> np.ndarray:
    """Ink at a row with paper `gap` rows above and below it: the trace of a printed rule, a box's border
    or a table line, not the body of a letter."""
    t = np.zeros_like(m)
    t[gap:-gap] = m[gap:-gap] & ~m[: -2 * gap] & ~m[2 * gap :]
    return t


def rule_tracks(m: np.ndarray, min_span: float = 0.3):
    """Printed horizontal rules and borders on a page (m: ink mask): each as samples [(x, y)] along it.
    A rule is a thin line found in band after band across at least `min_span` of the page, never moving
    more than 3 px between neighbouring bands, nearly level overall (a chart's data line climbs)."""
    h, w = m.shape
    t = _thin(m)
    bw = max(16, w // 40)
    peaks = []
    for x0 in range(0, w - bw + 1, bw):
        sv = t[:, x0 : x0 + bw].sum(1)
        on = np.flatnonzero(sv >= 0.45 * bw)
        groups, cur = [], []
        for y in on:
            if cur and y - cur[-1] > 1:
                groups.append(cur)
                cur = []
            cur.append(int(y))
        if cur:
            groups.append(cur)
        peaks.append((x0 + bw / 2.0, [float(np.mean(g)) for g in groups if len(g) <= 6]))
    tracks = []
    for x, ys in peaks:
        for y in ys:
            best = None
            for tr in tracks:
                lx, ly = tr[-1]
                if (
                    0 < x - lx <= 2 * bw + 1
                    and abs(y - ly) <= 3
                    and (best is None or abs(y - ly) < abs(best[-1][1] - y))
                ):
                    best = tr
            if best is not None and best[-1][0] < x:
                best.append((x, y))
            else:
                tracks.append([(x, y)])
    out = []
    for tr in tracks:
        if len(tr) < 6 or tr[-1][0] - tr[0][0] < min_span * w:
            continue
        xs = np.array([p[0] for p in tr])
        ys = np.array([p[1] for p in tr])
        slope = np.polyfit(xs, ys, 1)[0]
        if abs(np.degrees(np.arctan(slope))) > 1.2:
            continue
        if not (0.018 * h <= ys.mean() <= 0.982 * h):
            continue  # the scan's own page edge, not something printed
        out.append(tr)
    return out


def _field(tracks, n_across: int, n_along: int, taper: float = 60.0, reach: float = 30.0) -> np.ndarray:
    """Displacement across the lines (rows x columns, for horizontal rules) that sets each rule straight at
    its mean height, fading out within `reach` px of it: the rule is set straight where it is, and text
    beside it, straight already, is not carried along (a crooked frame squared by moving everything
    inside it slanted the text it held). Along a rule's length it applies only where the
    rule runs, tapering off past its ends."""
    field = np.zeros((n_across, n_along), dtype=np.float32)
    along = np.arange(n_along, dtype=np.float32)
    across = np.arange(n_across, dtype=np.float32)
    for tr in tracks:
        xs = np.array([p[0] for p in tr])
        ys = np.array([p[1] for p in tr])
        ys_s = np.convolve(
            np.pad(ys, 1, mode="edge"), np.ones(3) / 3, mode="valid"
        )  # a dash's wobble is not the page's
        mu = float(ys_s.mean())
        dev = np.interp(along, xs, ys_s - mu) * np.clip(
            1.0 - np.maximum(xs[0] - along, along - xs[-1]) / taper, 0.0, 1.0
        )
        w = np.clip(1.0 - np.abs(across - mu) / reach, 0.0, 1.0)
        # where two rules' reaches overlap, the nearer one wins
        near = w[:, None] * dev[None, :]
        field = np.where(np.abs(near) > np.abs(field), near, field)
    return field


def straighten_rules(a: np.ndarray):
    """Printed rules, borders and table lines set straight (decided 2026-12-03: a box round a portrait
    that wasn't a rectangle): horizontal ones by moving the pixels near them up or down, vertical ones
    sideways; the text between them stays where it is. Returns (image, largest move px)."""
    m = a < INK
    h, w = a.shape
    hz = rule_tracks(m)
    vt = rule_tracks(m.T)  # samples (row, column): along the rule, across it
    big = max([max(abs(p[1] - np.mean([q[1] for q in tr])) for p in tr) for tr in hz + vt] or [0.0])
    if big < 1.5 or big > 25:
        return a, 0.0
    dy = _field(hz, h, w)  # rows x cols
    dx = _field(vt, w, h).T  # (cols x rows) -> rows x cols
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    sy = np.clip(yy + dy, 0, h - 1)
    sx = np.clip(xx + dx, 0, w - 1)
    y0 = np.floor(sy).astype(int)
    x0 = np.floor(sx).astype(int)
    y1 = np.minimum(y0 + 1, h - 1)
    x1 = np.minimum(x0 + 1, w - 1)
    fy = sy - y0
    fx = sx - x0
    af = a.astype(np.float32)
    out = (
        af[y0, x0] * (1 - fx) * (1 - fy)
        + af[y0, x1] * fx * (1 - fy)
        + af[y1, x0] * (1 - fx) * fy
        + af[y1, x1] * fx * fy
    )
    return out.astype(np.uint8), float(big)


def _main_run(prof: np.ndarray, gap: int):
    on = np.where(prof > 0)[0]
    if not len(on):
        return None
    runs, s = [], on[0]
    for x, y in zip(on[:-1], on[1:], strict=False):
        if y - x > gap:
            runs.append((s, x + 1))
            s = y
    runs.append((s, on[-1] + 1))
    tot = prof.sum()
    keep = [r for r in runs if prof[r[0] : r[1]].sum() > 0.01 * tot]
    return (keep[0][0], keep[-1][1]) if keep else None


def content_box(a: np.ndarray):
    """(x0, y0, x1, y1) of the page's text block: specks and stray marks cut off by a wide margin left out."""
    m = a < INK
    r, c = m.sum(1), m.sum(0)
    # a thin mark at the very top or bottom (a scanner's corner, at most 3 rows), cut off from the page
    # by blank rows: not part of the text block
    lim = max(1, a.shape[0] // 50)
    for rows in (range(lim), range(a.shape[0] - 1, a.shape[0] - 1 - lim, -1)):
        on = [k for k in rows if r[k] > 0]
        if on and abs(on[-1] - on[0]) < 3:
            beyond = on[-1] + (1 if rows.step == 1 else -1) * 5
            span = range(on[-1], beyond, 1 if rows.step == 1 else -1)
            if all(0 <= k < a.shape[0] and r[k] == 0 for k in list(span)[1:]):
                r = r.copy()
                for k in on:
                    r[k] = 0
    rr = _main_run(np.where(r > 3, r, 0), gap=int(a.shape[0] * 0.04))
    cc = _main_run(np.where(c > 3, c, 0), gap=int(a.shape[1] * 0.03))
    if not rr or not cc:
        return None
    return int(cc[0]), int(rr[0]), int(cc[1]), int(rr[1])


def clear_hairlines(a: np.ndarray, frac: float = 0.01, cover: float = 0.5) -> np.ndarray:
    """The scan's own border: a hairline at the glass's edge, inked along most of the page's side. Only
    such rows and columns within 1% of an edge are whitened: a running head that touches the edge (a
    tight scan) is not a hairline and keeps its letters."""
    a = a.copy()
    h, w = a.shape
    m = a < INK
    bh, bw = max(1, h // 100), max(1, w // 100)

    def edge_like(v: np.ndarray) -> bool:
        # inked along most of the side, or in one unbroken stretch far longer than any letter (a broken
        # or partial edge line)
        if v.mean() > cover:
            return True
        if not v.any():
            return False
        d = np.diff(np.concatenate(([0], v.astype(np.int8), [0])))
        runs = np.flatnonzero(d == -1) - np.flatnonzero(d == 1)
        return int(runs.max()) > 0.08 * len(v)

    for r in list(range(bh)) + list(range(h - bh, h)):
        if edge_like(m[r]):
            a[r, :] = 255
    for c in list(range(bw)) + list(range(w - bw, w)):
        if edge_like(m[:, c]):
            a[:, c] = 255
    return a


def clear_edge_strays(a: np.ndarray, frac: float = 0.03, gap: int = 10) -> np.ndarray:
    """A scanner's edge left as a dashed or slanting line along the top or bottom: the rows
    nearest the edge, cut off from the page by `gap` blank rows, inked across more than half the width
    but thinly in every row. A page number (narrow) or a footer line of text (dense) is kept."""
    a = a.copy()
    h, w = a.shape
    m = a < INK
    inked = m.sum(1)
    inked = np.where(inked <= 2, 0, inked)  # a pixel or two (the end of an edge line) is not a bridge
    lim = max(1, int(h * frac))
    for rows in (list(range(lim)), list(range(h - 1, h - 1 - lim, -1))):
        group, blank = [], 0
        for r in rows:
            if inked[r]:
                if group and blank >= gap:
                    break
                group.append(r)
                blank = 0
            elif group:
                blank += 1
        if not group:
            continue
        # it must be cut off from the page: blank rows beyond it
        nxt = rows[-1] + (1 if rows[0] == 0 else -1)
        beyond = range(min(group[-1], nxt), max(group[-1], nxt) + 1)
        if any(inked[r] for r in beyond if 0 <= r < h and abs(r - group[-1]) > 0 and abs(r - group[-1]) <= gap):
            continue
        cols = np.flatnonzero(m[min(group) : max(group) + 1].any(0))
        wide = len(cols) and (cols[-1] - cols[0]) > 0.5 * w
        thin = max(inked[r] for r in group) < 0.12 * w
        # made of long strokes, as a line is: even the clipped bottoms of a running head's letters break
        # into short pieces (a running head such as "The Long Harbour 49")
        runs = []
        for r in group:
            d = np.diff(np.concatenate(([0], m[r].astype(np.int8), [0])))
            runs.extend((np.flatnonzero(d == -1) - np.flatnonzero(d == 1)).tolist())
        long_strokes = bool(runs) and float(np.median(runs)) >= 0.02 * w
        if wide and thin and long_strokes:
            a[min(group) : max(group) + 1, :] = 255
    return a


def is_colour(rgb: np.ndarray) -> bool:
    """A page printed in colour: a twentieth of it or more clearly coloured (not the grey or cream of
    paper and ink)."""
    spread = rgb.max(axis=2) - rgb.min(axis=2)
    return float((spread > 25).mean()) > 0.05


def clean_page(a: np.ndarray):
    a = clear_edges(whiten(a))
    a = clear_edge_strays(clear_hairlines(a))
    # a page with too little ink to set lines by (a blank page, specks) is not turned
    ang = skew_angle(a) if (a < INK).mean() > 0.005 else 0.0
    if abs(ang) >= 0.1:
        a = np.asarray(Image.fromarray(a).rotate(ang, resample=Image.BICUBIC, fillcolor=255))
        a = clear_edges(a)
    a, ruled = straighten_rules(a)
    a, warp = dewarp(a)
    return a, ang, content_box(a), max(warp, ruled)


def clean_book(srcs: list[Path], dsts: list[Path], bitonal: bool = False) -> dict:
    """Clean every page and lay the book out again on pages of one size. Returns a report.
    bitonal: the scan is black and white only (a 1-bit PDF): pages are kept that way, so they are stored
    losslessly instead of as a JPEG of resampling's greys."""
    done, warped, kept = [], [], set()
    for i, s in enumerate(srcs):
        with Image.open(s) as im:
            rgb = np.asarray(im.convert("RGB").resize((max(1, im.width // 4), max(1, im.height // 4))), dtype=np.int16)
            gray = np.asarray(im.convert("L"))
        if is_colour(rgb):
            kept.add(i)  # a colour page (a cover, a photo plate) stays exactly as scanned
            done.append((gray, 0.0, None))
            continue
        a, ang, box, warp = clean_page(gray)
        done.append((a, ang, box))
        if warp:
            warped.append(round(warp, 1))
    H = int(np.median([a.shape[0] for k, (a, _, _) in enumerate(done) if k not in kept] or [1]))
    W = int(np.median([a.shape[1] for k, (a, _, _) in enumerate(done) if k not in kept] or [1]))

    # the usual top margin: from pages whose block fills most of the page (body text, not a short page)
    def full(a, b):
        return b and (b[3] - b[1]) > 0.6 * a.shape[0]

    tops = [b[1] for k, (a, _, b) in enumerate(done) if k not in kept and full(a, b)]
    top = int(np.median(tops)) if tops else None
    report = {
        "pages": len(done),
        "size": [W, H],
        "top": top,
        "straightened": 0,
        "max_angle": 0.0,
        "blank": 0,
        "centred_vertically": 0,
        "unwarped": len(warped),
        "colour_kept": 0,
        "max_warp_px": max(warped, default=0.0),
        "bitonal": bitonal,
    }
    report["colour_kept"] = len(kept)
    for k, ((a, ang, box), d) in enumerate(zip(done, dsts, strict=False)):
        if k in kept:
            d.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(srcs[k]) as im:
                im.convert("RGB").save(d)
            continue
        page = Image.new("L", (W, H), 255)
        if abs(ang) >= 0.1:
            report["straightened"] += 1
            report["max_angle"] = max(report["max_angle"], abs(ang))
        if box:
            x0, y0, x1, y1 = box
            bw, bh = min(x1 - x0, W), min(y1 - y0, H)
            blk = Image.fromarray(a[y0 : y0 + bh, x0 : x0 + bw])
            px = (W - bw) // 2
            if top is not None and full(a, box) and top + bh <= H:
                py = top
            elif not full(a, box) and y0 + bh <= H:
                py = y0  # a short page (a portrait, a part title) keeps its place on the page
            else:
                py = (H - bh) // 2
                report["centred_vertically"] += 1
            page.paste(blk, (px, py))
        else:
            report["blank"] += 1
        d.parent.mkdir(parents=True, exist_ok=True)
        if bitonal:
            page = page.point(lambda v: 255 if v >= 128 else 0).convert("1")
        page.save(d)
    return report
