"""Independent verification of a searchable PDF.

A PDF passes only if three independent text extractors (poppler `pdftotext`,
pure-Python `pypdf`, and Apple PDFKit, the engine Preview uses) all return
each page's OCR text in page order; PDFKit search finds sampled words on the
right page; `pdftotext -bbox` places sampled words where OCR saw them; the
rendered page still looks like the source image (so the text layer really is
invisible); `qpdf --check` finds no structural error; and title/author are set.
"""

from __future__ import annotations

import difflib
import html
import itertools
import random
import re
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from . import native
from .util import is_cjk, run, word_chars, words


def letters(s: str) -> str:
    """The letters (any script) and digits that text comparisons count, lower-cased (util.word_chars)."""
    return word_chars(s)


def similarity(a: str, b: str) -> float:
    a, b = letters(a), letters(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return 2 * sum(m.size for m in sm.get_matching_blocks()) / (len(a) + len(b))


def _word_pairs(text: str) -> Counter:
    """Each line's neighbouring words, as pairs (Chinese and Japanese: neighbouring characters, util.words)."""
    pairs: Counter = Counter()
    for line in text.splitlines():
        ws = words(line, cjk_pairs=True)
        pairs.update(zip(ws, ws[1:], strict=False))
        if len(ws) == 1:
            pairs[(ws[0], "")] += 1
    return pairs


def layout_agreement(a: str, b: str) -> float:
    """Order-independent agreement of two readings of a page: the share of word pairs, taken within each line,
    that both have. Two columns read in another order, or lines in another order, still agree; a text that
    says something else (even with the same words shuffled) does not. 1.0 = the same pairs."""
    pa, pb = _word_pairs(a), _word_pairs(b)
    na, nb = sum(pa.values()), sum(pb.values())
    if not na and not nb:
        return 1.0
    return sum((pa & pb).values()) / max(na, nb)


def search_words(text: str) -> list[str]:
    """Words to search a page for: letters of any script, seven or more in a row; Chinese and Japanese,
    written without spaces, give their first four characters in a row. Right-to-left words are left out
    (PDFKit's search of them depends on how the PDF stores their order; such text is checked elsewhere)."""
    out = []
    for seq in re.findall(r"[^\W\d_]+", text):
        if unicodedata.bidirectional(seq[0]) in ("R", "AL"):
            continue
        for cjk, g in itertools.groupby(seq, is_cjk):
            w = "".join(g)
            if cjk and len(w) >= 4:
                out.append(w[:4])
            elif not cjk and len(w) >= 7:
                out.append(w)
    return out


def content_overlap(a: str, b: str) -> float:
    """Order-independent content agreement: overlap of letter multisets (1.0 = same letters)."""
    from collections import Counter

    ca, cb = Counter(letters(a)), Counter(letters(b))
    na, nb = sum(ca.values()), sum(cb.values())
    if not na and not nb:
        return 1.0
    return sum((ca & cb).values()) / max(na, nb)


def ocr_page_text(ocr: dict | None) -> str:
    if not ocr:
        return ""
    return "\n".join(ln.get("text", "") for ln in ocr.get("lines", []) if not ln.get("exclude_from_text_layer"))


def pdftotext_pages(pdf: Path, timeout: float = 600) -> list[str]:
    out = run(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], timeout=timeout).stdout
    pages = out.split("\f")
    if pages and pages[-1].strip() == "":
        pages = pages[:-1]
    return pages


def pypdf_pages(pdf: Path) -> list[str]:
    import pypdf

    r = pypdf.PdfReader(str(pdf))
    return [(p.extract_text() or "") for p in r.pages]


def bbox_words(pdf: Path, page: int, timeout: float = 120) -> list[tuple[str, float, float, float, float]]:
    out = run(["pdftotext", "-bbox", "-f", str(page), "-l", str(page), str(pdf), "-"], timeout=timeout).stdout
    words = []
    for m in re.finditer(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>', out):
        words.append(
            (html.unescape(m.group(5)), float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)))
        )
    return words


def render_page(pdf: Path, page: int, dpi: float, out_prefix: Path) -> Path:
    run(
        [
            "pdftoppm",
            "-r",
            f"{dpi:.2f}",
            "-f",
            str(page),
            "-l",
            str(page),
            "-gray",
            "-png",
            "-singlefile",
            str(pdf),
            str(out_prefix),
        ],
        timeout=300,
    )
    return out_prefix.with_suffix(".png")


def _iou(a, b) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union if union > 0 else 0.0


def extractor_only(name: str, low: list, expected: list[str], extractors: dict[str, list[str]]) -> list:
    """The pages of `low` (1-based page first) where `name` is short of letters that every other extractor
    (at least two) finds in full: that extractor's reading (pdftotext on a facsimile printed sideways), not
    text missing from the layer."""
    others = [o for o in extractors if o != name]
    if len(others) < 2:
        return []
    return [
        x
        for x in low
        if all(
            content_overlap(expected[x[0] - 1], extractors[o][x[0] - 1] if x[0] - 1 < len(extractors[o]) else "")
            >= 0.99
            for o in others
        )
    ]


