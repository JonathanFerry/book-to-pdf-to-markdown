"""Route A: an existing, unencrypted PDF.

Decision per book:

* **preserve** — every inked page already has a text layer that agrees with
  an independent OCR sample: the permanent artifact is the original file,
  byte for byte;
* **preserve-clean** — as above, but the file carries reader markup
  (highlights, ink, notes: PDF "markup annotations"). Those are the owner's
  highlights and must not travel with the book, so the artifact is a copy with
  markup annotations removed. Page content streams are untouched and verified
  identical;
* **repair** — some inked pages have no text: invisible OCR text is added to
  those pages of the (clean) copy;
* **rebuild** — the text layer disagrees with what the pages show (garbage
  text): pages are rendered and rebuilt as a new searchable PDF.

Encrypted PDFs are skipped, not decrypted.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pikepdf

from .. import imaging, ocr as ocr_mod, pdfverify
from ..pdfverify import letters, similarity
from ..util import Skip, atomic_copy, run

MARKUP_SUBTYPES = {
    "/Text",
    "/FreeText",
    "/Line",
    "/Square",
    "/Circle",
    "/Polygon",
    "/PolyLine",
    "/Highlight",
    "/Underline",
    "/Squiggly",
    "/StrikeOut",
    "/Stamp",
    "/Caret",
    "/Ink",
    "/FileAttachment",
    "/Sound",
    "/Redact",
    "/Popup",
}


def inspect_pdf(path: Path) -> dict:
    info = run(["pdfinfo", str(path)], timeout=120, check=False)
    if "Incorrect password" in info.stderr or "Encrypted:      yes" in info.stdout:
        raise Skip("PDF is encrypted; it is not decrypted (restriction respected)")
    try:
        pdf = pikepdf.open(path)
    except pikepdf.PasswordError:
        raise Skip("PDF is password-protected; skipped") from None
    with pdf:
        if pdf.is_encrypted:
            raise Skip("PDF is encrypted; it is not decrypted (restriction respected)")
        markup: dict[str, int] = {}
        markup_pages = 0
        content_hashes = []
        for page in pdf.pages:
            annots: Any = page.obj.get("/Annots") or []
            has = False
            for a in annots:
                st = str(a.get("/Subtype"))
                if st in MARKUP_SUBTYPES:
                    markup[st] = markup.get(st, 0) + 1
                    has = True
            markup_pages += has
            content_hashes.append(_content_hash(page))
        meta = {str(k)[1:]: str(v) for k, v in pdf.docinfo.items()} if pdf.docinfo else {}
        return {
            "pages": len(pdf.pages),
            "markup": markup,
            "markup_pages": markup_pages,
            "content_hashes": content_hashes,
            "docinfo": meta,
        }


def _content_hash(page) -> str:
    h = hashlib.sha256()
    for s in (
        page.obj.get("/Contents")
        if isinstance(page.obj.get("/Contents"), pikepdf.Array)
        else [page.obj.get("/Contents")]
    ):
        if s is not None:
            h.update(s.read_bytes())
    return h.hexdigest()


def page_labels(path: Path) -> list[str] | None:
    """The PDF's /PageLabels as shown by readers ("i", "1", …), or None if it has none."""
    with pikepdf.open(path) as pdf:
        if "/PageLabels" not in pdf.Root:
            return None
        return [str(p.label) for p in pdf.pages]


def clean_copy(src: Path, dst: Path) -> dict:
    """Copy of `src` without markup annotations. Verifies page contents unchanged."""
    before = inspect_pdf(src)
    atomic_copy(src, dst)
    removed = 0
    with pikepdf.open(dst, allow_overwriting_input=True) as pdf:
        for page in pdf.pages:
            annots = page.obj.get("/Annots")
            if not annots:
                continue
            keep = pikepdf.Array([a for a in annots if str(a.get("/Subtype")) not in MARKUP_SUBTYPES])
            removed += len(annots) - len(keep)
            if len(keep):
                page.obj.Annots = keep
            else:
                del page.obj["/Annots"]
        pdf.save(dst.with_name(f".{dst.name}.tmp"))
    dst.with_name(f".{dst.name}.tmp").replace(dst)
    after = inspect_pdf(dst)
    if after["markup"]:
        raise RuntimeError(f"markup annotations remain after cleaning: {after['markup']}")
    if after["content_hashes"] != before["content_hashes"]:
        raise RuntimeError("page content streams changed while cleaning annotations")
    return {"removed": removed, "pages": after["pages"], "content_unchanged": True}


