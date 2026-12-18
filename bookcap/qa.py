"""Page-by-page quality check of a finished PDF against its page images.

What Preview selects is read from PDFKit itself (native `pdflines`), then compared with the ink on each
page image. A page is flagged when:

- missed ink: a word-sized mark on the paper that no selection covers (a list number, bullet, blank,
  label or line OCR dropped);
- text in a picture: a selection inside a figure, or on a page that is a picture;
- off-centre: a line's selection sits higher or lower than its letters, or covers no letters at all
  (on a page whose text layer is the source PDF's own: further off than its usual offset for lines of
  that size, by more than a quarter of the line);
- merged line: a line's selection is about twice the usual height with a full line of words in it;
- garbled text: most words of a line are unknown to the macOS spell checker;
- highlight left: the reader's highlight colour is still on the page.

Each flagged page gets an overlay (selections in blue, problems in red) in one HTML review file, with a
random sample of clean pages so the checks themselves can be checked. Nothing here changes the book.
"""

from __future__ import annotations

import base64
import html
import io
import json
import logging
import random
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import native
from .imaging import BOOKS_HIGHLIGHTS
from .util import BookcapError, atomic_write_json, word_chars

logger = logging.getLogger(__name__)

FOOTER_FRAC = 0.075  # the drawn page number lives in the bottom 7.5% of the page
CELL = 6  # px: grid for grouping missed ink
OFF_CENTRE = 0.10  # a selection more than a tenth of its height off its letters' centre (measured:
# typical lines are 1.5% off, 99 in 100 within 4-9%)
KEPT_OFF_CENTRE = 0.25  # the same for a text layer kept from the source PDF, against its usual offset:
# a publisher's boxes follow font metrics, so only a clear misplacement counts
_FOREIGN = set(
    [
        "et",
        "est",
        "sed",
        "non",
        "quod",
        "ad",
        "cum",
        "ut",
        "atque",
        "enim",
        "vel",
        "nec",
        "etiam",
        "qui",
        "quae",
        "sunt",
        "esse",
        "und",
        "der",
        "die",
        "das",
        "ist",
        "nicht",
        "kann",
        "du",
        "ich",
        "wir",
        "mit",
        "von",
        "zu",
        "che",
        "il",
        "la",
        "le",
        "lo",
        "gli",
        "non",
        "per",
        "si",
        "sono",
        "de",
        "des",
        "du",
        "les",
        "une",
        "est",
        "pas",
        "que",
        "qui",
    ]
)


def _groups(mask: np.ndarray, cell: int = CELL) -> list[tuple[int, int, int, int]]:
    """Boxes (x0, y0, x1, y1) of connected groups of ink, on a grid of cell x cell pixels."""
    H, W = mask.shape
    gh, gw = (H + cell - 1) // cell, (W + cell - 1) // cell
    pad = np.zeros((gh * cell, gw * cell), dtype=bool)
    pad[:H, :W] = mask
    grid = pad.reshape(gh, cell, gw, cell).sum(axis=(1, 3)) >= 2
    seen = np.zeros_like(grid)
    out = []
    for gy, gx in zip(*np.nonzero(grid), strict=False):
        if seen[gy, gx]:
            continue
        stack, cells = [(gy, gx)], []
        seen[gy, gx] = True
        while stack:
            a, b = stack.pop()
            cells.append((a, b))
            for da in (-1, 0, 1):
                for db in (-1, 0, 1):
                    na, nb = a + da, b + db
                    if 0 <= na < gh and 0 <= nb < gw and grid[na, nb] and not seen[na, nb]:
                        seen[na, nb] = True
                        stack.append((na, nb))
        ys = [c[0] for c in cells]
        xs = [c[1] for c in cells]
        out.append((min(xs) * cell, min(ys) * cell, (max(xs) + 1) * cell, (max(ys) + 1) * cell))
    return out


def _letters(reg: np.ndarray) -> np.ndarray:
    """Letter pixels against the region's own background: dark on paper, or light on a dark panel."""
    bg = float(np.median(reg))
    dark, light = reg < min(150, bg - 70), reg > bg + 70
    return dark if dark.sum() >= light.sum() else light


