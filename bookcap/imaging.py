"""Image validation and comparison.

Why not upstream's dHash: upstream compares screens with a 9×8 grayscale dHash
and calls two screens "the same" at Hamming distance ≤ 5 of 64 bits. On a page
of body text, a 9×8 thumbnail is close to uniform grey, so two *different*
text pages can fall inside that threshold. Three such false matches in a row
end the capture and delete the last three captured pages (see
docs/upstream-audit.md, measured on real book pages). This module instead uses:

* `content_signature`: a 64×64 grayscale thumbnail of the content region —
  equality is judged by mean absolute difference, which distinguishes two text
  pages easily while tolerating antialiasing jitter;
* exact sha256 of decoded pixels for "byte-identical" checks;
* ink / blankness statistics for loading screens, blank pages and protected
  (black) windows;
* Laplacian variance for blur in photographs.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 300_000_000


class ImageInvalid(Exception):
    pass


def is_cut_off(path: Path | str) -> bool:
    """True for a JPEG or PNG that ends before its picture does, as after an interrupted copy. macOS opens such
    a file without an error and leaves the rest of the picture empty. It refuses the other photo formats."""
    try:
        im = Image.open(path)
    except (OSError, SyntaxError, ValueError):
        return False  # not a picture Pillow knows, such as HEIC
    with im:
        if im.format not in ("JPEG", "MPO", "PNG"):
            return False
        try:
            im.load()
        except (OSError, SyntaxError, ValueError):
            return True
    return False


def is_complete_image(path: Path | str) -> bool:
    """True when `path` is a whole, readable image file. A run stopped while an image was being written
    (killed, crashed, power lost, timed out) can leave a cut-off file behind; callers that reuse earlier
    work check with this and make the image again instead of trusting that the file exists."""
    try:
        with Image.open(path) as im:
            im.verify()  # walks every chunk and checks its checksum, without decoding the pixels
        return True
    except (OSError, SyntaxError, ValueError):
        return False


def partial_path(dst: Path | str) -> Path:
    """Where an image is written before it is moved onto `dst`: same folder (so the move is atomic), a
    hidden name no `page_*` glob matches, and the same extension (so the writer picks the same format)."""
    dst = Path(dst)
    return dst.with_name(f".{dst.stem}.partial{dst.suffix}")


def save_image_atomic(im: Image.Image, dst: Path | str, **kwargs) -> None:
    """Save `im` to `dst` through a temporary file and a rename, so `dst` is either the old file or the
    whole new image, never a cut-off one."""
    import os

    dst = Path(dst)
    tmp = partial_path(dst)
    try:
        im.save(tmp, **kwargs)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass
class ImageStats:
    width: int
    height: int
    mean: float  # 0..255
    std: float
    ink_fraction: float  # fraction of "dark on light" pixels in the content region
    dark_fraction: float  # fraction of near-black pixels (protected/black window detector)
    pixel_sha256: str

    @property
    def blank(self) -> bool:
        """Visually empty page (uniform), e.g. a white loading screen or a blank page."""
        return self.std < 3.0 or self.ink_fraction < 0.0008

    @property
    def black(self) -> bool:
        return self.dark_fraction > 0.97


def load_gray(path: Path | str, crop: tuple[float, float, float, float] | None = None) -> np.ndarray:
    """Decode an image fully (raises ImageInvalid on truncation/corruption) and return grayscale."""
    try:
        with Image.open(path) as im:
            im.load()  # forces full decode -> truncated files raise here
            im = ImageOps.exif_transpose(im) if im.format in ("JPEG", "MPO", "TIFF") else im
            g = im.convert("L")
    except Exception as e:  # PIL raises many types for bad data
        raise ImageInvalid(f"{Path(path).name}: {type(e).__name__}: {e}") from e
    if crop:
        w, h = g.size
        ln, t, r, b = crop
        g = g.crop((int(ln * w), int(t * h), int(r * w), int(b * h)))
    return np.asarray(g, dtype=np.uint8)


def stats(arr: np.ndarray) -> ImageStats:
    a = arr.astype(np.float32)
    mean = float(a.mean())
    std = float(a.std())
    # "Ink" relative to the page background: pixels much darker than the median.
    bg = float(np.median(a))
    ink = float(((bg - a) > 60).mean()) if bg > 100 else float(((a - bg) > 60).mean())
    dark = float((a < 16).mean())
    return ImageStats(arr.shape[1], arr.shape[0], mean, std, ink, dark, hashlib.sha256(arr.tobytes()).hexdigest())


def signature(arr: np.ndarray, size: int = 64) -> np.ndarray:
    im = Image.fromarray(arr).resize((size, size), Image.Resampling.BOX)
    return np.asarray(im, dtype=np.float32)


def content_signature(path: Path | str, crop=None, size: int = 64) -> np.ndarray:
    return signature(load_gray(path, crop), size)


def sig_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute difference of two signatures, in grey levels (0..255)."""
    return float(np.abs(a - b).mean())


