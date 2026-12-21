"""Regression set: rebuild a fixed set of books from their saved screens with the current code and
compare each with the book as it stands in the workspace (the reviewed PDF, the one on Drive).

The set lives in the workspace (book text never goes into Git):

    <workspace>/regression/books.json         {"books": ["some-book-1a2b3c4d", ...]}
    <workspace>/regression/expected/<id>.json  the answer key: the workspace book's snapshot

`bookcap regress` copies each listed book to a temporary folder, rebuilds its pages, OCR, PDF and
validation from the saved screens (no reader app), and compares with the key: every link, the page count
and labels, notes, the validation decision, the link audit, the source text rebuilt from the PDF alone, and
every page's text. A page whose text changed is judged against Apple Books' own text of the page: no worse
(an improvement, or the same words) is reported as a change; worse (words lost, letters off) is a
difference. On a book without the reader's text every changed page is a difference to look at. Run it
before merging any change that can alter a book's PDF or text; merge only with no differences.

`--update` saves the workspace books' current state as the key (after a change has been rolled out to the
library). Nothing in the workspace changes; the temporary copies are deleted.
"""

from __future__ import annotations

import glob
import json
import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from . import library
from .config import load_config
from .manifest import SLIM_MARKER
from .util import BookcapError, atomic_write_json, normalize_text

logger = logging.getLogger(__name__)


def _page_texts(pdf: Path) -> list[str]:
    from . import scorecard

    return scorecard.pdf_pages(pdf)


def _snapshot(b) -> dict:
    import hashlib

    import pikepdf

    m = b.m
    lk = (m["stages"].get("pdf") or {}).get("links") or {}
    pdf = Path(m["pdf"]["path"])
    with pikepdf.open(pdf) as p:
        labels = [str(pikepdf.Page(pg).label) for pg in p.pages]
    v = json.loads((b.output_dir / "validation.json").read_text())
    la = ((v.get("pdf") or {}).get("checks") or {}).get("links") or {}
    return {
        "pages": len(labels),
        "labels": labels,
        "links": sorted([e["page"], e["text"], str(e["target"])] for e in lk.get("placed", [])),
        "unresolved": sorted(lk.get("unresolved", [])),
        "notes": lk.get("notes"),
        "index": lk.get("index"),
        "decision": v.get("decision"),
        "audit_problems": la.get("problems", []),
        "page_text": [hashlib.sha1(t.encode()).hexdigest()[:16] for t in _page_texts(pdf)],
        "reader": _reader_pages(b, pdf),
    }


def _reader_pages(b, pdf: Path) -> dict | None:
    from . import readercheck

    try:
        pages = json.loads((b.root / "pages.json").read_text())["pages"]
        rc = readercheck.check(b.root, pages, pdf)
    except Exception:
        logger.debug("reader-text check failed", exc_info=True)
        return None
    if not rc.get("available"):
        return None
    return {"rates": rc["rates"], "pages": {str(k): [len(v["lost"]), v["letters"]] for k, v in rc["pages"].items()}}


def _words(path: Path) -> list[str]:
    t = path.read_text(errors="ignore").split("## Transcription notes")[0]
    t = re.sub(r"⟦[^⟧]*⟧|\{[^}]*\}|^---.*?---", " ", t, flags=re.S)
    return re.findall(r"[^\W\d_]+", normalize_text(t).lower())  # letters of any script


def _key_state(state: str) -> str:
    """A state as the answer key names it. A converted book is SUMMARY_PENDING there, as it was before the summary
    hand-off became optional; without the hand-off a rebuild ends at PDF_READY, which is the same result."""
    return "SUMMARY_PENDING" if state == "PDF_READY" else state


def _draft(b) -> list[str]:
    """The book's Markdown, as its record names it (it may have an "(rN)" name beside a file the owner changed);
    a book recorded without one: the files of that name in output/."""
    p = ((b.m.get("artifacts") or {}).get("full_text_draft") or {}).get("path")
    if p and Path(p).is_file():
        return [p]
    return sorted(glob.glob(str(b.output_dir / "Full Text draft*")))


def _source_from_pdf(tcfg, b) -> dict:
    """Register the finished PDF as a PDF source and build its source text, as a later re-summary from
    Drive would. Compares its words with the capture's own source text."""
    from .fwtools import check_fulltext
    from .pipeline import Pipeline

    pdf = Path(b.m["pdf"]["path"])
    src = {
        "type": "pdf",
        "path": str(pdf),
        "title": b.m["source"].get("title", "") + " (from PDF)",
        "author": b.m["source"].get("author", ""),
    }
    b2, _ = library.register(tcfg, src, {}, None)
    state = _key_state(Pipeline(tcfg, b2, log=lambda s: None).run(until="SUMMARY_PENDING"))
    out: dict[str, Any] = {"state": state}
    ft, orig = _draft(b2), _draft(b)
    if ft:
        j = Path(tcfg.home) / "ft.json"
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            check_fulltext.main(["check_fulltext", ft[0], "--json", str(j)])
        out["fulltext_fails"] = len(json.loads(j.read_text())["fails"])
        if orig:
            a, c = _words(Path(orig[0])), _words(Path(ft[0]))
            common = sum(min(a.count(w), c.count(w)) for w in set(a)) if a else 0
            out["word_overlap"] = round(common / max(1, len(a)), 3)
    return out


