"""OCR (Apple Vision) with caching and bounded concurrency, plus conversion of
an existing PDF text layer into the same page-JSON shape.

OCR results are cached by the request: the image's sha256, the ordered
recognition languages, the recognition options and the cache format version.
Re-running a stage, a resumed job or a rebuilt PDF never pays for OCR twice
for the same request, a changed language is read again, and a single page can
be re-OCR'd by removing its cache entry (`bookcap redo-page`, via `cache_key`).
"""

from __future__ import annotations

import contextlib
import hashlib
import html
import json
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import native
from .util import BookcapError, TransientError, atomic_write_json, read_json, run, sha256_file

GLOBAL_OCR_SLOTS: threading.BoundedSemaphore | None = None  # set by the batch runner


# Bump when the cached result's meaning changes (new fields the pipeline relies on, a different helper
# request). Worker counts and timeouts are not part of a request: they do not change the result.
CACHE_SCHEMA = 2
# What `native.ocr_batch` asks Vision for besides the languages: the accurate level, language
# correction on, the OS's default recognizer revision.
RECOGNITION = {"level": "accurate", "correction": True, "revision": 0}


def language_list(languages: str | list[str]) -> list[str]:
    items = languages.split(",") if isinstance(languages, str) else list(languages)
    return [x.strip() for x in items if x.strip()]


# Vision languages written in Cyrillic script: with one of them configured, Cyrillic text is expected
CYRILLIC_LANGUAGES = {"ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "mn", "tg", "tt", "ba"}


def cyrillic_expected(languages: str | list[str]) -> bool:
    """The OCR languages include a Cyrillic-script language (ru-RU, uk-UA ...)."""
    return any(x.split("-")[0].lower() in CYRILLIC_LANGUAGES for x in language_list(languages))


# The script each OCR language is written in, for the languages whose script is not Latin. Apple Vision reads
# Latin and Cyrillic letters with every language it supports (tested: a Russian page is read the same with
# en-US as with ru-RU); it reads another script only with one of that script's languages, and only if this
# Mac's Vision supports that language (`native.vision_languages`). It reads no Greek or Hebrew at all.
LANGUAGE_SCRIPTS = {
    **{code: "Cyrillic" for code in CYRILLIC_LANGUAGES},
    "zh": "Han",
    "yue": "Han",
    "ja": "Han Kana",
    "ko": "Hangul Han",
    "th": "Thai",
    "ar": "Arabic",
    "ars": "Arabic",
    "fa": "Arabic",
    "ur": "Arabic",
    "he": "Hebrew",
    "el": "Greek",
    "hi": "Devanagari",
    "mr": "Devanagari",
}


def script_of(c: str) -> str:
    """The script of one letter, by its Unicode name: Latin, Cyrillic, Greek, Han, Kana, Hangul, Arabic ..."""
    first = unicodedata.name(c, "").split(" ", 1)[0]
    return {"CJK": "Han", "KANGXI": "Han", "HIRAGANA": "Kana", "KATAKANA": "Kana"}.get(first, first.title())


def main_script(text: str) -> tuple[str | None, float]:
    """The script most of `text`'s letters are in, and its share of the letters (None, 0.0: no letters)."""
    counts: dict[str, int] = {}
    for c in text:
        if c.isalpha():
            sc = script_of(c)
            counts[sc] = counts.get(sc, 0) + 1
    if not counts:
        return None, 0.0
    best = max(counts, key=lambda k: counts[k])
    return best, counts[best] / sum(counts.values())


def unsupported_languages(languages: str | list[str]) -> list[str]:
    """The OCR languages Apple Vision on this Mac does not read (it then reads the page as if they weren't
    named: Greek or Hebrew come out as Latin letters, or not at all). Empty when Vision can't be asked."""
    supported = native.vision_languages()
    if supported is None:
        return []
    known = {x.lower() for x in supported} | {x.split("-")[0].lower() for x in supported}
    return [x for x in language_list(languages) if x.lower() not in known]


def readable_scripts(languages: str | list[str]) -> set[str]:
    """The scripts Apple Vision reads with these OCR languages: Latin, Cyrillic, and each supported language's
    script."""
    missing = set(unsupported_languages(languages))
    out = {"Latin", "Cyrillic"}
    for x in language_list(languages):
        if x not in missing:
            out.update(LANGUAGE_SCRIPTS.get(x.split("-")[0].lower(), "Latin").split())
    return out


def unreadable_script(text: str, languages: str | list[str]) -> str | None:
    """The script `text` is mostly written in (half its letters or more), when Apple Vision can't read it with
    these OCR languages (Greek and Hebrew always; Chinese without a Chinese language); None when it can."""
    script, share = main_script(text)
    if script is None or share < 0.5 or script in readable_scripts(languages):
        return None
    return script


def cache_key(image_sha: str, languages: str | list[str]) -> str:
    """The cache name for one OCR request. Shared by the pipeline and `bookcap redo-page`."""
    req = json.dumps({"schema": CACHE_SCHEMA, "languages": language_list(languages), **RECOGNITION}, sort_keys=True)
    return f"{image_sha}-{hashlib.sha256(req.encode()).hexdigest()[:16]}"


def cached_ocr_path(cache_dir: Path, image_sha: str, languages: str | list[str]) -> Path:
    return cache_dir / f"{cache_key(image_sha, languages)}.json"


def _legacy_entry(cache_dir: Path, image_sha: str, languages: str | list[str]) -> dict | None:
    """A result cached before requests were part of the name (`<sha>.json`). Reused only when it records
    the same languages in the same order; otherwise left in place, unused, and the image is read again."""
    d = read_json(cache_dir / f"{image_sha}.json")
    if d is None or "languages" not in d:
        return None
    return d if language_list(d["languages"]) == language_list(languages) else None


def ocr_images(
    images: list[Path], cache_dir: Path, languages: str, workers: int = 3, timeout_per_page: float = 120, progress=None
) -> dict[Path, dict]:
    """OCR every image (cached per request). Returns {image_path: ocr_json}."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    shas = {p: sha256_file(p) for p in images}
    for p in images:  # adopt a matching result cached under the old name
        path = cached_ocr_path(cache_dir, shas[p], languages)
        if not path.exists():
            old = _legacy_entry(cache_dir, shas[p], languages)
            if old is not None:
                atomic_write_json(path, old)
    todo = [p for p in images if not cached_ocr_path(cache_dir, shas[p], languages).exists()]
    if todo:
        chunks = [todo[i :: max(1, workers)] for i in range(max(1, workers))]
        chunks = [c for c in chunks if c]

        def work(chunk: list[Path]) -> list[dict]:
            jobs = [(p, cached_ocr_path(cache_dir, shas[p], languages)) for p in chunk]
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
        d = read_json(cached_ocr_path(cache_dir, shas[p], languages))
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
            words: list[dict] = []
            for wm in _WORD.finditer(lm.group(5)):
                x0, y0, x1, y1 = (float(wm.group(i)) for i in range(1, 5))
                words.append({"text": html.unescape(wm.group(5)), "box": [x0, y0, x1 - x0, y1 - y0]})
            if not words:
                continue
            lx0, ly0, lx1, ly1 = (float(lm.group(i)) for i in range(1, 5))
            lines.append(
                {
                    "text": " ".join(w["text"] for w in words),
                    "confidence": 1.0,
                    "box": [lx0, ly0, lx1 - lx0, ly1 - ly0],
                    "words": words,
                }
            )
        pages.append({"engine": "pdf-text-layer", "width": w, "height": h, "lines": lines})
    return pages