def page_text_and_ink(pdf: Path, workdir: Path, dpi: int = 40) -> list[dict]:
    """Per page: text-layer characters and ink fraction of the render (annotations hidden)."""
    layer = ocr_mod.text_layer_pages(pdf)
    run(
        ["pdftoppm", "-hide-annotations", "-r", str(dpi), "-gray", "-png", str(pdf), str(workdir / "ink")], timeout=1800
    )
    renders = sorted(workdir.glob("ink-*.png"))
    out = []
    for i, page in enumerate(layer):
        chars = sum(len(ln["text"]) for ln in page["lines"])
        ink = None
        if i < len(renders):
            st = imaging.stats(imaging.load_gray(renders[i]))
            ink = st.ink_fraction
        out.append({"page": i + 1, "chars": chars, "ink": ink, "layer": page})
    return out


def render_page(pdf: Path, page: int, dst: Path, dpi: int = 300) -> None:
    """Render one PDF page to the PNG `dst` (annotations hidden). pdftoppm writes to a temporary name that
    is renamed onto `dst` only once the render is complete, so a run stopped mid-render never leaves a
    cut-off page behind for the next run to reuse."""
    tmp = imaging.partial_path(dst)
    try:
        run(
            [
                "pdftoppm",
                "-hide-annotations",
                "-r",
                str(dpi),
                "-f",
                str(page),
                "-l",
                str(page),
                "-png",
                "-singlefile",
                str(pdf),
                str(tmp.with_suffix("")),
            ],
            timeout=600,
        )
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def render_pages(pdf: Path, pages: list[int], out_dir: Path, dpi: int = 300) -> dict[int, Path]:
    """Render the given pages, reusing earlier renders that are complete (a resumed run) and redoing any
    that are not (a cut-off file from a run that was stopped by an older version)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    res = {}
    for p in pages:
        target = out_dir / f"page_{p:04d}.png"
        if not imaging.is_complete_image(target):
            render_page(pdf, p, target, dpi)
        res[p] = target
    return res


def text_layer_agreement(
    layer_pages: list[dict], ocr_results: dict[int, dict], measure: Callable[[str, str], float] = similarity
) -> dict[int, float]:
    """Agreement of the PDF's own text with Vision OCR of the rendered page (sampled pages): by default the
    in-order similarity. Recorded for the record; the decision is `text_layer_checks`."""
    agree = {}
    for p, o in ocr_results.items():
        lt = "\n".join(ln["text"] for ln in layer_pages[p - 1]["lines"])
        ot = "\n".join(ln["text"] for ln in o.get("lines", []))
        if len(letters(ot)) >= 40:
            agree[p] = round(measure(lt, ot), 4)
    return agree


# pages whose text layer is compared with OCR: evenly spread over the book from its first page with a layer to
# its last, at least this many (all of a shorter book's), one in 25 in a longer book, at most the larger number
LAYER_SAMPLE_MIN, LAYER_SAMPLE_MAX = 8, 16
# a page whose layer has less than this share of the letters its ink suggests (the book's median letters per
# ink) is compared too: a layer holding a page's first line only, or nothing of a column
SHORT_LAYER_SHARE = 0.4


def layer_sample(per_page: list[dict]) -> list[int]:
    """The pages to compare with OCR (`page_text_and_ink` rows): every page with a text layer (20 characters or
    more) is a candidate. An even spread of them that starts at the first and ends at the last, plus every page
    whose layer is short for its ink."""
    textp = [p for p in per_page if p["chars"] >= 20]
    if not textp:
        return []
    n = min(LAYER_SAMPLE_MAX, max(LAYER_SAMPLE_MIN, len(textp) // 25))
    pages = [p["page"] for p in textp]
    if len(pages) <= n:
        sample = set(pages)
    else:  # n picks, the first and last included, the gaps between them differing by one page at most
        sample = {pages[round(i * (len(pages) - 1) / (n - 1))] for i in range(n)}
    inked = [p for p in textp if (p["ink"] or 0) > 0.002]
    if inked:
        rates = sorted(p["chars"] / p["ink"] for p in inked)
        median = rates[len(rates) // 2]
        short = sorted(
            (p["chars"] / p["ink"], p["page"]) for p in inked if p["chars"] / p["ink"] < SHORT_LAYER_SHARE * median
        )
        sample.update(page for _, page in short[:LAYER_SAMPLE_MAX])
    return sorted(sample)


Box = tuple[float, float, float, float]
# Images that cover this share of a page or more, together, are the page itself (a scan or a photographed page,
# whose words are all pixels): its text layer is compared with every word OCR reads on it.
PAGE_IMAGE_SHARE = 0.8
# An image smaller than this share of the page is not a figure (a rule, an ornament, a logo)
FIGURE_MIN_SHARE = 0.01
# An image is a figure, whose words the layer can't have, when the layer has at most this many words on it (a
# scan's layer has all of its words there; a vector label or two over a picture is allowed)
FIGURE_LAYER_WORDS_MAX = 2


def _mul(m: tuple, n: tuple) -> tuple:
    """The PDF matrix product m x n, each (a, b, c, d, e, f)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a * a2 + b * c2,
        a * b2 + b * d2,
        c * a2 + d * c2,
        c * b2 + d * d2,
        e * a2 + f * c2 + e2,
        e * b2 + f * d2 + f2,
    )


