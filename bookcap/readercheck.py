"""The finished PDF's text against the reader's own text of each page (Apple Books captures).

This is the direct test of a book's text layer: every page's extractable text (what a copy in Preview
gives) is aligned with the text Apple Books itself reports for the screen. A page fails when a run of
the reader's words (`LOST_RUN` or more) is missing from the PDF text of that page and of the pages
around it, and is not a picture's words (kept out of the text layer by design), or when its letters are
badly off. The book fails when its overall coverage or letters fall under the bar. Books without the
reader's text (scans, photos, EPUBs) are not checked here (`available` is False).

The same per-page results let validation tell a rough signal from a real problem: a page OCR was unsure of
whose text matches the reader's, a page with ink but no words in the reader's text either (a picture), a
page the reader shows twice. See `clears`.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Any

from . import scorecard as sc
from .util import join_line_hyphens

logger = logging.getLogger(__name__)

LOST_RUN = 5  # reader words in a row missing from the PDF (about half a printed line)
NEAR = 2  # pages either side where a run may have gone (a screen running past its print page)
PAGE_LETTERS_MIN = 0.90
BOOK_MIN = {"coverage": 0.99, "letters": 0.99}
ALPHABET = "abcdefghijklmnopqrstuvwxyz"


def clean_keys(words: list[str]) -> list[str]:
    """Word keys with an index's A-Z bar left out (the reader gives 'A | B | C …', the PDF 'ABC…Z')."""
    # words joined by hyphens or dashes count one by one ("quick-careful-curious" in a list)
    ks = [k for w in words for k in (sc.key(x) for x in re.split(r"[-\u2010-\u2015]+", w)) if k]
    out, i = [], 0
    while i < len(ks):
        j = i
        while j < len(ks) and len(ks[j]) == 1 and ks[j].isalpha():
            j += 1
        if j - i >= 5:
            i = j
            continue
        if not (len(ks[i]) >= 10 and ks[i] in ALPHABET):
            out.append(ks[i])
        i += 1
    return out


def lost_runs(
    reader_text: str,
    pdf_pages: list[str],
    i: int,
    skip: AbstractSet[str] = frozenset(),
    alt_pages: list[str] | None = None,
) -> tuple[int, list[str]]:
    """(reader words, runs of `LOST_RUN`+ reader words found in neither this PDF page nor the `NEAR` pages
    around it). Words in `skip` (a picture's words) never count towards a run."""
    R = clean_keys(sc.words(reader_text))
    P = clean_keys(sc.words(pdf_pages[i]))
    near = (
        " "
        + " ".join(
            k
            for q in range(max(0, i - NEAR), min(len(pdf_pages), i + NEAR + 1))
            for k in clean_keys(sc.words(pdf_pages[q]))
        )
        + " "
    )
    if alt_pages:  # a second extractor's reading (PDFKit can splice a two-column table mid-word)
        near += (
            " ".join(
                k
                for q in range(max(0, i - NEAR), min(len(alt_pages), i + NEAR + 1))
                for k in clean_keys(sc.words(alt_pages[q]))
            )
            + " "
        )
    sm = difflib.SequenceMatcher(None, R, P, autojunk=False)
    miss: list[int] = []
    for op, a0, a1, _, _ in sm.get_opcodes():
        if op in ("replace", "delete"):
            miss += range(a0, a1)
    runs: list[str] = []
    run: list[int] = []
    for k in miss + [None]:
        if k is not None and (not run or k == run[-1] + 1):
            run.append(k)
            continue
        if len(run) >= LOST_RUN:
            # a word is lost when no window of 4 reader words through it is found nearby
            bad = [
                j
                for j in run
                if R[j] not in skip
                and not any(
                    (" " + " ".join(R[s : s + 4]) + " ") in near for s in range(max(0, j - 3), j + 1) if s + 4 <= len(R)
                )
            ]
            # a table's numbers (a scale's 1 2 3 4 5, a column of figures) are read from the page image
            if len(bad) >= LOST_RUN and sum(1 for j in bad if sum(ch.isalpha() for ch in R[j]) >= 2) >= LOST_RUN:
                runs.append(" ".join(R[j] for j in bad)[:160])
        run = [k] if k is not None else []
    return len(R), runs


def _skip_words(book_dir: Path, page: int) -> set:
    f = book_dir / "ocr" / f"page_{page:04d}.json"
    if not f.exists():
        return set()
    o = json.loads(f.read_text())
    txt = [ln.get("text", "") for ln in o.get("figure_lines", [])]
    txt += [ln.get("text", "") for ln in o.get("lines", []) if ln.get("exclude_from_text_layer")]
    return {sc.key(w) for t in txt for w in sc.words(t) if sc.key(w)}


def reader_text_of(entry: dict) -> str | None:
    rt = entry.get("page_text")
    if not rt:
        return None
    return "\n".join(rt) if isinstance(rt, list) else str(rt)


def figure_pages(book_dir: Path) -> set:
    """Pages analysis found a figure or a table on: their pictures' words are read from the page image
    (the review queue, the summary's figure write-ups), so words lost there are noted, not a stop."""
    try:
        ana = json.loads((Path(book_dir) / "output" / "analysis.json").read_text())
    except (OSError, ValueError):
        logger.debug("no analysis.json", exc_info=True)
        return set()
    out = set()
    for p in ana.get("pages", []):
        if any(f.get("kind") == "table_suspect" for f in p.get("flags", [])):
            out.add(p["page"])
            continue
        # a real picture or table, not a drop-cap paragraph taken for one: at least a tenth of the page high
        try:
            H = json.loads((Path(book_dir) / "ocr" / f"page_{p['page']:04d}.json").read_text()).get("height") or 1918
        except (OSError, ValueError, AttributeError):
            logger.debug("page height unknown; assuming 1918", exc_info=True)
            H = 1918
        if any((f.get("bbox") or [0, 0, 0, 0])[3] >= 0.1 * H for f in p.get("figures", [])):
            out.add(p["page"])
    return out