def rebuild_copy(cfg, book_id: str, log=print) -> dict:
    from .pipeline import Pipeline

    with tempfile.TemporaryDirectory(prefix="bookcap-regress-") as td:
        home = Path(td)
        if (cfg.home / "config.toml").exists():  # (the file is optional)
            shutil.copy(cfg.home / "config.toml", home / "config.toml")
        (home / "books").mkdir()
        shutil.copytree(
            cfg.books_dir / book_id, home / "books" / book_id, ignore=shutil.ignore_patterns("lock", "*.lock")
        )
        tcfg = load_config(home)
        b = library.resolve(tcfg, book_id)
        # paths inside the copied manifest still point at the workspace: re-root them
        for k in ("pdf",):
            if b.m.get(k, {}).get("path"):
                b.m[k]["path"] = str(Path(str(b.m[k]["path"]).replace(str(cfg.books_dir), str(tcfg.books_dir))))
        pl = Pipeline(tcfg, b, log=lambda s: None)
        if b.captures_journal.exists():  # a captured book: pages again from its saved screens
            pl.build_capture_pages(b.stage("acquire"), force=True)
            b.save()  # (a scanned or file source keeps the pages it has)
        b.reset_stage("ocr")
        b.transition("OCR", "regression rebuild", force=True)
        state = _key_state(pl.run(until="SUMMARY_PENDING"))
        snap = _snapshot(b)
        snap["state"] = state
        snap["source_from_pdf"] = _source_from_pdf(tcfg, b)
        return snap


def workspace_snapshot(cfg, book_id: str) -> dict:
    """The answer key for a book: its snapshot as it stands in the workspace (read only)."""
    b = library.resolve(cfg, book_id)
    snap = _snapshot(b)
    # a book past validation (passed, or accepted by the operator) counts as passing whatever stage it is at now
    passed = b.state not in ("NEEDS_REVIEW", "FAILED", "PAUSED") or any(
        "operator accepted" in str(h.get("reason", "")) for h in (b.m.get("state_history") or [])[-3:]
    )
    snap["state"] = "SUMMARY_PENDING" if passed else b.state
    if passed:
        snap["decision"] = "PDF_READY"
    with tempfile.TemporaryDirectory(prefix="bookcap-regress-") as td:
        home = Path(td)
        if (cfg.home / "config.toml").exists():  # (the file is optional)
            shutil.copy(cfg.home / "config.toml", home / "config.toml")
        (home / "books").mkdir()
        snap["source_from_pdf"] = _source_from_pdf(load_config(home), b)
    return snap


def _pages_diff(exp: dict, got: dict) -> tuple[list[str], list[str]]:
    """(differences, changes): pages whose text changed, judged against the reader's text where there is one."""
    e, g = exp.get("page_text"), got.get("page_text")
    if not e or not g:
        return [], []
    if len(e) != len(g):
        return [f"page count of the text layer: was {len(e)}, now {len(g)}"], []
    changed = [i + 1 for i, (a, c) in enumerate(zip(e, g, strict=False)) if a != c]
    if not changed:
        return [], []
    re_, rg = (exp.get("reader") or {}).get("pages"), (got.get("reader") or {}).get("pages")
    if not re_ or not rg:
        return [f"page text changed on {len(changed)} page(s) (no reader text to judge by): {changed[:15]}"], []
    worse, better, same = [], [], []
    for p in changed:
        a, c = re_.get(str(p)), rg.get(str(p))
        if not a or not c:
            same.append(p)
        elif c[0] > a[0] or c[1] < a[1] - 0.005:
            worse.append(p)
        elif c[0] < a[0] or c[1] > a[1] + 0.005:
            better.append(p)
        else:
            same.append(p)
    diffs = [f"pages worse against Apple Books' text: {worse[:15]}"] if worse else []
    changes = ([f"pages better against Apple Books' text: {better[:15]}"] if better else []) + (
        [f"pages changed, no worse against Apple Books' text: {len(same)}"] if same else []
    )
    return diffs, changes