def _image_rects(ops, resources, ctm: tuple, depth: int = 0) -> list[Box]:
    """User-space boxes (x0, y0, x1, y1) of the images a content stream draws: image XObjects, inline images,
    and those of form XObjects it draws (a few levels deep)."""
    out: list[Box] = []
    stack: list[tuple] = []
    xobjects = resources.get("/XObject") if resources is not None else None
    for ins in ops:
        op = str(ins.operator)
        if op == "q":
            stack.append(ctm)
        elif op == "Q":
            ctm = stack.pop() if stack else ctm
        elif op == "cm" and len(ins.operands) == 6:
            ctm = _mul(tuple(float(v) for v in ins.operands), ctm)
        elif op in ("INLINE IMAGE", "BI"):
            out.append(_unit_square(ctm))
        elif op == "Do" and xobjects is not None and ins.operands:
            xo = xobjects.get(ins.operands[0])
            if xo is None:
                continue
            sub = str(xo.get("/Subtype"))
            if sub == "/Image":
                out.append(_unit_square(ctm))
            elif sub == "/Form" and depth < 4:
                m = tuple(float(v) for v in xo.get("/Matrix", [1, 0, 0, 1, 0, 0]))
                try:
                    inner = pikepdf.parse_content_stream(xo)
                except pikepdf.PdfError:
                    continue
                out += _image_rects(inner, xo.get("/Resources", resources), _mul(m, ctm), depth + 1)
    return out


def _unit_square(m: tuple) -> Box:
    a, b, c, d, e, f = m
    xs = [e, e + a, e + c, e + a + c]
    ys = [f, f + b, f + d, f + b + d]
    return (min(xs), min(ys), max(xs), max(ys))


def page_image_boxes(pdf: Path, pages: list[int]) -> dict[int, list[Box]]:
    """Where the given pages draw images: boxes (x0, y0, x1, y1) as shares of the page as it is shown (its crop
    box, turned by /Rotate, from the top left), so in the frame of OCR of a render. A page that can't be read
    gives no boxes."""
    return {n: v["boxes"] for n, v in page_images(pdf, pages).items()}


def page_images(pdf: Path, pages: list[int]) -> dict[int, dict]:
    """`page_image_boxes` of the given pages, and each page's turn (/Rotate: 0, 90, 180 or 270), as
    {page: {"boxes": [...], "turn": t}}."""
    out: dict[int, dict] = {}
    with pikepdf.open(pdf) as doc:
        for n in pages:
            page = doc.pages[n - 1]
            try:
                cx0, cy0, cx1, cy1 = (float(v) for v in page.cropbox)
                rects = _image_rects(pikepdf.parse_content_stream(page), page.resources, (1, 0, 0, 1, 0, 0))
                turn = int(page.obj.get("/Rotate", 0)) % 360
            except (pikepdf.PdfError, ValueError, TypeError, KeyError):
                out[n] = {"boxes": [], "turn": 0}
                continue
            cx0, cx1, cy0, cy1 = min(cx0, cx1), max(cx0, cx1), min(cy0, cy1), max(cy0, cy1)
            w, h = cx1 - cx0, cy1 - cy0
            boxes: list[Box] = []
            if w <= 0 or h <= 0:
                out[n] = {"boxes": boxes, "turn": turn}
                continue
            for x0, y0, x1, y1 in rects:
                fx0, fx1 = max(0.0, (x0 - cx0) / w), min(1.0, (x1 - cx0) / w)
                fy0, fy1 = max(0.0, (cy1 - y1) / h), min(1.0, (cy1 - y0) / h)  # from the top
                if fx1 <= fx0 or fy1 <= fy0:
                    continue
                if turn == 90:  # shown turned clockwise: (x, y) to (1 - y, x)
                    fx0, fy0, fx1, fy1 = 1 - fy1, fx0, 1 - fy0, fx1
                elif turn == 180:
                    fx0, fy0, fx1, fy1 = 1 - fx1, 1 - fy1, 1 - fx0, 1 - fy0
                elif turn == 270:  # (x, y) to (y, 1 - x)
                    fx0, fy0, fx1, fy1 = fy0, 1 - fx1, fy1, 1 - fx0
                boxes.append((round(fx0, 4), round(fy0, 4), round(fx1, 4), round(fy1, 4)))
            out[n] = {"boxes": boxes, "turn": turn}
    return out


