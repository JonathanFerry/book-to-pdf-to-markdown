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
import io
import os
import re
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pikepdf
from PIL import Image

from .. import imaging, ocr as ocr_mod, pdfverify
from ..ocrfix import wordlist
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


BLANK_INK = 0.002  # a page with a smaller share of dark pixels than this is blank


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


def _stream_is_damaged(stream) -> bool:
    """True when the data of a text or picture stream stops early or can't be decoded."""
    f = stream.get("/Filter")
    data = stream.read_raw_bytes()
    for name in [str(x) for x in f] if isinstance(f, pikepdf.Array) else [str(f)]:
        if name == "/FlateDecode":
            inflate = zlib.decompressobj(-15)  # without the checksum at the end, which some programs leave out
            try:
                data = inflate.decompress(data[2:])
            except zlib.error:
                return True
            if not inflate.eof:
                return True
        elif name == "/DCTDecode":
            try:
                with Image.open(io.BytesIO(data)) as im:
                    im.load()
            except (OSError, SyntaxError, ValueError):
                return True
            return False
        else:
            return False  # none, or a kind not checked here
    return False


def _page_streams(page) -> list:
    """The page's content streams and pictures, and those of the forms it draws."""
    contents = page.obj.get("/Contents")
    out = list(contents) if isinstance(contents, pikepdf.Array) else [contents]
    todo, seen = [page.resources], set()
    while todo:
        res = todo.pop()
        for x in ((res or {}).get("/XObject") or {}).values():
            if x.objgen in seen:
                continue
            seen.add(x.objgen)
            out.append(x)
            todo.append(x.get("/Resources"))
    return [s for s in out if isinstance(s, pikepdf.Stream)]


def damaged_pages(pdf: Path) -> list[int]:
    """Pages (1-based) with text or a picture whose data is cut off or broken. Viewers and the text tools show
    what is left of such a page without an error. `qpdf --check` decodes every stream and warns, but it also
    warns about harmless faults in a file's structure, so its warning only starts this search."""
    if run(["qpdf", "--check", str(pdf)], timeout=600, check=False).returncode == 0:
        return []
    with pikepdf.open(pdf) as doc:
        return [n for n, page in enumerate(doc.pages, 1) if any(_stream_is_damaged(s) for s in _page_streams(page))]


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


def pages_without_text(per_page: list[dict]) -> tuple[list[int], list[int]]:
    """Of the pages with next to no text layer, those with ink on them (to be read) and those without (blank)."""
    bare = [p for p in per_page if p["chars"] < 20]
    inked = [p["page"] for p in bare if (p["ink"] or 0) > BLANK_INK]
    return inked, [p["page"] for p in bare if (p["ink"] or 0) <= BLANK_INK]