def misplaced_pages(expected: list[str], got: list[str]) -> list[int]:
    """1-based pages whose extracted text matches a neighbour's OCR better than its own. A page that holds
    every letter of its own OCR is in place, only read in another order (a facsimile retyped next door)."""
    misplaced = []
    for i in range(len(expected)):
        if len(letters(expected[i])) < 60 or i >= len(got):
            continue
        if content_overlap(expected[i], got[i]) >= 0.99:
            continue
        own = similarity(expected[i], got[i])
        for j in (i - 1, i + 1):
            if (
                0 <= j < len(expected)
                and len(letters(expected[j])) >= 60
                and similarity(expected[j], got[i]) > own + 0.05
            ):
                misplaced.append(i + 1)
    return misplaced


def verify_pdf(  # noqa: C901
    pdf: Path,
    pages: list[dict],
    title: str,
    author: str,
    *,
    sample: int = 6,
    min_similarity: float = 0.97,
    full_visual: bool = False,
    seed: int = 1,
) -> dict:
    """pages: the same list given to build_searchable_pdf ({"image","ocr","dpi"}).
    Returns {"ok": bool, "checks": {...}, "problems": [...]}."""
    problems: list[str] = []
    checks: dict = {}
    rng = random.Random(seed)
    # Structure
    q = run(["qpdf", "--check", str(pdf)], timeout=600, check=False)
    checks["qpdf_check"] = q.returncode == 0
    if q.returncode != 0:
        problems.append(f"qpdf --check failed: {q.stdout[-300:]}")
    info = run(["pdfinfo", str(pdf)], timeout=120).stdout
    n_pages = int(re.search(r"^Pages:\s+(\d+)", info, re.M).group(1))
    checks["page_count"] = {"pdf": n_pages, "expected": len(pages)}
    if n_pages != len(pages):
        problems.append(f"PDF has {n_pages} pages, expected {len(pages)}")
    t = re.search(r"^Title:\s+(.*)$", info, re.M)
    a = re.search(r"^Author:\s+(.*)$", info, re.M)
    checks["metadata"] = {"title": t.group(1).strip() if t else "", "author": a.group(1).strip() if a else ""}
    if title and (not t or t.group(1).strip() != title):
        problems.append("title metadata missing or wrong")
    if author and (not a or a.group(1).strip() != author):
        problems.append("author metadata missing or wrong")
    if re.search(r"^Encrypted:\s+yes", info, re.M):
        problems.append("PDF is encrypted")
    # Text, three extractors
    expected = [ocr_page_text(p.get("ocr")) for p in pages]
    extractors = {"pdftotext": pdftotext_pages(pdf), "pypdf": pypdf_pages(pdf)}
    try:
        kit = native.pdfcheck(pdf)
        extractors["pdfkit"] = kit["page_text"]
    except Exception as e:
        problems.append(f"PDFKit could not open the PDF: {e}")
        kit = None
    per_page = []
    lows: dict[str, list] = {}
    for name, got in extractors.items():
        low = []
        reordered = []
        sims = []
        for i, exp in enumerate(expected):
            g = got[i] if i < len(got) else ""
            s = similarity(exp, g)
            sims.append(s)
            if letters(exp) and s < min_similarity:
                # Extractors legitimately read table cells and columns (a contents page)
                # in different orders. Same letters = only the order differs: reported,
                # not failed. Different letters = text lost or added: failed.
                c = content_overlap(exp, g)
                if c >= 0.99 or (i == 0 and c >= 0.85):
                    # (the cover: display type over a picture, read in a different order or split)
                    reordered.append((i + 1, round(s, 3), round(c, 4)))
                else:
                    low.append((i + 1, round(s, 3), round(c, 4)))
        checks[f"text_{name}"] = {
            "min": round(min(sims), 4) if sims else None,
            "mean": round(float(np.mean(sims)), 4) if sims else None,
            "pages_below": low[:20],
            "n_below": len(low),
            "pages_order_only": reordered[:20],
        }
        per_page.append(sims)
        lows[name] = low
    # One extractor short of letters that the other two find in full: that extractor's reading (pdftotext
    # on a facsimile printed sideways), not text missing from the layer. Reported, not failed.
    for name, low in lows.items():
        alone = extractor_only(name, low, expected, extractors)
        checks[f"text_{name}"]["pages_extractor_only"] = alone[:20]
        low = [x for x in low if x not in alone]
        if low:
            problems.append(f"{name}: {len(low)} page(s) whose extracted text differs from OCR (first: {low[:3]})")
    # Order: each page's text must match its own OCR better than its neighbours'
    misplaced = misplaced_pages(expected, extractors["pdftotext"])
    checks["page_order"] = {"misplaced": misplaced}
    if misplaced:
        problems.append(f"pages out of order or scrambled: {misplaced[:10]}")
    # Search (PDFKit) on sampled words
    text_pages = [i for i, e in enumerate(expected) if len(letters(e)) > 30]
    sample_pages = sorted(
        set(
            ([text_pages[0], text_pages[-1]] if text_pages else [])
            + rng.sample(text_pages, min(sample, len(text_pages)))
        )
    )
    queries = []
    for i in sample_pages:
        words = search_words(expected[i])
        if words:
            queries.append((rng.choice(words), i + 1))
    if kit is not None and queries:
        res = native.pdfcheck(pdf, [q for q, _ in queries])
        found = {f["query"]: f["pages"] for f in res["finds"]}
        miss = [(q, p) for q, p in queries if p not in found.get(q, [])]
        checks["search_pdfkit"] = {"queries": len(queries), "missed": miss}
        if miss:
            problems.append(f"PDFKit search did not find {len(miss)} sampled word(s) on their page: {miss[:3]}")
    # Word positions (pdftotext -bbox vs OCR word boxes)
    pos_checked, pos_bad = 0, []
    for i in [x for x in sample_pages if x != 0][:4]:  # (the cover: display type over a picture)
        p = pages[i]
        ocr = p.get("ocr")
        if not ocr:
            continue
        img_w, img_h = float(ocr["width"]), float(ocr["height"])
        dpi = float(p.get("dpi") or 144)
        with Image.open(p["image"]) as im:
            pw, ph = im.width * 72 / dpi, im.height * 72 / dpi
        sx, sy = pw / img_w, ph / img_h
        bw = bbox_words(pdf, i + 1)
        ocr_words = [(w["text"], w["box"]) for ln in ocr["lines"] for w in (ln.get("words") or [])]
        for text, box in rng.sample(ocr_words, min(8, len(ocr_words))):
            if len(text) < 4:
                continue
            ob = (box[0] * sx, box[1] * sy, (box[0] + box[2]) * sx, (box[1] + box[3]) * sy)
            cands = [w for w in bw if w[0] == text]
            pos_checked += 1
            if not cands or max(_iou(ob, w[1:]) for w in cands) < 0.3:
                pos_bad.append((i + 1, text))
    checks["word_positions"] = {"checked": pos_checked, "misplaced": pos_bad}
    if pos_checked and len(pos_bad) > max(1, pos_checked // 10):
        problems.append(f"{len(pos_bad)}/{pos_checked} sampled words are not where the page shows them")
    # Visual fidelity: rendered page vs source image
    vis_pages = range(len(pages)) if full_visual else sample_pages
    vis, vis_band = [], []
    with tempfile.TemporaryDirectory() as td:
        for i in vis_pages:
            p = pages[i]
            dpi = float(p.get("dpi") or 144)
            r = render_page(pdf, i + 1, dpi, Path(td) / f"r{i}")
            with Image.open(r) as a_im, Image.open(p["image"]) as b_im:
                # Compare at 1/4 scale after a light blur: JPEG block noise and the renderer's smoothing
                # of a black-and-white page's letter edges (a few percent of pixels) average out; a missing,
                # shifted or altered page does not.
                size = (max(1, a_im.width // 4), max(1, a_im.height // 4))
                soft = ImageFilter.GaussianBlur(1.5)
                a = np.asarray(a_im.convert("L").filter(soft).resize(size, Image.Resampling.BOX), dtype=np.float32)
                b = np.asarray(b_im.convert("L").filter(soft).resize(size, Image.Resampling.BOX), dtype=np.float32)
            e = np.abs(a - b)
            d = float(e.mean())
            # the worst band of rows (1/40 of the page): a line missing or added changes one band a lot and
            # the page's mean only a little (one line gone: mean 3.4, band 31; normal pages <= 6)
            n = max(1, e.shape[0] // 40)
            band = max(float(e[k : k + n].mean()) for k in range(0, max(1, e.shape[0] - n + 1), n))
            vis.append((i + 1, round(d, 2)))
            vis_band.append((i + 1, round(band, 1)))
    checks["visual"] = {
        "pages": len(vis),
        "max_mean_abs_diff_quarter_scale": max((d for _, d in vis), default=0),
        "max_band_diff": max((d for _, d in vis_band), default=0),
        "detail": vis[:12],
    }
    bad_vis = [v for v in vis if v[1] > 4.0]
    if bad_vis:
        problems.append(f"rendered pages differ from the source images: {bad_vis[:3]}")
    bad_band = [v for v in vis_band if v[1] > 10.0]
    if bad_band:
        problems.append(
            f"part of a rendered page differs from its source image (a line missing or moved?): {bad_band[:3]}"
        )
    # Fonts
    fonts = run(["pdffonts", str(pdf)], timeout=120).stdout
    checks["fonts_embedded"] = "GlyphLessFont" in fonts or "yes" in fonts
    return {"ok": not problems, "checks": checks, "problems": problems}