def _covered(boxes: list[Box], grid: int = 50) -> float:
    """The share of the page the boxes cover together."""
    cells = set()
    for x0, y0, x1, y1 in boxes:
        for i in range(int(x0 * grid), min(grid, int(x1 * grid + 0.999))):
            for j in range(int(y0 * grid), min(grid, int(y1 * grid + 0.999))):
                cells.add((i, j))
    return len(cells) / grid**2


def _layer_points(layer: dict, turn: int) -> list[tuple[float, float]]:
    """The centres of a text layer's words as shares of the page as it is shown. Poppler gives a turned page's
    words in the shown frame, but its width and height unturned."""
    w, h = float(layer.get("width") or 0), float(layer.get("height") or 0)
    if turn in (90, 270):
        w, h = h, w
    if w <= 0 or h <= 0:
        return []
    out = []
    for ln in layer.get("lines", []):
        for wd in ln.get("words") or [{"box": ln.get("box") or [0, 0, 0, 0]}]:
            x0, y0, bw, bh = (float(v) for v in (wd.get("box") or [0, 0, 0, 0]))
            out.append(((x0 + bw / 2) / w, (y0 + bh / 2) / h))
    return out


def figure_regions(boxes: list[Box], layer: dict, turn: int = 0) -> list[Box]:
    """The page's figures: images whose words (labels in a chart or map, a facsimile, a screenshot, code shown as
    a picture) can't be in a text layer, so OCR's words on them are no evidence against it. An image is one when
    it covers 1% of the page or more and the layer has at most two words on it, and the page's images cover
    less than 80% of it together. A scan with its OCR layer (the layer's words are on its image), and a page
    that is an image, have none: their layer is compared with every word OCR reads."""
    big = [b for b in boxes if (b[2] - b[0]) * (b[3] - b[1]) >= FIGURE_MIN_SHARE]
    if not big or _covered(boxes) >= PAGE_IMAGE_SHARE:
        return []
    points = _layer_points(layer, turn)
    return [b for b in big if sum(pdfverify.inside(pt, b) for pt in points) <= FIGURE_LAYER_WORDS_MAX]


def text_layer_checks(
    layer_pages: list[dict], ocr_results: dict[int, dict], figures: dict[int, list[Box]] | None = None
) -> dict[int, dict]:
    """`pdfverify.layer_check` of each OCR'd page against its text layer (pages OCR read too little of are
    left out); OCR's words on a page's `figures` (`figure_regions`) don't count against the layer."""
    out = {}
    for p, o in ocr_results.items():
        c = pdfverify.layer_check(layer_pages[p - 1], o, (figures or {}).get(p, ()))
        if c is not None:
            out[p] = c
    return out


def layer_verdict(checks: dict[int, dict], layer_texts: dict[int, str], languages: str) -> dict:
    """What the checks say about the text layer. `bad`: pages whose layer disagrees with confident OCR, or
    with OCR of a script Vision reads: one is enough to rebuild the book from OCR (a wrong page can't hide
    behind agreeing ones). `unchecked`: {page: script} where the layer is in a script Vision can't read and
    OCR is weak (it read the page as junk), so OCR is no evidence against the layer. When OCR reads such a page
    confidently in another script, the layer is wrong (a Greek- or Chinese-letter layer over an English page:
    a broken font encoding), and the page is bad. `figures`: pages with a figure (checked without OCR's words
    on it, `figure_regions`) whose layer still disagrees. They alone don't rebuild the book: a picture can hide
    text in ways no check sees, and rebuilding would throw away every other page's correct layer. The book
    stops for review instead (`text_layer_figure_pages`)."""
    bad, unchecked, figures = [], {}, []
    for p, c in sorted(checks.items()):
        if c["agrees"]:
            continue
        script = ocr_mod.unreadable_script(layer_texts.get(p, ""), languages)
        if script and c["ocr_confidence"] < pdfverify.OCR_CONFIDENT:
            unchecked[p] = script
        elif "figure_words" in c:
            figures.append(p)
        else:
            bad.append(p)
    return {"bad": bad, "unchecked": unchecked, "figures": figures}


def is_bitonal(path) -> bool:
    """Every image the PDF draws is black and white (1 bit): a scan made in pure black and white."""
    import subprocess

    try:
        out = subprocess.run(["pdfimages", "-list", str(path)], capture_output=True, text=True, timeout=300).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    rows = [ln.split() for ln in out.splitlines()[2:] if ln.strip()]
    bpc = [r[6] for r in rows if len(r) > 6 and r[2] == "image"]
    return bool(bpc) and all(b == "1" for b in bpc)