def has_words(ocr: dict) -> bool:
    """Whether OCR of a nearly empty page found words, rather than specks or the other side showing through: at
    least two words of three letters or more on lines it is sure of, or one of five, and one of them in the
    dictionary (where the system has one)."""
    sure = [ln.get("text") or "" for ln in ocr.get("lines", []) if float(ln.get("confidence", 0)) >= 0.5]
    ws = [w for t in sure for w in re.findall(r"[^\W\d_]{3,}", t)]
    return (len(ws) >= 2 or any(len(w) >= 5 for w in ws)) and (
        not wordlist.dictionary() or any(wordlist.known_word(w.lower()) for w in ws)
    )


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
# An image smaller than this share of the page is not a figure (a rule, an ornament, a logo)
FIGURE_MIN_SHARE = 0.01
# An image is the picture of a page (a scan, a photographed page), not a figure, when more than this many of the
# layer's words lie on it unseen (not drawn, or covered by the image): the layer reads the picture, so OCR's
# words on it are compared like any others. A vector label or title drawn over a picture is seen, and doesn't
# count.
FIGURE_LAYER_WORDS_MAX = 2
# Images that touch or overlap are one picture (a scan cut into strips or tiles, a figure in pieces): a shared
# edge within this share of the page (about 1 pt on a book page), the two spans along it overlapping by half the
# shorter one or more
TOUCH_TOLERANCE = 0.002
TOUCH_SPAN_MIN = 0.5
# A page whose pictures cover this share of it or more, one of them read by the layer (a page picture), is a
# scan: none of its pictures is a figure (a layer that reads part of a scan must read all of it)
SCAN_COVER_MIN = 0.5
# A figure covering this share of the page or more, with most of the page's layer words on it, is the page's
# background (`backgrounds`): its words are the page's text, never lettering over a picture
BACKGROUND_COVER = 0.5
# The renders that tell which words are pixels of an image (`page_inks`): pixels per inch. The page is rendered
# without its images twice, on a white and on a black ground: a pixel is drawn (a mark of the page's own, of any
# colour) where the two agree, and ground or picture where they differ.
INK_DPI = 150
# a pixel is ink when it differs this much from its word's ground (the median of the word's box), 0-255
INK_CONTRAST = 40
# a pixel of the render without images is seen on the page when the page's render is this close to it there
# (or at a neighbouring pixel: anti-aliased edges blend with what lies under them); the renders on the two
# grounds agree (the pixel is drawn) when they are this close
INK_SAME = 64
# Drawn lettering over a busy picture is a small part of the page's ink in its box (most of the box is the
# picture's light and dark): it is lettering still when its seen drawn ink covers this share of the box or more,
# across this share of the box's rows or more (a word's letters; a rule or a frame line across a picture's word
# fills a few rows only, and a vertical one little of the box).
LETTERING_INK = 0.08
LETTERING_ROWS = 0.4
# A failing page whose layer lacks words (recall) but whose own words are all printed (precision) stops for
# review instead of rebuilding the book when this share of the missing words or more are drawn as shapes, not
# set as text: lettering turned into outlines (a diagram's labels, a logo), which a correct layer lacks too.
DRAWN_SHARE = 0.5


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


_PATH_OPS = {"m": 2, "l": 2, "c": 6, "v": 4, "y": 4}
_FILL_OPS = {"f", "F", "f*", "B", "B*", "b", "b*"}


def _pattern_draws_image(pattern, depth: int) -> bool:
    """A tiling pattern (a stream) whose cell draws an image."""
    if not isinstance(pattern, pikepdf.Stream) or depth >= 4:
        return False
    try:
        ops = pikepdf.parse_content_stream(pattern)
    except pikepdf.PdfError:
        return False
    return bool(_image_rects(ops, pattern.get("/Resources"), (1, 0, 0, 1, 0, 0), depth + 1))


def _image_rects(ops, resources, ctm: tuple, depth: int = 0) -> list[Box]:
    """User-space boxes (x0, y0, x1, y1) of the images a content stream draws: image XObjects, inline images,
    those of form XObjects it draws (a few levels deep), and areas filled with a tiling pattern whose cell
    draws an image (the filled path's box)."""
    out: list[Box] = []
    stack: list[tuple] = []
    patterns = resources.get("/Pattern") if resources is not None else None
    fill_image = False  # the fill colour is a pattern that draws an image
    path: list[tuple[float, float]] = []
    for ins in ops:
        op = str(ins.operator)
        if op == "q":
            stack.append((ctm, fill_image))
        elif op == "Q":
            ctm, fill_image = stack.pop() if stack else (ctm, fill_image)
        elif op == "cm" and len(ins.operands) == 6:
            ctm = _mul(tuple(float(v) for v in ins.operands), ctm)
        elif op in ("cs", "sc", "g", "rg", "k", "scn"):
            fill_image = op == "scn" and _pattern_fill(ins.operands, patterns, depth)
        elif op == "re" or op in _PATH_OPS:
            if fill_image:  # (paths filled otherwise, glyph outlines among them, are not followed)
                path += _path_points(op, [float(v) for v in ins.operands])
        elif op in _FILL_OPS or op in ("S", "s", "n"):
            if op in _FILL_OPS and fill_image and path:
                out.append(_bounds([_apply(ctm, x, y) for x, y in path]))
            path = []
        elif op in ("INLINE IMAGE", "BI"):
            out.append(_unit_square(ctm))
        elif op == "Do" and ins.operands:
            out += _xobject_rects(resources, ins.operands[0], ctm, depth)
    return out


