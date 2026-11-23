"""OCR (Apple Vision) with caching and bounded concurrency, plus conversion of
an existing PDF text layer into the same page-JSON shape.

OCR results are cached by the image's sha256, so re-running a stage, a
resumed job or a rebuilt PDF never pays for OCR twice, and a single page can
be re-OCR'd by deleting its cache entry (`bookcap redo-page`).
"""

from __future__ import annotations

import contextlib
import html
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import native
from .util import BookcapError, TransientError, atomic_write_json, read_json, run, sha256_file


GLOBAL_OCR_SLOTS: "threading.BoundedSemaphore | None" = None   # set by the batch runner


def cached_ocr_path(cache_dir: Path, image_sha: str) -> Path:
    return cache_dir / f"{image_sha}.json"


def ocr_images(images: list[Path], cache_dir: Path, languages: str, workers: int = 3,
               timeout_per_page: float = 120, progress=None) -> dict[Path, dict]:
    """OCR every image (cached). Returns {image_path: ocr_json}."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    shas = {p: sha256_file(p) for p in images}
    todo = [p for p in images if not cached_ocr_path(cache_dir, shas[p]).exists()]
    if todo:
        chunks = [todo[i::max(1, workers)] for i in range(max(1, workers))]
        chunks = [c for c in chunks if c]

        def work(chunk: list[Path]) -> list[dict]:
            jobs = [(p, cached_ocr_path(cache_dir, shas[p])) for p in chunk]
            slot = GLOBAL_OCR_SLOTS or contextlib.nullcontext()
            with slot:
                return native.ocr_batch(jobs, languages, timeout=timeout_per_page * len(chunk) + 60)

        with ThreadPoolExecutor(max_workers=len(chunks)) as ex:
            results = [r for rs in ex.map(work, chunks) for r in rs]
        failed = [r for r in results if not r.get("ok")]
        if failed:
            raise TransientError(f"OCR failed on {len(failed)} image(s): {failed[0].get('error')}")
    out = {}
    for p in images:
        d = read_json(cached_ocr_path(cache_dir, shas[p]))
        if d is None:
            raise BookcapError(f"OCR result missing for {p.name}")
        out[p] = d
    if progress:
        progress(len(images))
    return out


_WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>')
_LINE = re.compile(r'<line xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</line>', re.S)
_PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)


def text_layer_pages(pdf: Path, timeout: float = 900) -> list[dict]:
    """Every page's existing text layer as OCR-shaped JSON (points, top-left origin)."""
    out = run(["pdftotext", "-bbox-layout", "-enc", "UTF-8", str(pdf), "-"], timeout=timeout).stdout
    pages = []
    for pm in _PAGE.finditer(out):
        w, h, body = float(pm.group(1)), float(pm.group(2)), pm.group(3)
        lines = []
        for lm in _LINE.finditer(body):
            words = []
            for wm in _WORD.finditer(lm.group(5)):
                x0, y0, x1, y1 = (float(wm.group(i)) for i in range(1, 5))
                words.append({"text": html.unescape(wm.group(5)), "box": [x0, y0, x1 - x0, y1 - y0]})
            if not words:
                continue
            lx0, ly0, lx1, ly1 = (float(lm.group(i)) for i in range(1, 5))
            lines.append({"text": " ".join(w["text"] for w in words), "confidence": 1.0,
                          "box": [lx0, ly0, lx1 - lx0, ly1 - ly0], "words": words})
        pages.append({"engine": "pdf-text-layer", "width": w, "height": h, "lines": lines})
    return pages