def _flat_background(reg: np.ndarray) -> bool:
    """The region's non-letter pixels are one even tone (a panel), not a photo or a drawing."""
    rest = reg[~_letters(reg)]
    if rest.size < 20:
        return True
    lo, hi = np.percentile(rest, [10, 90])
    return hi - lo <= 25


def _two_bodies(ink: np.ndarray) -> bool:
    """Two rows of letters one above the other (two printed lines in one selection), not one large line."""
    cnt = ink.sum(axis=1)
    if cnt.max() == 0:
        return False
    hot = cnt >= 0.3 * cnt.max()
    runs, st = [], None
    for i, v in enumerate(hot):
        if v and st is None:
            st = i
        elif not v and st is not None:
            runs.append((st, i))
            st = None
    if st is not None:
        runs.append((st, len(hot)))
    runs = [r for r in runs if r[1] - r[0] >= 0.12 * len(hot)]
    return len(runs) >= 2


def _paper_both_sides(g, x0, y0, x1, y1) -> bool:
    pad = 6
    a = g[max(0, y0 - pad) : max(0, y0 - 1), x0:x1]
    b = g[y1 + 1 : y1 + pad, x0:x1]
    return a.size > 0 and b.size > 0 and (a > 200).mean() > 0.85 and (b > 200).mean() > 0.85


def _ink(g: np.ndarray) -> np.ndarray:
    return g < 150