def _pattern_fill(operands, patterns, depth: int) -> bool:
    """`scn` sets the fill colour to a tiling pattern whose cell draws an image."""
    last = operands[-1] if operands else None
    return (
        isinstance(last, pikepdf.Name) and patterns is not None and _pattern_draws_image(patterns.get(str(last)), depth)
    )


def _path_points(op: str, vals: list[float]) -> list[tuple[float, float]]:
    """The points a path operator adds (a rectangle's two corners)."""
    if op == "re":
        return [(vals[0], vals[1]), (vals[0] + vals[2], vals[1] + vals[3])] if len(vals) == 4 else []
    return list(zip(vals[::2], vals[1::2], strict=True)) if len(vals) == _PATH_OPS[op] else []


def _apply(m: tuple, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _bounds(pts: list[tuple[float, float]]) -> Box:
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def _xobject_rects(resources, name, ctm: tuple, depth: int) -> list[Box]:
    """The image boxes of drawing the XObject `name`: an image's own, or those a form draws (a few levels deep)."""
    xobjects = resources.get("/XObject") if resources is not None else None
    xo = xobjects.get(name) if xobjects is not None else None
    if xo is None:
        return []
    sub = str(xo.get("/Subtype"))
    if sub == "/Image":
        return [_unit_square(ctm)]
    if sub != "/Form" or depth >= 4:
        return []
    m = tuple(float(v) for v in xo.get("/Matrix", [1, 0, 0, 1, 0, 0]))
    try:
        inner = pikepdf.parse_content_stream(xo)
    except pikepdf.PdfError:
        return []
    return _image_rects(inner, xo.get("/Resources", resources), _mul(m, ctm), depth + 1)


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


def _layer_boxes(layer: dict, turn: int) -> list[Box]:
    """The boxes of a text layer's words as shares of the page as it is shown. Poppler gives a turned page's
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
            out.append((x0 / w, y0 / h, (x0 + bw) / w, (y0 + bh) / h))
    return out


def _centre(box: Box) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


class PageInks:
    """A page rendered at one size as it is shown (`shown`), without its images on a white ground (`bare`) and on
    a black ground (`bare_black`), and without its text (`textless`), as 8-bit grey arrays. What a word's box
    shows is drawn (vector text or shapes of any colour: the same on both grounds) or is pixels of an image
    (which leave the renders without images: ground there, white in one and black in the other); a text layer's
    word is seen when taking the text away changes the page there."""

    def __init__(self, shown, bare, bare_black, textless=None) -> None:
        import numpy as np

        self.shown = np.asarray(shown, dtype=np.int16)
        self.bare = np.asarray(bare, dtype=np.int16)
        self.bare_black = np.asarray(bare_black, dtype=np.int16)
        self.textless = None if textless is None else np.asarray(textless, dtype=np.int16)
        for other in (self.bare, self.bare_black, self.textless):
            if other is not None and other.shape != self.shown.shape:
                raise ValueError(f"renders differ in size: {self.shown.shape} and {other.shape}")

    def _span(self, box: Box):
        h, w = self.shown.shape
        x0, x1 = max(0, int(box[0] * w) - 1), min(w, int(box[2] * w + 0.999) + 1)
        y0, y1 = max(0, int(box[1] * h) - 1), min(h, int(box[3] * h + 0.999) + 1)
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        return slice(y0, y1), slice(x0, x1)

    def _cut(self, box: Box, other=None):
        span = self._span(box)
        if span is None:
            return None
        return self.shown[span], (self.bare if other is None else other)[span]

    @staticmethod
    def _ink(a):
        import numpy as np

        return np.abs(a - np.median(a)) > INK_CONTRAST

    @staticmethod
    def _seen(a, b):
        """Where the bare render's pixels are on the page too: the renders agree there or next to it."""
        import numpy as np

        d = np.pad(np.abs(a - b), 1, mode="edge")
        h, w = a.shape
        near = np.min([d[i : i + h, j : j + w] for i in range(3) for j in range(3)], axis=0)
        return near <= INK_SAME

    def _drawn_ink(self, box: Box):
        """(drawn ink, drawn ink seen on the page, ink on the page, the box's pixels, the share of the box's rows
        with seen drawn ink) in the box; None for a box
        too small to tell. Drawn ink is where the renders without images on the white and the black ground agree
        (a mark of the page's own, of any colour: not ground, not picture) and stands out from the box's ground in
        either render (light lettering in the black one, dark in the white one): marks, not a flat fill."""
        import numpy as np

        span = self._span(box)
        if span is None:
            return None
        a, b, k = self.shown[span], self.bare[span], self.bare_black[span]
        drawn = (np.abs(b - k) <= INK_SAME) & (self._ink(b) | self._ink(k))
        seen = drawn & self._seen(a, b)
        rows = float(seen.any(axis=1).mean())
        return int(drawn.sum()), int(seen.sum()), int(self._ink(a).sum()), a.size, rows

    def drawn(self, box: Box) -> bool:
        """What the box shows is drawn, not pixels of an image: the renders without images have drawn ink there
        (whatever its colour), at least half of it is seen on the page, and it is a fair part of the page's ink
        there, or (lettering over a busy picture, whose light and dark are most of the box's ink) it covers
        LETTERING_INK of the box across LETTERING_ROWS of its rows. A box too small or blank to tell is drawn (no
        evidence that a word is part of a picture)."""
        r = self._drawn_ink(box)
        if r is None:
            return True
        drawn, seen, page_ink, area, rows = r
        if page_ink == 0:
            return True
        if drawn < max(3, 0.02 * area):
            return False  # nothing is drawn there without the images
        if seen < 0.5 * drawn:
            return False
        return seen >= 0.25 * page_ink or (seen >= LETTERING_INK * area and rows >= LETTERING_ROWS)

    def seen(self, box: Box) -> bool:
        """A text layer's word in the box is seen on the page: taking the page's text away changes it there. Not
        so for an invisible layer (an OCR layer over a scan) or text an image covers (a scan laid over its
        text). Without the textless render: the bare render has ink there, and half of it is on the page."""
        if self.textless is None:
            r = self._drawn_ink(box)
            if r is None:
                return True
            drawn, seen, _page_ink, area, _rows = r
            return drawn >= max(3, 0.02 * area) and seen >= 0.5 * drawn
        import numpy as np

        cut = self._cut(box, self.textless)
        if cut is None:
            return True
        a, t = cut
        return int((np.abs(a - t) > INK_CONTRAST).sum()) >= max(3, 0.02 * a.size)


def _each_content(pdf, edit) -> None:
    """Call `edit(stream)` on each page's content and on the content of every form XObject and tiling pattern
    the pages draw (through their resources, a few levels deep), once each."""
    done: set[tuple[int, int]] = set()

    def forms(res, depth: int) -> None:
        if res is None or depth > 8:
            return
        streams = []
        xobjects, patterns = res.get("/XObject"), res.get("/Pattern")
        if xobjects is not None:
            streams += [xobjects[n] for n in list(xobjects.keys())]
            streams = [x for x in streams if isinstance(x, pikepdf.Stream) and str(x.get("/Subtype")) == "/Form"]
        if patterns is not None:
            streams += [p for p in (patterns[n] for n in list(patterns.keys())) if isinstance(p, pikepdf.Stream)]
        for xo in streams:
            if xo.objgen in done:
                continue
            if xo.objgen != (0, 0):
                done.add(xo.objgen)
            edit(xo)
            forms(xo.get("/Resources"), depth + 1)

    for page in pdf.pages:
        if "/Contents" in page.obj:
            page.contents_coalesce()
            edit(page.obj.Contents)
        forms(page.obj.get("/Resources"), 0)


def _drop_ops(stream, drop) -> None:
    """Rewrite a content stream without the operations `drop(operator name, inside a text object)` picks."""
    try:
        ops = pikepdf.parse_content_stream(stream)
    except pikepdf.PdfError:
        return
    kept, in_text = [], False
    for ins in ops:
        op = str(ins.operator)
        if op == "BT":
            in_text = True
        if not drop(op, in_text):
            kept.append(ins)
        if op == "ET":
            in_text = False
    if len(kept) != len(ops):
        stream.write(pikepdf.unparse_content_stream(kept))


def _strip_text(pdf) -> None:
    """Take every text object (BT … ET) out of a PDF's pages and their forms, in place."""
    _each_content(pdf, lambda st: _drop_ops(st, lambda op, in_text: in_text))


def _strip_images(pdf) -> None:
    """Take every image out of a PDF's pages, in place: image XObjects become an empty form (in the pages', their
    forms' and their tiling patterns' resources, so wherever they are drawn), and inline images are dropped from
    that content."""
    empty = pdf.make_indirect(pikepdf.Stream(pdf, b""))
    empty.Type, empty.Subtype, empty.BBox = pikepdf.Name.XObject, pikepdf.Name.Form, [0, 0, 0, 0]

    def no_images(res) -> None:
        xobjects = res.get("/XObject") if res is not None else None
        if xobjects is None:
            return
        for name in list(xobjects.keys()):
            if isinstance(xobjects[name], pikepdf.Stream) and str(xobjects[name].get("/Subtype")) == "/Image":
                xobjects[name] = empty

    def edit(stream) -> None:
        _drop_ops(stream, lambda op, _in_text: op == "INLINE IMAGE")
        no_images(stream.get("/Resources"))

    _each_content(pdf, edit)
    for page in pdf.pages:
        no_images(page.obj.get("/Resources"))


def _on_ground(pdf, grey: float) -> None:
    """Draw each of a PDF's pages on a ground of this grey (0 black, 1 white), in place."""
    for page in pdf.pages:
        x0, y0, x1, y1 = (float(v) for v in page.mediabox)
        fill = f"q {grey} g {x0:.2f} {y0:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re f Q\n".encode()
        page.contents_add(pikepdf.Stream(pdf, fill), prepend=True)


def page_inks(pdf: Path, pages: list[int], workdir: Path, dpi: int = INK_DPI) -> dict[int, PageInks]:
    """`PageInks` of the given pages: a copy of those pages is rendered as it is, without its images (on a white
    and on a black ground), and without its text, the four at once. A page that can't be rendered so is left out
    (its words are then never taken for pixels of a picture)."""
    if not pages:
        return {}
    import numpy as np
    from PIL import Image

    workdir.mkdir(parents=True, exist_ok=True)
    shown_pdf, textless_pdf = workdir / "shown.pdf", workdir / "textless.pdf"
    bare_pdf, black_pdf = workdir / "bare.pdf", workdir / "black.pdf"
    try:
        with pikepdf.open(pdf) as src, pikepdf.new() as sub:
            for n in pages:
                page = src.pages[n - 1]
                sub.pages.append(page)
                copy = sub.pages[-1]
                # what the page inherits from its page tree, which the copy has no longer
                for key in ("/Rotate", "/MediaBox", "/CropBox", "/Resources"):
                    if key not in copy.obj:
                        value = page.obj.get(key) if key in page.obj else _inherited(page.obj, key)
                        if value is not None:
                            copy.obj[key] = sub.copy_foreign(value) if isinstance(value, pikepdf.Object) else value
            sub.save(shown_pdf)
            _strip_images(sub)
            sub.save(bare_pdf)  # on the white of the paper
        with pikepdf.open(bare_pdf) as sub:
            _on_ground(sub, 0)
            sub.save(black_pdf)
        with pikepdf.open(shown_pdf) as sub:
            _strip_text(sub)
            sub.save(textless_pdf)
    except (pikepdf.PdfError, ValueError, KeyError, TypeError, IndexError):
        return {}
    out: dict[int, PageInks] = {}
    renders = {}
    # at once; grey PGM (no PNG compression: the renders are read once, and PNG would take most of the time)
    with ThreadPoolExecutor(4) as pool:
        jobs = {
            name: pool.submit(
                run,
                ["pdftoppm", "-hide-annotations", "-r", str(dpi), "-gray", str(f), str(workdir / name)],
                timeout=600,
            )
            for name, f in (("shown", shown_pdf), ("bare", bare_pdf), ("black", black_pdf), ("textless", textless_pdf))
        }
        for name, job in jobs.items():
            try:
                job.result()
            except Exception:  # noqa: BLE001  (a page poppler can't draw: no evidence, nothing is excused)
                return {}
            renders[name] = sorted(workdir.glob(f"{name}-*.pgm"), key=lambda q: int(q.stem.rsplit("-", 1)[1]))
    if any(len(r) != len(pages) for r in renders.values()):
        return {}
    for n, *files in zip(pages, *(renders[k] for k in ("shown", "bare", "black", "textless")), strict=True):
        try:
            grey = []
            for f in files:
                with Image.open(f) as im:
                    grey.append(np.asarray(im.convert("L")))
            out[n] = PageInks(*grey)
        except ValueError:
            continue
    return out


def _inherited(obj, key: str):
    """A page attribute inherited from the page tree (/Rotate, /MediaBox, /CropBox, /Resources)."""
    node = obj.get("/Parent")
    for _ in range(64):
        if node is None:
            return None
        if key in node:
            return node[key]
        node = node.get("/Parent")
    return None


def _touch(a: Box, b: Box) -> bool:
    """Two image boxes are parts of one picture: they overlap, or share an edge (within TOUCH_TOLERANCE) along
    which their spans overlap by TOUCH_SPAN_MIN of the shorter one or more."""
    ix, iy = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if ix > TOUCH_TOLERANCE and iy > TOUCH_TOLERANCE:
        return True
    if abs(ix) <= TOUCH_TOLERANCE:  # side by side
        return iy >= TOUCH_SPAN_MIN * min(a[3] - a[1], b[3] - b[1])
    if abs(iy) <= TOUCH_TOLERANCE:  # one above the other
        return ix >= TOUCH_SPAN_MIN * min(a[2] - a[0], b[2] - b[0])
    return False


def picture_regions(boxes: list[Box]) -> list[Box]:
    """The page's pictures: its image boxes, those that touch or overlap (`_touch`, through each other: a scan
    cut into strips or tiles, a figure in pieces) merged into one, their joint box; those covering
    FIGURE_MIN_SHARE of the page or more."""
    parent = list(range(len(boxes)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(boxes)):
        for j in range(i):
            if _touch(boxes[i], boxes[j]):
                parent[root(i)] = root(j)
    groups: dict[int, list[Box]] = {}
    for i, b in enumerate(boxes):
        groups.setdefault(root(i), []).append(b)
    merged = [
        (min(b[0] for b in g), min(b[1] for b in g), max(b[2] for b in g), max(b[3] for b in g))
        for g in groups.values()
    ]
    return [b for b in merged if (b[2] - b[0]) * (b[3] - b[1]) >= FIGURE_MIN_SHARE]


def figure_regions(boxes: list[Box], layer: dict, turn: int = 0, inks: PageInks | None = None) -> list[Box]:
    """The page's figures: pictures (`picture_regions`: images, those that touch merged) whose words (labels in a
    chart or map, a facsimile, a screenshot, code shown as a picture) can't be in a text layer. A picture is one
    when no more than two of the layer's words lie on it unseen (`PageInks.seen`): a scan with its OCR layer,
    whose layer reads the picture, is no figure, and is compared with every word, and so is every strip or tile
    of a scan cut in pieces, the layer on some of them or not. A page whose pictures cover SCAN_COVER_MIN of it,
    one of them read by the layer, is a scan, and has no figures. Vector lettering seen over a picture (a map's
    title, a caption on a plate, a page's text over a background texture) doesn't make it a page. Without the
    renders (`inks` None) every layer word on an image counts as unseen."""
    pictures = picture_regions(boxes)
    if not pictures:
        return []
    words = _layer_boxes(layer, turn)
    out, read = [], False
    for b in pictures:
        on = [w for w in words if pdfverify.inside(_centre(w), b)]
        unseen = sum(1 for w in on if inks is None or not inks.seen(w))
        if unseen <= FIGURE_LAYER_WORDS_MAX:
            out.append(b)
        else:
            read = True
    if read and sum((b[2] - b[0]) * (b[3] - b[1]) for b in pictures) >= SCAN_COVER_MIN:
        return []
    return out


def figure_test(regions: list[Box], inks: PageInks | None):
    """The test `pdfverify.layer_check` leaves OCR's words out by: a word is pixels of a picture when its centre
    is on a figure (`figure_regions`) and what its box shows is not drawn (it leaves the render without
    images, or what is drawn there is not what the page shows). Words drawn as text or shapes over or under a
    picture (on a tint, a texture, a faint image) still count. None when nothing can be left out."""
    if not regions or inks is None:
        return None
    return lambda box: any(pdfverify.inside(_centre(box), r) for r in regions) and not inks.drawn(box)


def check_text_layer(
    pdf: Path, layer_pages: list[dict], ocr_results: dict[int, dict], workdir: Path
) -> dict[int, dict]:
    """`text_layer_checks` of the OCR'd pages, with their figures: the pages with a picture of 1% of the page or
    more (`picture_regions`; and enough OCR to compare) are rendered with and without their images (`page_inks`)
    to tell which of OCR's words are pixels of a picture."""
    readable = [
        p
        for p, o in ocr_results.items()
        if len(letters("\n".join(ln.get("text", "") for ln in o.get("lines", [])))) >= pdfverify.COMPARE_MIN_LETTERS
    ]
    images = page_images(pdf, readable)
    pictured = [p for p in sorted(images) if picture_regions(images[p]["boxes"])]
    inks = page_inks(pdf, pictured, workdir)
    figures = {
        p: figure_regions(images[p]["boxes"], layer_pages[p - 1], images[p]["turn"], inks.get(p)) for p in pictured
    }
    turns = {p: images[p]["turn"] for p in pictured}
    return text_layer_checks(layer_pages, ocr_results, figures, inks, turns)


def backgrounds(regions: list[Box], boxes: list[Box]) -> list[Box]:
    """The figures that are the page's background, not pictures on it: those covering BACKGROUND_COVER of the
    page or more with more than half of the page's layer words (`boxes`) on them (a paper texture, a tint, a
    scan's own image under traced text, a full-bleed photograph a page is set on)."""
    return [
        r
        for r in regions
        if (r[2] - r[0]) * (r[3] - r[1]) >= BACKGROUND_COVER
        and sum(pdfverify.inside(_centre(b), r) for b in boxes) > len(boxes) / 2
    ]


def lettering_on_figures(layer: dict, regions: list[Box], inks: PageInks | None, turn: int = 0) -> set[int]:
    """The indices (as `pdfverify.layer_check` counts them) of the layer's words that are lettering the page
    shows over one of its figures: the centre on a figure and the word seen (`PageInks.seen`: taking the text
    away changes the page there). Such lettering is the page's own; an invisible layer (OCR's over a scan) is
    never seen, so its words are never among them. A figure the page is set on (`backgrounds`) has none: words
    over it are the page's text, compared like any other."""
    boxes = _layer_boxes(layer, turn)
    regions = [r for r in regions if r not in backgrounds(regions, boxes)]
    if not regions or inks is None:
        return set()
    return {
        i for i, box in enumerate(boxes) if any(pdfverify.inside(_centre(box), r) for r in regions) and inks.seen(box)
    }


def text_layer_checks(
    layer_pages: list[dict],
    ocr_results: dict[int, dict],
    figures: dict[int, list[Box]] | None = None,
    inks: dict[int, PageInks] | None = None,
    turns: dict[int, int] | None = None,
) -> dict[int, dict]:
    """`pdfverify.layer_check` of each OCR'd page against its text layer (pages OCR read too little of are
    left out); OCR's words that are pixels of a page's `figures` (`figure_test`) don't count against the layer.
    A page whose layer lacks words but has only printed ones also says what share of the missing words are
    drawn as shapes (`drawn`; 1 on a page without images, whose every mark is drawn). The layer's words seen on
    the page over a figure (`lettering_on_figures`) that OCR read nowhere or misread are left out as
    `pdfverify.layer_check` allows (`unread_words`, or `lettering_held` past its share). A layer storing
    letter-spaced type one letter at a time is compared with those letters put back into words
    (`pdfverify.join_spaced_letters`; `spaced_letters` counts the pieces joined)."""
    out = {}
    for p, o in ocr_results.items():
        layer, spaced = pdfverify.join_spaced_letters(layer_pages[p - 1])
        ink = (inks or {}).get(p)
        regions = (figures or {}).get(p)
        excuse = figure_test(regions or [], ink)
        unread = lettering_on_figures(layer, regions or [], ink, (turns or {}).get(p, 0))
        c = pdfverify.layer_check(layer, o, excuse, unread)
        if c is None:
            continue
        if regions is not None and "figure_words" not in c:
            c["figure_words"] = 0
        if not c["agrees"] and c["precision"] >= pdfverify.LAYER_MATCH_MIN and c["recall"] < pdfverify.LAYER_MATCH_MIN:
            missing = pdfverify.missing_words(layer, o, excuse)
            if missing:
                if ink is None:
                    drawn = 1.0 if regions is None else 0.0
                else:
                    drawn = sum(ink.drawn(box) for box in missing) / len(missing)
                c["drawn"] = round(drawn, 4)
        if spaced:
            c["spaced_letters"] = spaced
        out[p] = c
    return out


def layer_verdict(checks: dict[int, dict], layer_texts: dict[int, str], languages: str) -> dict:
    """What the checks say about the text layer. `bad`: pages whose layer disagrees with confident OCR, or
    with OCR of a script Vision reads: one is enough to rebuild the book from OCR (a wrong page can't hide
    behind agreeing ones). `unchecked`: {page: script} where the layer is in a script Vision can't read and
    OCR is weak (it read the page as junk), so OCR is no evidence against the layer. When OCR reads such a page
    confidently in another script, the layer is wrong (a Greek- or Chinese-letter layer over an English page:
    a broken font encoding), and the page is bad. `review`: pages whose every layer word is printed (precision)
    and whose disagreement a figure or drawn lettering can explain: OCR's words on a figure were left out and the
    layer still reads in another order, or the words the layer lacks are mostly drawn as shapes (`drawn`, lettering
    turned into outlines), or the page disagrees in more lettering over a picture than may be left out while the
    layer's other words are printed (`lettering_held`: OCR misread or didn't find it). Those alone don't rebuild the book: a correct layer lacks such words too, and
    rebuilding would throw away every other page's correct layer. The book stops for review instead
    (`text_layer_figure_pages`). A page whose layer has words the page doesn't print is bad, figure or not."""
    bad, unchecked, review = [], {}, []
    for p, c in sorted(checks.items()):
        if c["agrees"]:
            continue
        script = ocr_mod.unreadable_script(layer_texts.get(p, ""), languages)
        if script and c["ocr_confidence"] < pdfverify.OCR_CONFIDENT:
            unchecked[p] = script
        elif _for_review(c):
            review.append(p)
        else:
            bad.append(p)
    return {"bad": bad, "unchecked": unchecked, "review": review}


def _for_review(c: dict) -> bool:
    """A failing page's check that a figure or drawn lettering can explain (`layer_verdict`'s `review`)."""
    if c.get("lettering_held"):
        return True
    if c["precision"] < pdfverify.LAYER_MATCH_MIN:
        return False
    if c["recall"] < pdfverify.LAYER_MATCH_MIN:
        return c.get("drawn", 0) >= DRAWN_SHARE
    return c.get("figure_words", 0) > 0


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