# Thresholds in grey levels on the 64x64 signature. Calibrated in
# tests/test_imaging.py on rendered text pages: distinct pages of body text
# differ by > 4; re-captures of the same static screen differ by < 0.3.
SAME_SCREEN = 0.6
DIFFERENT_SCREEN = 2.0


def dhash64(arr: np.ndarray) -> int:
    """Upstream's 9x8 dHash, kept only to reproduce the upstream failure in tests."""
    im = Image.fromarray(arr).resize((9, 8), Image.Resampling.LANCZOS)
    a = np.asarray(im, dtype=np.int16)
    bits = (a[:, :-1] > a[:, 1:]).flatten()
    v = 0
    for i, bit in enumerate(bits):
        if bit:
            v |= 1 << i
    return v


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def save_page_from_capture(src, dst, crop=None, blank=True, aspect: float | None = None) -> None:
    """Page image for OCR and the PDF from a window capture: transparent window corners flattened onto
    white, and the reader's chrome outside the profile's content crop removed. With blank=True (the
    default) the chrome is painted white instead of cut off, so the page keeps the reader's own margins
    (the running title above the text becomes top padding, as in the reader). Written atomically."""
    import os
    from pathlib import Path

    from PIL import ImageDraw

    with Image.open(src) as im:
        im.load()
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        flat = Image.alpha_composite(bg, rgba).convert("RGB")
        if crop:
            w, h = flat.size
            ln, t, r, b = crop
            box = (int(ln * w), int(t * h), int(r * w), int(b * h))
            if blank:
                d = ImageDraw.Draw(flat)
                for rect in ((0, 0, w, box[1]), (0, box[3], w, h), (0, 0, box[0], h), (box[2], 0, w, h)):
                    if rect[2] > rect[0] and rect[3] > rect[1]:
                        d.rectangle((rect[0], rect[1], rect[2] - 1, rect[3] - 1), fill=(255, 255, 255))
            else:
                flat = flat.crop(box)
        if aspect:
            # Pad with white to an exact page shape (width / height): sideways centred, or at the bottom.
            w, h = flat.size
            tw, th = (int(round(h * aspect)), h) if w / h < aspect else (w, int(round(w / aspect)))
            if (tw, th) != (w, h):
                canvas = Image.new("RGB", (tw, th), (255, 255, 255))
                canvas.paste(flat, ((tw - w) // 2, 0))
                flat = canvas
        dst = Path(dst)
        tmp = dst.with_name(f".{dst.name}.tmp.png")
        flat.save(tmp, format="PNG")
        os.replace(tmp, dst)


# Highlight fill colours as Apple Books draws them on a white page (measured from captures). Only these
# are cleaned; any other tint is left in place and reported with its colour, so a publisher's own
# coloured box is never repainted. Add a colour here once it has been seen in a real capture.
BOOKS_HIGHLIGHTS = {
    "yellow": (249, 221, 74),
    # two yellow highlights over each other: the yellow multiplied by itself (seen as (244, 192, 22))
    "yellow twice": (243, 191, 21),
}


def _runs_longest(mask_rows: np.ndarray) -> list[int]:
    out = []
    for row in mask_rows:
        if not row.any():
            continue
        d = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
        out.append(int((np.where(d == -1)[0] - np.where(d == 1)[0]).max()))
    return out


def _undo_multiply(rgb, out, y0, y1, x0, x1, colours, white, stats) -> bool:
    """A highlight over a black-and-white picture (a worksheet stored as an image) multiplies its greys by
    the highlight colour: dividing by the colour gives the grey back, and the three channels agreeing is
    the proof it was grey. Applied only when that holds for nearly all non-white pixels of the band."""
    judged = ~white
    if not judged.any():
        return False
    for col in colours:
        hc = np.array(col, dtype=np.float32)
        rec = rgb[y0:y1, x0:x1] / hc * 255.0
        spread = rec.max(axis=-1) - rec.min(axis=-1)
        grey_under = (spread <= 12) & (rec.max(axis=-1) <= 262)
        if grey_under[judged].mean() >= 0.97 and grey_under.mean() >= 0.5:
            reg = out[y0:y1, x0:x1]
            g2 = np.clip(rec.mean(axis=-1), 0, 255)
            for c in range(3):
                ch = reg[..., c]
                ch[grey_under] = g2[grey_under]
            stats["bands"] += 1
            stats["pixels"] += int(grey_under.sum())
            return True
    return False


def remove_highlight_tint(im: Image.Image, palette: dict | None = None) -> tuple[Image.Image, dict]:
    """Paint a reader's highlight fill behind text back to white, leaving the text itself.

    A band of rows is cleaned only when all of these hold; otherwise it is left as it is:
    - its fill is one of the reader's own highlight colours (`palette`), within a small tolerance;
    - the fill is a fill: long unbroken runs along the rows (coloured text is thin strokes);
    - everything else in the band is white, dark text, or thin coloured strokes (a blue link in the
      highlight); a shaded table, a photo or a figure brings large areas of other colours.
    Pixels of the fill's hue, including the half-dark edges of letters, become grey by their lightness
    relative to the fill, so the background turns white and the letters keep their shape. Other
    colours (a blue link) are not touched."""
    palette = palette or BOOKS_HIGHLIGHTS
    rgb = np.asarray(im.convert("RGB")).astype(np.float32)
    hsv = np.asarray(im.convert("RGB").convert("HSV")).astype(np.int16)
    hue, sat, val = hsv[..., 0], hsv[..., 1] / 255.0, hsv[..., 2] / 255.0
    tint = (sat > 0.25) & (val > 0.70)
    rows = np.where(tint.sum(axis=1) > 6)[0]
    stats: dict = {"bands": 0, "pixels": 0, "left": []}
    if not len(rows):
        return im, stats
    out = rgb.copy()
    lum = rgb @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    bands, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 3:
            bands.append((start, prev + 1))
            start = r
        prev = r
    bands.append((start, prev + 1))
    done, rims = [], []
    for y0, y1 in bands:
        y0, y1 = max(0, y0 - 2), min(rgb.shape[0], y1 + 2)
        t = tint[y0:y1]
        cols = np.where(t.any(axis=0))[0]
        x0, x1 = max(0, cols.min() - 2), min(rgb.shape[1], cols.max() + 3)  # + the fill's soft edge
        h = hue[y0:y1, x0:x1]
        tb = t[:, x0:x1]
        main = int(np.median(h[tb]))
        dh = np.abs(((h - main + 128) % 256) - 128)
        s, v = sat[y0:y1, x0:x1], val[y0:y1, x0:x1]
        fill = tb & (dh <= 12)
        where = {"rows": [int(y0), int(y1)]}
        run75 = np.percentile(_runs_longest(fill) or [0], 75)
        small = False
        if run75 < 40:
            # a highlight on one short word ("1.") is narrower than 40 px, but still a solid block: most of
            # its box is fill and its runs span most of the box (coloured text is thin strokes)
            small = x1 - x0 >= 12 and y1 - y0 >= 20 and run75 >= 0.6 * (x1 - x0) and float(fill.mean()) >= 0.5
            if not small:
                continue  # coloured text, not a fill: nothing to do
                # (a fill has full rows above and below its letters)
        colour = tuple(int(c) for c in np.median(rgb[y0:y1, x0:x1][fill], axis=0))
        name = next(
            (k for k, c in palette.items() if max(abs(a - b) for a, b in zip(colour, c, strict=False)) <= 14), None
        )
        if small and not name:
            continue  # a small block of another colour: design, left
        paper = 255.0
        if not name:
            # a highlight over a publisher's grey shaded box: the reader multiplies its colour by the box's
            # grey ((249, 221, 74) over 235 grey is (230, 204, 68)). Cleaned back to that grey only when the
            # band shows the grey itself beside the fill (a yellow figure of that very colour has none).
            for k_, c_ in palette.items():
                r = np.array(colour, dtype=np.float32) / np.array(c_, dtype=np.float32)
                under = float(r.mean()) * 255.0
                if r.max() - r.min() <= 0.035 and 0.78 * 255 <= under <= 0.97 * 255:
                    reg_ = rgb[y0:y1, x0:x1]
                    neutral = (reg_.max(axis=-1) - reg_.min(axis=-1) <= 4) & (np.abs(reg_.mean(axis=-1) - under) <= 5)
                    if neutral.mean() >= 0.03:
                        name, paper = k_, under
                        break
        if not name:
            if _undo_multiply(rgb, out, y0, y1, x0, x1, list(palette.values()), (s < 0.10) & (v > 0.85), stats):
                continue
            if y1 - y0 <= 12:
                rims.append((y0, y1, x0, x1, main, colour, where))  # maybe a fill's thin rounded edge
                continue
            stats["left"].append({**where, "reason": "not a known highlight colour", "rgb": list(colour)})
            continue
        family = (dh <= 12) & (s > 0.10)
        white = (s < 0.10) & (v > 0.85 * paper / 255.0)
        dark = v < 0.55
        other = ~(family | white | dark)
        if other.mean() > 0.15 or (other.mean() > 0.03 and np.percentile(_runs_longest(other) or [0], 90) > 25):
            if _undo_multiply(rgb, out, y0, y1, x0, x1, [palette[name]], white, stats):
                continue
            stats["left"].append(
                {**where, "reason": "other colours in the band (table shading, image or figure)", "rgb": list(colour)}
            )
            continue
        bg = np.median(lum[y0:y1, x0:x1][fill])
        reg = out[y0:y1, x0:x1]
        g = np.clip(lum[y0:y1, x0:x1] * (paper / max(bg, 1.0)), 0, paper)
        sel = family | ((dh <= 20) & (s > 0.15) & dark)
        for c in range(3):
            ch = reg[..., c]
            ch[sel] = g[sel]
        stats["bands"] += 1
        stats["pixels"] += int(sel.sum())
        done.append((y0, y1, x0, x1, main, paper, bg))
    for y0, y1, x0, x1, main, colour, where in rims:
        # the thin rounded edge of a fill just cleaned (a few rows under it, a paler mix of the fill and the
        # page): the same hue, cleaned the same way; otherwise left and reported
        near = next(
            (
                d
                for d in done
                if (abs(y0 - d[1]) <= 6 or abs(d[0] - y1) <= 6)
                and x0 < d[3]
                and d[2] < x1
                and abs(((main - d[4] + 128) % 256) - 128) <= 12
            ),
            None,
        )
        if near is None:
            stats["left"].append({**where, "reason": "not a known highlight colour", "rgb": list(colour)})
            continue
        _, _, _, _, nmain, paper, bg = near
        h = hue[y0:y1, x0:x1]
        dh = np.abs(((h - nmain + 128) % 256) - 128)
        sel = (dh <= 12) & (sat[y0:y1, x0:x1] > 0.06)
        reg = out[y0:y1, x0:x1]
        g = np.clip(lum[y0:y1, x0:x1] * (paper / max(bg, 1.0)), 0, paper)
        g = np.where(sel & (val[y0:y1, x0:x1] > 0.55), paper, g)  # the rim itself is fill over the page
        for c in range(3):
            ch = reg[..., c]
            ch[sel] = g[sel]
        stats["bands"] += 1
        stats["pixels"] += int(sel.sum())
    if not stats["bands"]:
        return im, stats
    return Image.fromarray(out.astype(np.uint8)), stats


def ink_kept(before: Image.Image, after: Image.Image, dark: int = 140, new_share: float = 0.001) -> bool:
    """True when cleaning kept every letter: no pixel inside a dark stroke of `before` (dark with dark
    pixels on all four sides, i.e. not a letter's anti-aliased edge, which lightens once the fill behind it
    is gone) turned light in `after`, and `after` has (almost) no dark pixels `before` lacked. A proof at
    the level of the picture, independent of how OCR happens to read either version."""
    a = np.asarray(before.convert("L")) < dark
    c = np.asarray(after.convert("L")) < dark
    if a.shape != c.shape:
        return False
    # a letter's edge tinted by a yellow fill reads darker than the letter's own grey under it ((141, 125,
    # 42) is grey 144 multiplied by the yellow): it lightens back to that grey and is not ink lost. Ink is
    # black or a link's blue, which cleaning never touches.
    rgb = np.asarray(before.convert("RGB")).astype(np.int16)
    tinted = (rgb[..., 0] - rgb[..., 2] > 60) & (rgb[..., 1] - rgb[..., 2] > 40)
    a, c = a & ~tinted, c & ~tinted
    core = a.copy()
    core[1:] &= a[:-1]
    core[:-1] &= a[1:]
    core[:, 1:] &= a[:, :-1]
    core[:, :-1] &= a[:, 1:]
    return not (core & ~c).any() and (c & ~a).sum() <= new_share * max(1, int(a.sum()))


# Apple Books draws links in blue and links already followed ("visited") in purple; the purple is a passing
# state of the reader, not the book, so it is drawn back in the link blue.
BOOKS_LINK_BLUE = (0, 0, 228)
BOOKS_VISITED_PURPLE = (79, 31, 134)


def recolor_visited_links(im: Image.Image) -> tuple[Image.Image, int]:
    """Repaint visited-link purple text (and its anti-aliased edges, which lie between white and the
    purple) in link blue. Only bands of text height are touched, so a purple picture is left alone.
    Returns (image, pixels changed)."""
    rgb = np.asarray(im.convert("RGB")).astype(np.float32)
    W = np.array([255.0, 255.0, 255.0])
    P = np.array(BOOKS_VISITED_PURPLE, dtype=np.float32)
    Bl = np.array(BOOKS_LINK_BLUE, dtype=np.float32)
    d = W - P
    diff = W - rgb
    t = (diff @ d) / float(d @ d)
    resid = np.linalg.norm(diff - t[..., None] * d, axis=-1)
    mask = (t > 0.12) & (t < 1.15) & (resid < 20)
    rows = np.where(mask.sum(axis=1) > 2)[0]
    if not len(rows):
        return im, 0
    bands, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 3:
            bands.append((start, prev + 1))
            start = r
        prev = r
    bands.append((start, prev + 1))
    core = (t > 0.75) & (t < 1.15) & (resid < 20)  # solid purple: the body of the letters
    keep = np.zeros_like(mask)
    for y0, y1 in bands:
        if y1 - y0 > 90:  # taller than a line of text: a picture, left alone
            continue
        c = core[y0:y1]
        if c.sum() < 30:  # only edge pixels that happen to sit on the purple line
            continue
        cols = np.where(c.any(axis=0))[0]
        near = np.zeros(mask.shape[1], dtype=bool)
        for x in cols:
            near[max(0, x - 6) : x + 7] = True  # around the purple letters only
        keep[y0:y1] = mask[y0:y1] & near[None, :]
    n = int(keep.sum())
    if not n:
        return im, 0
    tt = np.clip(t, 0, 1)[..., None]
    new = W - tt * (W - Bl)
    out = rgb.copy()
    out[keep] = new[keep]
    return Image.fromarray(out.astype(np.uint8)), n


def mask_cuts_text(src, crop, band: int = 4) -> bool:
    """True when ink sits on both sides of the crop's top or bottom edge: a glyph straddles the line,
    so masking the reader's chrome there would cut a line of text."""
    arr = load_gray(src)
    h = arr.shape[0]
    ink = arr < 128
    for edge in (int(crop[1] * h), int(crop[3] * h)):
        if band <= edge <= h - band and ink[edge - band : edge].any() and ink[edge : edge + band].any():
            return True
    return False


def spread_evidence(arr: np.ndarray) -> dict:
    """Signs that a screen shows two pages side by side: ink on both sides of an empty vertical band
    near the centre that runs the full height of the text. A single page of prose or centred verse
    has ink crossing the centre on most text rows."""
    h, w = arr.shape
    ink = arr < 128
    rows = ink.any(axis=1)
    if rows.sum() < 10:
        return {"two_pages": False, "reason": "too little text to judge"}
    cols = ink[rows].mean(axis=0)
    mid = cols[int(w * 0.40) : int(w * 0.60)]
    empty = mid < 0.002
    # longest empty run in the middle band, as a share of the width
    best = run_len = 0
    for e in empty:
        run_len = run_len + 1 if e else 0
        best = max(best, run_len)
    left = ink[:, : int(w * 0.40)].mean()
    right = ink[:, int(w * 0.60) :].mean()
    # Ink both sides of a gutter, or a wide empty centre band beside one inked side (a spread whose
    # left page is blank, such as a contents page facing an empty verso).
    # (only a blank LEFT page: a single page with a few short lines is inked on the left and empty to
    # the right, which is not a spread)
    # The blank-left case needs a page of text on the right: a single page whose only ink is a title set
    # right of centre (a half-title or part opener) has the same empty centre and blank left.
    edges = np.diff(np.concatenate([[0], rows.astype(np.int8), [0]]))
    lines = int((edges == 1).sum())
    two = (best / w >= 0.03 and left > 0.002 and right > 0.002) or (
        best / w >= 0.10 and right > 0.002 and left <= 0.002 and lines >= 4
    )
    return {
        "two_pages": bool(two),
        "gutter_share": round(best / w, 4),
        "text_lines": lines,
        "ink_left": round(float(left), 4),
        "ink_right": round(float(right), 4),
    }


def page_region(arr: np.ndarray) -> tuple[int, int, int, int]:
    """Bounding box (x0, y0, x1, y1) of the bright page in a photo taken against a darker
    surface; the whole image for screenshots and scans (no dark surround)."""
    h, w = arr.shape
    bright = arr > (np.percentile(arr, 90) - 50)
    rows = np.where(bright.mean(axis=1) > 0.5)[0]
    cols = np.where(bright.mean(axis=0) > 0.5)[0]
    if len(rows) < h * 0.3 or len(cols) < w * 0.3:
        return 0, 0, w, h
    x0, y0, x1, y1 = int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1
    if x0 == 0 and y0 == 0 and x1 == w and y1 == h:
        return 0, 0, w, h  # no surround: screenshot or scan
    # Inset 3 %: a tilted page leaves dark surface in the corners of its bounding box.
    m = int(min(x1 - x0, y1 - y0) * 0.03)
    return x0 + m, y0 + m, x1 - m, y1 - m


def crop_page(arr: np.ndarray) -> np.ndarray:
    x0, y0, x1, y1 = page_region(arr)
    return arr[y0:y1, x0:x1]


def blur_score(arr: np.ndarray) -> float:
    """Variance of a 4-neighbour Laplacian on a ~1000px-wide copy. Low = blurry."""
    h, w = arr.shape
    if w > 1000:
        im = Image.fromarray(arr).resize((1000, max(1, int(h * 1000 / w))), Image.Resampling.BOX)
        arr = np.asarray(im)
    a = arr.astype(np.float32)
    lap = -4 * a[1:-1, 1:-1] + a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:]
    return float(lap.var())


def col_profile(arr: np.ndarray) -> np.ndarray:
    a = arr.astype(np.float32)
    bg = float(np.median(a))
    ink = (bg - a) > 60
    return ink.mean(axis=0)


def lines_run_vertically(arr: np.ndarray) -> bool:
    """The text on this image runs up or down, not across: a page photographed sideways (and stored without
    the EXIF orientation that would turn it). Lines of type make the ink stripe across the lines' direction:
    across the rows for upright text (the row profile rises and falls, the column profile is even), across
    the columns for text on its side. Measured in each half of the image, away from a centre gutter; true
    only when both halves say so."""
    h, w = arr.shape
    a = arr.astype(np.float32)
    ink = (float(np.median(a)) - a) > 60
    votes = []
    for x0, x1 in ((0.08, 0.40), (0.60, 0.92)):
        reg = ink[int(h * 0.1) : int(h * 0.9), int(w * x0) : int(w * x1)]
        if reg.size == 0 or reg.mean() < 0.005:
            return False  # (nearly) no ink: nothing to tell the direction by
        rows, cols = reg.mean(axis=1), reg.mean(axis=0)
        votes.append(cols.std() / (cols.mean() + 1e-6) > 1.5 * rows.std() / (rows.mean() + 1e-6))
    return all(votes)


def find_gutter(arr: np.ndarray, lo: float = 0.35, hi: float = 0.65) -> tuple[int, float] | None:
    """Find a vertical spread gutter: an ink-free (or shadowed) column band near
    the centre with text on both sides. Returns (x, strength) or None."""
    h, w = arr.shape
    # Middle band of rows only: a dark table above/below a photographed spread would
    # otherwise count as ink in every column and hide the gutter.
    cp = col_profile(arr[int(h * 0.2) : int(h * 0.8), :])
    a0, a1 = int(w * lo), int(w * hi)
    if a1 - a0 < 10:
        return None
    window = max(3, w // 100)
    smooth = np.convolve(cp, np.ones(window) / window, mode="same")
    mid = smooth[a0:a1]
    x = int(np.argmin(mid)) + a0
    left = smooth[int(w * 0.08) : int(w * 0.40)].mean()
    right = smooth[int(w * 0.60) : int(w * 0.92)].mean()
    if min(left, right) <= 0:
        return None
    strength = 1.0 - smooth[x] / (min(left, right) + 1e-6)
    # A real spread: both halves carry text, the centre is markedly emptier,
    # and the page is landscape-ish.
    if w / h > 1.15 and strength > 0.8 and min(left, right) > 0.01:
        return x, float(strength)
    return None
