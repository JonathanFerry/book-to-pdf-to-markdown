"""Regression set: rebuild reviewed books from their saved screens and compare with an answer key.

The answer key lives in the workspace (it holds link text from the books, so never in Git):

    <workspace>/regression/books.json         {"books": ["einstein-s-dreams-...", ...]}
    <workspace>/regression/expected/<id>.json  the reviewed results for each book

`bookcap regress` copies each listed book to a temporary folder, rebuilds its pages, OCR, PDF and
validation from the saved screens (no reader app), and compares: every link (page, text, destination),
the page count and labels, notes, the validation decision and the link audit. It then rebuilds the
source text from the finished PDF alone (as if it came back from Drive) and checks it. Nothing in the
workspace changes; the temporary copies are deleted. `--update` saves the current results as the answer
key (after Jonathan has reviewed them).
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import library
from .config import load_config
from .util import atomic_write_json


def _snapshot(b) -> dict:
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
    }


def _words(path: Path) -> list[str]:
    t = path.read_text(errors="ignore").split("## Transcription notes")[0]
    t = re.sub(r"⟦[^⟧]*⟧|\{[^}]*\}|^---.*?---", " ", t, flags=re.S)
    return re.findall(r"[a-z]+", t.lower())


def _source_from_pdf(tcfg, b) -> dict:
    """Register the finished PDF as a PDF source and build its source text, as a later re-summary from
    Drive would. Compares its words with the capture's own source text."""
    from .fwtools import check_fulltext
    from .pipeline import Pipeline
    pdf = Path(b.m["pdf"]["path"])
    src = {"type": "pdf", "path": str(pdf), "title": b.m["source"].get("title", "") + " (from PDF)",
           "author": b.m["source"].get("author", "")}
    b2, _ = library.register(tcfg, src, {}, None)
    state = Pipeline(tcfg, b2, log=lambda s: None).run(until="SUMMARY_PENDING")
    out = {"state": state}
    ft = sorted(glob.glob(str(b2.output_dir / "Full Text draft*")))
    orig = sorted(glob.glob(str(b.output_dir / "Full Text draft*")))
    if ft:
        j = Path(tcfg.home) / "ft.json"
        import contextlib, io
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
        shutil.copy(cfg.home / "config.toml", home / "config.toml")
        (home / "books").mkdir()
        shutil.copytree(cfg.books_dir / book_id, home / "books" / book_id,
                        ignore=shutil.ignore_patterns("lock", "*.lock"))
        tcfg = load_config(home)
        b = library.resolve(tcfg, book_id)
        # paths inside the copied manifest still point at the workspace: re-root them
        for k in ("pdf",):
            if b.m.get(k, {}).get("path"):
                b.m[k]["path"] = str(Path(str(b.m[k]["path"]).replace(str(cfg.books_dir), str(tcfg.books_dir))))
        pl = Pipeline(tcfg, b, log=lambda s: None)
        pl.build_capture_pages(b.stage("acquire"), force=True)
        b.save()
        b.reset_stage("ocr")
        b.transition("OCR", "regression rebuild", force=True)
        state = pl.run(until="SUMMARY_PENDING")
        snap = _snapshot(b)
        snap["state"] = state
        snap["source_from_pdf"] = _source_from_pdf(tcfg, b)
        return snap


def _diff(exp: dict, got: dict) -> list[str]:
    out = []
    for k in ("pages", "decision", "notes", "index", "state"):
        if exp.get(k) != got.get(k):
            out.append(f"{k}: was {exp.get(k)}, now {got.get(k)}")
    if exp.get("labels") != got.get("labels"):
        ch = [i + 1 for i, (a, b) in enumerate(zip(exp.get("labels", []), got.get("labels", []))) if a != b]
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
    return out


def run(cfg, update: bool = False, log=print) -> dict:
    reg = cfg.home / "regression"
    books = json.loads((reg / "books.json").read_text())["books"]
    (reg / "expected").mkdir(parents=True, exist_ok=True)
    report = {}
    for bid in books:
        log(f"{bid}: rebuilding a copy from its saved screens…")
        got = rebuild_copy(cfg, bid, log)
        exp_path = reg / "expected" / f"{bid}.json"
        if update or not exp_path.exists():
            atomic_write_json(exp_path, got)
            report[bid] = {"saved": True, "links": len(got["links"]), "decision": got["decision"],
                           "source_from_pdf": got["source_from_pdf"]}
            log(f"  saved as the answer key ({len(got['links'])} links, {got['decision']})")
            continue
        diffs = _diff(json.loads(exp_path.read_text()), got)
        report[bid] = {"differences": diffs}
        log("  no differences" if not diffs else "  DIFFERENCES:\n    " + "\n    ".join(diffs[:30]))
    return report
