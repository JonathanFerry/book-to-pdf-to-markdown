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

from .. import imaging, ocr as ocr_mod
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
    in-order similarity; `pdfverify.layout_agreement` compares in any order (two columns, other line order)."""
    agree = {}
    for p, o in ocr_results.items():
        lt = "\n".join(ln["text"] for ln in layer_pages[p - 1]["lines"])
        ot = "\n".join(ln["text"] for ln in o.get("lines", []))
        if len(letters(ot)) >= 40:
            agree[p] = round(measure(lt, ot), 4)
    return agree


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