def check_page(  # noqa: C901
    img: Image.Image, sel: list[dict], scale: float, ocr: dict, figures: list, unknown: set, kept_layer: bool = False
) -> dict:
    """Problems on one page. `sel`: PDFKit lines in points; `scale`: image px per point. `kept_layer`: the
    page's text layer is the source PDF's own, whose selection boxes follow the font's ascent and descent
    rather than the letters: a line is off-centre there only when it differs from the page's usual offset."""
    g = np.asarray(img.convert("L")).astype(np.int16)
    rgb = np.asarray(img.convert("RGB")).astype(np.int16)
    H, W = g.shape
    ow = float(ocr.get("width") or W)
    k = W / ow  # image px per OCR unit
    rects = [[ln["x"] * scale, ln["y"] * scale, ln["w"] * scale, ln["h"] * scale, ln.get("text", "")] for ln in sel]
    figs = [[f[0] * k, f[1] * k, f[2] * k, f[3] * k] for f in figures]
    picture = bool(ocr.get("picture_page"))
    hs = sorted(r[3] for r in rects if len(r[4].split()) >= 4)
    med = hs[len(hs) // 2] if hs else 40.0
    problems: list[dict] = []

    def add(kind, box, detail):
        problems.append({"kind": kind, "box": [round(float(v)) for v in box], "detail": detail})

    # text in a picture
    for x, y, w, h, t in rects:
        if picture:
            # a picture page keeps the captions and text printed on its paper; words on the picture go
            reg = g[int(max(0, y)) : int(min(H, y + h)), int(max(0, x)) : int(min(W, x + w))]
            if reg.size and np.percentile(reg, 90) < 200:
                add("text in picture", (x, y, w, h), f'"{t[:40]}" is selectable on the picture')
            continue
        for fx, fy, fw, fh in figs:
            ix = min(x + w, fx + fw) - max(x, fx)
            iy = min(y + h, fy + fh) - max(y, fy)
            if ix > 0 and iy > 0 and ix * iy > 0.5 * w * h:
                # type set on a flat panel (a chapter opener's tab) is text; words on a photo or diagram are not
                reg = g[int(max(0, y)) : int(min(H, y + h)), int(max(0, x)) : int(min(W, x + w))]
                if reg.size and not _flat_background(reg):
                    add("text in picture", (x, y, w, h), f'"{t[:40]}" is selectable inside a figure')
                break

    # off-centre, empty and merged selections
    offsets = []  # (offset, box, text) of lines that can be judged
    for x, y, w, h, t in rects:
        if h < 6:
            continue
        x0, x1 = int(max(0, x)), int(min(W, x + w))
        y0, y1 = int(max(0, y)), int(min(H, y + h))
        reg = g[y0:y1, x0:x1]
        if reg.size == 0:
            continue
        ink = _letters(reg)
        rows = np.where(ink.sum(axis=1) >= max(2, 0.004 * (x1 - x0)))[0]
        if not len(rows):
            if word_chars(t):
                add("empty selection", (x, y, w, h), f'"{t[:40]}" selects blank space')
            continue
        # where the selection should sit: centred half a body height above the baseline (the body is the
        # densest run of rows: small letters, or the capitals of an all-caps line)
        cnt = ink.sum(axis=1)
        hot = cnt >= 0.45 * cnt.max()
        runs, st = [], None
        for i_, v in enumerate(hot):
            if v and st is None:
                st = i_
            elif not v and st is not None:
                runs.append((st, i_))
                st = None
        if st is not None:
            runs.append((st, len(hot)))
        a_, b_ = max(runs, key=lambda r: r[1] - r[0])
        expect = b_ - 0.5 * (b_ - a_)
        off = (expect - (y1 - y0) / 2.0) / max(1.0, h)
        if len(t.split()) >= 3 and b_ < (y1 - y0) and re.search(r"[a-z]{3}", t):
            offsets.append((off, (x, y, w, h), t))
        words = len(re.findall(r"[A-Za-z]{2,}", t))
        if h > 1.7 * med and words >= 8 and _two_bodies(ink):
            add("merged line", (x, y, w, h), f'"{t[:40]}" is {h / med:.1f}x the usual line height')

    # our own layer is fitted to the letters, so any offset is a fault. A kept layer's boxes come from its
    # fonts, whose ascent and descent differ by size and face (body text, a boxed quote, small print): each
    # line is judged against the usual offset of the page's lines of about its height (three or more), or
    # of the whole page (five or more)
    def base_for(h):
        if not kept_layer:
            return 0.0
        same = sorted(o for o, b, _ in offsets if abs(b[3] - h) <= 0.15 * h)
        if len(same) >= 3:
            return same[len(same) // 2]
        allo = sorted(o for o, _, _ in offsets)
        return allo[len(allo) // 2] if len(allo) >= 5 else 0.0

    for off, box, t in offsets:
        if kept_layer and box[3] > 1.7 * med:
            continue  # a selection over several lines (a boxed quote): no single centre to judge
        base = base_for(box[3])
        if abs(off - base) > (KEPT_OFF_CENTRE if kept_layer else OFF_CENTRE):
            rel = " than the page's other lines" if base else ""
            add(
                "off-centre",
                box,
                f'"{t[:40]}" selection is {abs(off - base) * 100:.0f}% of its height '
                f"{'above' if off - base > 0 else 'below'} the letters{rel}",
            )

    # garbled text (a reference list is names, titles and other languages: the spell check can't judge it)
    biblio = sum(1 for r in rects if re.search(r"\((1[5-9]|20)\d\d[a-z]?\)|\b(1[5-9]|20)\d\d[a-z]?\)?\.\s", r[4])) >= 3
    for x, y, w, h, t in [] if biblio else rects:
        if re.search(r"https?://|www\.|@", t):
            continue
        # half-words at a line break ("sta-" / "tisticians") are not unknown words
        t = re.sub(r"[A-Za-z]+-$", "", t.strip())
        above = [
            r
            for r in rects
            if r[1] + r[3] <= y + 0.3 * h
            and y - (r[1] + r[3]) <= 1.2 * h
            and min(x + w, r[0] + r[2]) - max(x, r[0]) > 0
        ]
        if above and max(above, key=lambda r: r[1])[4].rstrip().endswith("-"):
            t = re.sub(r"^\W*[A-Za-z]+", "", t)
        ws = [x_ for x_ in re.findall(r"\b[a-z][a-z']+\b", t) if len(x_) >= 3]  # names don't count
        unk = [x_ for x_ in re.findall(r"\b[a-z][a-z']*\b", t.lower()) if x_ in unknown or x_ in _FOREIGN]
        if sum(1 for x_ in unk if x_ in _FOREIGN) >= 2 or (
            len(unk) >= 3
            and all(0.25 <= sum(c in "aeiou" for c in x_) / len(x_) <= 0.75 for x_ in unk if len(x_) >= 4)
            and re.search(r"[\"\u201c\u2018']", t)
        ):
            continue  # a quotation in another language, read correctly
        if len(ws) >= 5 and sum(1 for x_ in ws if x_ in unknown) >= 0.4 * len(ws):
            add("garbled text", (x, y, w, h), f'"{t[:50]}" reads as mostly unknown words')

    # highlight left on the page (not on a page that is a picture: a cover's artwork can share the colour)
    for name, c in ({} if picture else BOOKS_HIGHLIGHTS).items():
        near = np.abs(rgb - np.array(c)).max(axis=-1) <= 14
        if near.sum() > 1500:
            ys, xs = np.nonzero(near)
            add(
                "highlight left",
                (xs.min(), ys.min(), xs.max() - xs.min(), ys.max() - ys.min()),
                f"{int(near.sum())} px of {name} highlight",
            )

    # missed ink: marks on the paper that no selection covers (not on a page that is all picture: no
    # selectable text, and most of the page in tone or every word OCR read kept out as a picture's)
    photo = not rects and ((g < 230).mean() > 0.25 or bool(ocr.get("figure_lines")))
    if not picture and not photo:
        cov = np.zeros((H, W), dtype=bool)
        for x, y, w, h, _ in rects:
            m = 0.15 * h
            cov[max(0, int(y - m)) : int(y + h + m), max(0, int(x - m)) : int(x + w + m)] = True
        for fx, fy, fw, fh in figs:
            cov[max(0, int(fy)) : int(fy + fh), max(0, int(fx)) : int(fx + fw)] = True
        for fl in ocr.get("figure_lines", []) + [
            ln for ln in ocr.get("lines", []) if ln.get("exclude_from_text_layer")
        ]:
            # picture words and running heads, kept out on purpose
            if fl.get("box"):
                fx, fy, fw, fh = (v * k for v in fl["box"])
                m = max(4.0, 0.3 * fh)  # a logo's letters reach past OCR's box
                cov[max(0, int(fy - m)) : int(fy + fh + m), max(0, int(fx - m)) : int(fx + fw + m)] = True
        cov[int(H * (1 - FOOTER_FRAC)) :, :] = True
        left = _ink(g) & ~cov
        col = [r for r in rects if len(r[4].split()) >= 4]
        cw = (max(r[0] + r[2] for r in col) - min(r[0] for r in col)) if col else W * 0.75
        groups = []
        for bx0, by0, bx1, by1 in _groups(left):
            sub = left[by0:by1, bx0:bx1]
            rr, cc = np.where(sub.any(axis=1))[0], np.where(sub.any(axis=0))[0]
            if len(rr):
                groups.append((bx0 + cc[0], by0 + rr[0], bx0 + cc[-1] + 1, by0 + rr[-1] + 1))
        # section-break ornaments: marks on a row of their own (no selection beside them), together
        # narrow and centred in the column (a flourish, "* * *", three squares): decoration, not text
        col_x0 = min((r[0] for r in col), default=0)
        col_x1 = max((r[0] + r[2] for r in col), default=W)
        col_mid = (col_x0 + col_x1) / 2.0
        free = [
            b
            for b in groups
            if not any(r[1] < b[3] and b[1] < r[1] + r[3] for r in rects) and (b[3] - b[1]) <= 1.5 * med
        ]
        ornament = set()
        for b in free:
            row = [c for c in free if c[1] < b[3] and b[1] < c[3]]
            x0_, x1_ = min(c[0] for c in row), max(c[2] for c in row)
            if x1_ - x0_ <= 0.35 * cw and abs((x0_ + x1_) / 2.0 - col_mid) <= 0.06 * cw:
                ornament.update(row)
        groups = [b for b in groups if b not in ornament]
        # line art: big, sparse groups (arrows, connectors, curves)
        art = [
            b
            for b in groups
            if max(b[2] - b[0], b[3] - b[1]) > 1.3 * med
            and left[b[1] : b[3], b[0] : b[2]].sum() < 0.15 * (b[2] - b[0]) * (b[3] - b[1])
        ]
        for bx0, by0, bx1, by1 in groups:
            sub = left[by0:by1, bx0:bx1]
            rr, cc = np.where(sub.any(axis=1))[0], np.where(sub.any(axis=0))[0]
            if not len(rr):
                continue
            bx0, bx1 = bx0 + cc[0], bx0 + cc[-1] + 1
            by0, by1 = by0 + rr[0], by0 + rr[-1] + 1
            bw, bh = bx1 - bx0, by1 - by0
            n = int(left[by0:by1, bx0:bx1].sum())
            if n < 25:
                continue  # specks
            if bh < 0.25 * med and bw > 0.6 * cw:
                continue  # a rule across the column (a table border)
            if bw > 0.6 * cw and n < 0.15 * bw * bh:
                continue  # an outline: a rule with a tab's edge
            if bw <= 3 or (bw <= 0.16 * med and bh >= med):
                continue  # the edge of a panel or tab
            if bh <= 4 and not _paper_both_sides(g, bx0, by0, bx1, by1):
                continue  # a panel's top or bottom edge
            if bh > 2.5 * med and bw > 2.5 * med:
                continue  # a drawing, not a word
            if bh < 0.2 * med and bw < 0.2 * med:
                continue
            if by1 < H and cov[min(H - 1, by1 + 1), bx0:bx1].any() and cov[min(H - 1, by1 + 1), bx0:bx1].mean() > 0.5:
                continue  # the top of a drop cap above its selected line
            if max(bw, bh) > 1.3 * med and n < 0.15 * bw * bh:
                continue  # line art (an arrow, a connector), not letters
            if bh <= 0.25 * med and any(
                r[1] - 0.05 * med <= by0 - (r[1] + r[3]) <= 0.5 * med
                and min(bx1, r[0] + r[2]) - max(bx0, r[0]) >= 0.6 * bw
                for r in rects
            ):
                continue  # an underline beneath selected words
            near_art = any(
                a[0] - 2 * med <= bx1 and bx0 <= a[2] + 2 * med and a[1] - 2 * med <= by1 and by0 <= a[3] + 2 * med
                for a in art
            )
            near_sel = any(
                abs((r[1] + r[3] / 2) - (by0 + by1) / 2) <= med
                and (r[0] - 1.5 * med <= bx1 and bx0 <= r[0] + r[2] + 1.5 * med)
                for r in rects
            )
            if near_art and not near_sel and bw <= 3 * med and bh <= 1.3 * med:
                continue  # a diagram's label (diagrams aren't text)
            add("missed ink", (bx0, by0, bw, bh), f"{bw}x{bh} px of ink not covered by any selection")
    return {"problems": problems, "lines": len(rects), "picture": picture}


def _overlay(img: Image.Image, sel: list[dict], scale: float, problems: list[dict], width: int = 760) -> str:
    im = img.convert("RGB")
    r = width / im.width
    im = im.resize((width, int(im.height * r)))
    d = ImageDraw.Draw(im, "RGBA")
    for ln in sel:
        x, y, w, h = (v * scale * r for v in (ln["x"], ln["y"], ln["w"], ln["h"]))
        d.rectangle((x, y, x + w, y + h), fill=(40, 110, 255, 45), outline=(40, 110, 255, 140))
    for p in problems:
        x, y, w, h = (v * r for v in p["box"])
        d.rectangle((x - 3, y - 3, x + w + 3, y + h + 3), outline=(230, 30, 30, 255), width=3)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=72)
    return base64.b64encode(buf.getvalue()).decode()


def _load_accepted(qa_dir: Path) -> list[dict]:
    try:
        return json.loads((qa_dir / "accepted.json").read_text())
    except (OSError, ValueError):
        logger.debug("no accepted QA flags", exc_info=True)
        return []


def _is_accepted(accepted: list[dict], page: int, q: dict) -> bool:
    """A problem the operator passed earlier: same page, same kind, about the same place."""
    for a in accepted:
        if a["page"] != page or a["kind"] != q["kind"]:
            continue
        ax, ay, aw, ah = a["box"]
        bx, by, bw, bh = q["box"]
        ix = min(ax + aw, bx + bw) - max(ax, bx)
        iy = min(ay + ah, by + bh) - max(ay, by)
        if ix > 0 and iy > 0 and ix * iy >= 0.5 * min(aw * ah, bw * bh):
            return True
    return False


def accept(book, pages: list[int], note: str = "") -> int:
    """Record the current problems on these pages as passed: later runs leave them out."""
    qa_dir = book.root / "qa"
    try:
        report = json.loads((qa_dir / "report.json").read_text())
    except FileNotFoundError:
        raise BookcapError("no current QA report for this book: run bookcap qa <book> first") from None
    acc = _load_accepted(qa_dir)
    n = 0
    for p in report["flagged_pages"]:
        if p["page"] in pages:
            for q in p["problems"]:
                acc.append({"page": p["page"], "kind": q["kind"], "box": q["box"], "detail": q["detail"], "note": note})
                n += 1
    (qa_dir / "accepted.json").write_text(json.dumps(acc, indent=1))
    return n


def page_image(root: Path, e: dict) -> Path:
    """The image a page is checked against: its OCR image, or for a page whose own text layer was kept,
    the render made for analysis. Shared by the checks and the HTML overlay."""
    rel = e.get("image") or e.get("analysis_image")
    if not rel:
        raise BookcapError(
            f"page {e.get('index')}: no page image recorded in pages.json; "
            f"rebuild the book (bin/bookcap redo <book> --stage acquire) to make one"
        )
    path = root / rel
    if not path.is_file():
        raise BookcapError(
            f"page {e.get('index')}: page image {rel} is missing; "
            f"rebuild the book (bin/bookcap redo <book> --stage acquire) to make it again"
        )
    return path


def page_ocr(root: Path, e: dict) -> dict:
    """The page's recognized text as recorded in pages.json (Vision OCR or a kept text layer)."""
    rel = e.get("ocr") or f"ocr/page_{e['index']:04d}.json"
    try:
        return json.loads((root / rel).read_text())
    except (OSError, ValueError):
        return {}


def run(book, pdf_path: Path, out_html: Path | None = None, sample: int = 8, seed: int = 7) -> dict:
    """Check every page of a built book. Writes <book>/qa/report.json (and out_html, when given).
    Stops with an error, leaving no current report, when the PDF's pages and the book's pages differ."""
    root = book.root
    index = json.loads((root / "pages.json").read_text())
    if index.get("route") == "epub":
        raise BookcapError(
            "this book keeps its EPUB, so there is no built PDF for QA to check; "
            "see output/validation.json for the EPUB's checks"
        )
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        raise BookcapError(f"no built PDF at {pdf_path}")
    idx = index["pages"]
    qa_dir = root / "qa"
    qa_dir.mkdir(exist_ok=True)
    prev = qa_dir / "report.json"
    if prev.exists():  # an earlier result must not look current if this run fails
        prev.replace(qa_dir / "report.previous.json")
    order = [e["index"] for e in idx]
    if order != sorted(order) or len(set(order)) != len(order):
        raise BookcapError(f"pages.json lists pages out of order or twice: {order[:20]}")
    lines_json = qa_dir / "pdflines.json"
    native.call("pdflines", str(pdf_path), str(lines_json), timeout=900)
    pdfl = json.loads(lines_json.read_text())["pages"]
    if len(pdfl) != len(idx):
        raise BookcapError(
            f"the PDF has {len(pdfl)} page(s) but the book has {len(idx)}: "
            f"rebuild the PDF (bin/bookcap redo <book> --stage pdf) before QA"
        )
    try:
        analysis = json.loads((root / "output" / "analysis.json").read_text())["pages"]
    except (OSError, ValueError, KeyError):
        logger.debug("no analysis.json", exc_info=True)
        analysis = []
    figs_by_page = {a.get("page"): [f["bbox"] for f in a.get("figures", [])] for a in analysis}
    # one spell-check call for the whole book
    words: set[str] = set()
    for p in pdfl:
        for ln in p["lines"]:
            words.update(w.lower() for w in re.findall(r"[A-Za-z][a-z']+", ln.get("text", "")) if len(w) >= 3)
    unknown = set()
    if words:
        import subprocess

        exe = native.ensure_built()
        spell = subprocess.run(
            [str(exe), "spell"], input="\n".join(sorted(words)), capture_output=True, text=True, timeout=600
        )
        try:
            unknown = {w.lower() for w in json.loads(spell.stdout.strip().split("\n")[-1]).get("unknown", [])}
        except (ValueError, IndexError, AttributeError):
            logger.debug("spell check returned no result", exc_info=True)
            unknown = set()
    accepted = _load_accepted(qa_dir)
    pages = []
    for i, (e, pl) in enumerate(zip(idx, pdfl, strict=False)):
        n = e["index"]
        ocr = page_ocr(root, e)
        with Image.open(page_image(root, e)) as im:
            im.load()
            scale = im.width / pl["w"] if pl["w"] else 1.0
            res = check_page(
                im,
                pl["lines"],
                scale,
                ocr,
                figs_by_page.get(n, []),
                unknown,
                kept_layer=e.get("ocr_kind") == "text_layer",
            )
        res["problems"] = [q for q in res["problems"] if not _is_accepted(accepted, i + 1, q)]
        pages.append({"page": i + 1, "label": e.get("print_label"), **res})
    flagged = [p for p in pages if p["problems"]]
    clean = [p for p in pages if not p["problems"] and p["lines"]]
    rnd = random.Random(seed)
    spot = sorted(rnd.sample(clean, min(sample, len(clean))), key=lambda p: p["page"])
    kinds: dict[str, int] = {}
    for p in flagged:
        for q in p["problems"]:
            kinds[q["kind"]] = kinds.get(q["kind"], 0) + 1
    report = {
        "book": book.book_id,
        "pdf": str(pdf_path),
        "pages": len(pages),
        "flagged": len(flagged),
        "kinds": kinds,
        "flagged_pages": flagged,
        "sample": [p["page"] for p in spot],
    }
    atomic_write_json(qa_dir / "report.json", report)
    if out_html:
        _write_html(book, idx, pdfl, flagged, spot, report, out_html)
    return report


def _write_html(book, idx, pdfl, flagged, spot, report, out: Path) -> None:
    title = book.m.get("source", {}).get("title") or book.book_id
    cards = []
    for group, items in (("flag", flagged), ("sample", spot)):
        for p in items:
            e, pl = idx[p["page"] - 1], pdfl[p["page"] - 1]
            with Image.open(page_image(book.root, e)) as im:
                im.load()
                scale = im.width / pl["w"] if pl["w"] else 1.0
                b64 = _overlay(im, pl["lines"], scale, p["problems"])
            reasons = (
                "".join(f"<li><b>{html.escape(q['kind'])}</b>: {html.escape(q['detail'])}</li>" for q in p["problems"])
                or "<li>No problems found: a random clean page, to check the checks.</li>"
            )
            lab = (
                f" (printed {html.escape(str(p['label']))})"
                if p.get("label") and str(p["label"]) != str(p["page"])
                else ""
            )
            cards.append(f'''<section class="card {group}" data-page="{p["page"]}">
<h2>PDF page {p["page"]}{lab}{" · sample" if group == "sample" else ""}</h2><ul>{reasons}</ul>
<img src="data:image/jpeg;base64,{b64}" alt="page {p["page"]}">
<div class="act"><button data-v="pass">Pass</button><button data-v="fix">Fix</button>
<input placeholder="note (optional)"></div></section>''')
    kinds = ", ".join(f"{k}: {v}" for k, v in sorted(report["kinds"].items())) or "none"
    # questions the reviewer can't answer from a flag (book/qa/notes.json: [{"q": ..., "pages": [..]}])
    try:
        notes = json.loads((book.root / "qa" / "notes.json").read_text())
    except (OSError, ValueError):
        logger.debug("no QA notes", exc_info=True)
        notes = []
    qs = "".join(
        f"<li>{html.escape(n['q'])}"
        + (f' <span class="mut">(PDF pages {", ".join(map(str, n["pages"]))})</span>' if n.get("pages") else "")
        + "</li>"
        for n in notes
    )
    questions = f'<section class="card q"><h2>Questions for you</h2><ol>{qs}</ol></section>' if qs else ""
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>QA – {html.escape(title)}</title><style>
:root{{--bg:#fff;--fg:#1d1d1f;--mut:#6e6e73;--card:#f5f5f7;--pass:#1a7f37;--fix:#c62828}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1c1c1e;--fg:#f2f2f7;--mut:#a1a1a6;--card:#2c2c2e}}}}
body{{background:var(--bg);color:var(--fg);font:15px -apple-system,system-ui,sans-serif;margin:0 auto;max-width:820px;padding:16px}}
.card{{background:var(--card);border-radius:12px;padding:12px 16px;margin:16px 0;border-left:6px solid transparent}}
.card.pass{{border-left-color:var(--pass)}}.card.fix{{border-left-color:var(--fix)}}
.card img{{width:100%;border-radius:6px;background:#fff}} h2{{font-size:16px;margin:4px 0}} ul{{margin:6px 0 10px;padding-left:20px;color:var(--mut)}}
.act{{display:flex;gap:8px;margin-top:8px}} .act input{{flex:1;padding:6px;border-radius:6px;border:1px solid var(--mut);background:var(--bg);color:var(--fg)}}
button{{padding:6px 14px;border-radius:6px;border:1px solid var(--mut);background:var(--bg);color:var(--fg);cursor:pointer}}
.on-pass button[data-v=pass]{{background:var(--pass);color:#fff}} .on-fix button[data-v=fix]{{background:var(--fix);color:#fff}}
.mut{{color:var(--mut)}} .q ol{{padding-left:20px}} .q li{{margin:6px 0}}
#bar{{position:sticky;top:0;background:var(--bg);padding:8px 0;display:flex;gap:12px;align-items:center;border-bottom:1px solid var(--card)}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p>{report["pages"]} pages checked · {report["flagged"]} flagged ({html.escape(kinds)}) · {len(spot)} random clean pages to check the checks.<br>
Blue: what Preview selects. Red: the problem. Mark each card, then copy the results back into the chat.</p>
<div id="bar"><button id="copy">Copy results</button><span id="count"></span></div>
{questions}
{"".join(cards)}
<script>
const KEY='qa-{html.escape(book.book_id)}';let st={{}};try{{st=JSON.parse(localStorage.getItem(KEY)||'{{}}')}}catch(e){{}}
const save=()=>{{try{{localStorage.setItem(KEY,JSON.stringify(st))}}catch(e){{}}}};
function paint(){{let n=0;document.querySelectorAll('.card').forEach(c=>{{const s=st[c.dataset.page]||{{}};
c.classList.toggle('pass',s.v==='pass');c.classList.toggle('fix',s.v==='fix');
c.querySelector('.act').className='act'+(s.v?' on-'+s.v:'');if(s.v)n++;c.querySelector('input').value=s.note||''}});
document.getElementById('count').textContent=n+' of '+document.querySelectorAll('.card').length+' marked'}}
document.querySelectorAll('.card').forEach(c=>{{const p=c.dataset.page;
c.querySelectorAll('button').forEach(b=>b.onclick=()=>{{st[p]=Object.assign(st[p]||{{}},{{v:b.dataset.v}});save();paint()}});
c.querySelector('input').oninput=ev=>{{st[p]=Object.assign(st[p]||{{}},{{note:ev.target.value}});save()}}}});
document.getElementById('copy').onclick=()=>{{const rows=[...document.querySelectorAll('.card')].map(c=>{{const s=st[c.dataset.page]||{{}};
return 'p'+c.dataset.page+': '+(s.v||'unmarked')+(s.note?' – '+s.note:'')}});
navigator.clipboard.writeText('QA {html.escape(book.book_id)}\\n'+rows.join('\\n')).then(()=>{{document.getElementById('copy').textContent='Copied'}})}};
paint();
</script></body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc)