def _ocr_text(book_dir: Path, page: int) -> str:
    try:
        o = json.loads((Path(book_dir) / "ocr" / f"page_{page:04d}.json").read_text())
    except (OSError, ValueError):
        logger.debug("no OCR for page %s", page, exc_info=True)
        return ""
    t = "\n".join(
        ln.get("text", "") for ln in o.get("lines", []) if ln.get("text") and not ln.get("exclude_from_text_layer")
    )
    return join_line_hyphens(t)


_AZ_BAR = re.compile(r"\b(?:[A-Z] ?){20,26}\b")


def _no_az_bar(t: str) -> str:
    """An index's A-Z jump bar, read as 26 one-letter words by the reader and as one word in the PDF."""
    return _AZ_BAR.sub(" ", t)


def check(book_dir: Path, pages: list[dict], pdf_path: Path, figs: set | None = None) -> dict:
    """Per-page and whole-book results for a capture with the reader's text; `available` False otherwise."""
    figs = figure_pages(book_dir) if figs is None else figs
    if not pages or sum(1 for e in pages if e.get("page_text")) < 0.8 * len(pages):
        return {"available": False}
    pp = sc.pdf_pages(pdf_path)
    try:
        from . import pdfverify

        alt = [join_line_hyphens(t) for t in pdfverify.pdftotext_pages(Path(pdf_path))]
    except Exception:
        logger.debug("pdftotext reading unavailable", exc_info=True)
        alt = None
    # a third reading: the text layer's own lines, one by one (a boxed sidebar beside a column, which
    # both extractors read interleaved with the column's lines)
    if alt is not None:
        alt = [t + "\n" + _ocr_text(book_dir, q + 1) for q, t in enumerate(alt)]
    import collections

    tot: collections.Counter = collections.Counter()
    per: dict[int, dict[str, Any]] = {}
    failed, noted = [], []
    for i, e in enumerate(pages):
        rt = reader_text_of(e)
        if rt is None or i >= len(pp):
            continue
        skip = _skip_words(book_dir, i + 1)
        near = (
            " "
            + " ".join(sc.key(w) for q in (i - 1, i + 1) if 0 <= q < len(pp) for w in sc.words(pp[q]) if sc.key(w))
            + " "
        )
        c, _ = sc.score_page(_no_az_bar(rt), _no_az_bar(pp[i]), skip, near)
        tot.update(c)
        n, runs = lost_runs(rt, pp, i, skip, alt)
        nw = c.get("words", 0)
        letters = 1 - (c.get("letters", 0) + c.get("spacing", 0)) / nw if nw else 1.0
        per[i + 1] = {"words": n, "letters": round(letters, 4), "lost": runs[:3]}
        if (runs and i + 1 not in figs) or (nw >= 20 and letters < PAGE_LETTERS_MIN):
            failed.append(i + 1)
        elif runs:
            noted.append(i + 1)
    rates = sc.rates(tot)
    problems = [
        f"p. {p}: reader words missing from the PDF: '{per[p]['lost'][0][:80]}'"
        if per[p]["lost"]
        else f"p. {p}: letters {per[p]['letters']:.0%} of the reader's"
        for p in failed
    ]
    for k, v in BOOK_MIN.items():
        if rates[k] < v:
            problems.insert(0, f"book {k} {rates[k]:.2%} against the reader's text (bar {v:.0%})")
    return {
        "available": True,
        "pages": per,
        "failed_pages": failed,
        "figure_pages_with_lost_words": noted,
        "rates": {k: rates[k] for k in ("coverage", "order", "letters")},
        "ok": not problems,
        "problems": problems,
    }


def _same_text(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    ka, kb = clean_keys(sc.words(a)), clean_keys(sc.words(b))
    if not ka and not kb:
        return True
    return difflib.SequenceMatcher(None, ka, kb, autojunk=False).ratio() >= 0.9


def clears(flag: dict, rc: dict, pages: list[dict]) -> str | None:
    """Why a page flag is not a problem, judged by the reader's own text; None when it still is.

    - low OCR confidence on a page whose PDF text matches the reader's (no lost run, letters right);
    - ink with few or no words recognised, on a page where the reader shows no words either (a picture,
      an ornament) or where the PDF text matches the reader's;
    - a duplicate page the reader shows twice as well (the book prints it twice)."""
    if not rc.get("available"):
        return None
    p: Any = flag.get("page")
    info = rc["pages"].get(p) if p else None
    if info is None:
        return None
    ok = p not in rc["failed_pages"] and info["letters"] >= 0.98
    kind = flag.get("kind")
    if kind == "low_confidence_page" and ok and info["words"] >= 5:
        return "text matches Apple Books' own text of the page"
    if kind in ("near_empty_ocr", "ink_without_text"):
        if info["words"] < 10:
            return "Apple Books shows no text on this page either (a picture)"
        if ok:
            return "text matches Apple Books' own text of the page"
    if kind in ("duplicate_page", "near_duplicate_neighbours"):
        m = re.search(r"page (\d+)", flag.get("detail", ""))
        q = int(m.group(1)) if m else (p - 1 if kind == "near_duplicate_neighbours" else None)
        if q and 1 <= q <= len(pages) and _same_text(reader_text_of(pages[p - 1]), reader_text_of(pages[q - 1])):
            return f"Apple Books shows the same text on page {q} as well (the book prints it twice)"
    return None