def _diff(exp: dict, got: dict) -> list[str]:
    out = []
    for k in ("pages", "decision", "notes", "index", "state"):
        if exp.get(k) != got.get(k):
            out.append(f"{k}: was {exp.get(k)}, now {got.get(k)}")
    if exp.get("labels") != got.get("labels"):
        ch = [
            i + 1 for i, (a, b) in enumerate(zip(exp.get("labels", []), got.get("labels", []), strict=False)) if a != b
        ]
        out.append(f"page labels changed on pages {ch[:10]}")
    e, g = {tuple(x) for x in exp.get("links", [])}, {tuple(x) for x in got.get("links", [])}
    for x in sorted(e - g):
        twin = next((y for y in g - e if y[0] == x[0] and y[1] == x[1]), None)
        out.append(f"link p. {x[0]} '{x[1]}': was {x[2]}, now {twin[2] if twin else 'gone'}")
    for y in sorted(g - e):
        if not any(x[0] == y[0] and x[1] == y[1] for x in e - g):
            out.append(f"new link p. {y[0]} '{y[1]}' -> {y[2]}")
    if got.get("audit_problems") and got["audit_problems"] != exp.get("audit_problems"):
        out.append(f"link audit: {got['audit_problems'][:3]}")
    s_exp, s_got = exp.get("source_from_pdf") or {}, got.get("source_from_pdf") or {}
    if s_got.get("state") != s_exp.get("state"):
        out.append(f"source from PDF: state was {s_exp.get('state')}, now {s_got.get('state')}")
    has_overlap = s_got.get("word_overlap") is not None or s_exp.get("word_overlap") is not None
    if has_overlap and (s_got.get("word_overlap") or 0) < min(0.98, (s_exp.get("word_overlap") or 0.98) - 0.005):
        out.append(f"source from PDF: word overlap {s_got.get('word_overlap')} (was {s_exp.get('word_overlap')})")
    if (s_got.get("fulltext_fails") or 0) > (s_exp.get("fulltext_fails") or 0):
        out.append(
            f"source from PDF: full-text check fails {s_got['fulltext_fails']} times (was {s_exp.get('fulltext_fails') or 0})"
        )
    return out


def _rebuild(args):
    home, bid = args
    try:
        return bid, rebuild_copy(load_config(Path(home)), bid, log=lambda s: None), None
    except Exception as e:  # a crash is a difference, never a pass
        return bid, None, f"{type(e).__name__}: {e}"


def refuse_slimmed(cfg, books: list[str]) -> None:
    """A regression book is rebuilt from its saved screens and compared with its PDF: a book slimmed by
    contrib/library/slim.py has both in the Mac Trash, so it can't be in the set."""
    gone = [b for b in books if (cfg.books_dir / b / SLIM_MARKER).exists()]
    if gone:
        raise BookcapError(
            f"{', '.join(gone)} {'was' if len(gone) == 1 else 'were'} slimmed: the saved screens and PDF a "
            "regression run needs are in the Mac Trash. Choose other books with `bookcap regress --set <id> …`, "
            f"or put the files back from the Trash (Finder: Put Back) and delete the book's {SLIM_MARKER}."
        )


def run(cfg, update: bool = False, log=print, workers: int = 3) -> dict:
    from concurrent.futures import ProcessPoolExecutor

    reg = cfg.home / "regression"
    try:
        books = json.loads((reg / "books.json").read_text())["books"]
    except FileNotFoundError:
        raise BookcapError(
            "no regression set yet: choose its books with `bookcap regress --set <id> …`, then "
            "save their answer key with `bookcap regress --update` (see docs/OPERATOR_GUIDE.md)"
        ) from None
    if not books:
        raise BookcapError(
            "the regression set is empty, so nothing would be verified: choose books with "
            "`bookcap regress --set <id> …`"
        )
    refuse_slimmed(cfg, books)
    (reg / "expected").mkdir(parents=True, exist_ok=True)
    report = {}
    if update:
        for bid in books:
            snap = workspace_snapshot(cfg, bid)
            atomic_write_json(reg / "expected" / f"{bid}.json", snap)
            report[bid] = {"saved": True, "pages": snap["pages"], "decision": snap["decision"]}
            log(f"{bid}: answer key saved from the workspace ({snap['pages']} pages, {snap['decision']})")
        return report
    for bid in books:
        if not (reg / "expected" / f"{bid}.json").exists():
            raise BookcapError(f"no answer key for {bid}: run `bookcap regress --update` first")
    log(f"rebuilding {len(books)} books from their saved screens ({workers} at a time)…")
    with ProcessPoolExecutor(workers) as pool:
        for bid, got, err in pool.map(_rebuild, [(str(cfg.home), b) for b in books]):
            if err:
                report[bid] = {"differences": [f"rebuild failed: {err}"], "changes": []}
                log(f"{bid}: REBUILD FAILED: {err}")
                continue
            exp = json.loads((reg / "expected" / f"{bid}.json").read_text())
            diffs = _diff(exp, got)
            # a book that now passes where it stopped before is a change, not a regression
            better = [
                d for d in diffs if re.match(r"(decision|state): was NEEDS_REVIEW, now (PDF_READY|SUMMARY_PENDING)", d)
            ]
            diffs = [d for d in diffs if d not in better]
            pdiffs, changes = _pages_diff(exp, got)
            changes = better + changes
            report[bid] = {"differences": diffs + pdiffs, "changes": changes}
            log(
                f"{bid}: "
                + (
                    "no differences"
                    if not diffs + pdiffs
                    else "DIFFERENCES:\n    " + "\n    ".join((diffs + pdiffs)[:30])
                )
                + ("".join("\n    (" + c + ")" for c in changes))
            )
    return report
