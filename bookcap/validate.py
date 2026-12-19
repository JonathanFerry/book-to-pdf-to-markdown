"""Book-level validation: completeness, text-layer/PDF verification, quality gate.

Completeness statuses (never upgraded by a heuristic):

* ``verified`` — independent evidence that no page/screen is missing:
    - PDF route: the source file itself (every page preserved; page count equal);
    - capture route: start proven (previous-key no-op), every adjacency proven by
      back-step (or a reader-reported position advancing by one), end proven by
      the end-of-book probe, and no unresolved navigation anomaly;
    - photo route: printed page numbers run without gaps or repeats across the
      numbered range, and the job states the expected first/last printed page
      (otherwise the ends of the book cannot be proven).
* ``heuristic`` — no contradiction found, but the evidence is OCR/continuity
  only. The book goes to NEEDS_REVIEW; a person can accept it.
* ``failed`` — positive evidence of a missing, duplicated or misordered page.

A book is PDF_READY only with completeness ``verified``, a PDF that passed
`pdfverify`, and no blocking quality flag. Figures, tables and formulas never
block the PDF (it carries the page images); they go to the review queue for the
text/summary stage.
"""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any

from . import pdfverify
from .review import build_review_queue
from .util import read_json, read_jsonl, rtl_letters, sha256_file, word_chars

logger = logging.getLogger(__name__)

BLOCKING = {
    "printed_page_gap",
    "printed_page_repeat",
    "printed_page_backwards",
    "duplicate_page",
    "extra_pages",
    "near_duplicate_neighbours",
    "order_unverified",
    "ink_without_text",
    "near_empty_ocr",
    "image_unreadable",
    "blurred_photo",
    "dark_photo",
    "damaged_photo",
    "damaged_pages",
    "journal_truncated",
    "possible_duplicate_photo",
    "text_layer_figure_pages",
    "misread_text",
    "columns_read_across",
    "facing_pages",
}
ROUTE_INFO_ONLY = {
    "pdf": {
        "printed_page_gap",
        "printed_page_repeat",
        "printed_page_backwards",
        "extra_pages",
        "duplicate_page",
        "near_duplicate_neighbours",
    }
}
LOW_CONF_PAGE_SHARE = 0.02  # more than 2 % unreadable pages blocks


def capture_completeness(pl) -> dict:
    b = pl.book
    cap = b.m.get("capture", {})
    recs = read_jsonl(b.captures_journal)
    evidence, problems = [], []
    if cap.get("start", {}).get("verified"):
        evidence.append("start: 'previous' changed nothing on the first screen")
    else:
        problems.append("start of book not proven")
    proven = {"start", "backstep", "backstep-recovered", "backstep-resume", "location"}
    unproven = [r["seq"] for r in recs if r["verified"] not in proven]
    if unproven:
        problems.append(
            f"{len(unproven)} screen(s) committed without adjacency proof (verify_mode={cap.get('verify_mode')})"
        )
    else:
        by_loc = sum(1 for r in recs if r["verified"] == "location")
        how = (
            "back-step navigation"
            if not by_loc
            else f"the reader's page number advancing by one ({by_loc}) and back-step navigation ({len(recs) - 1 - by_loc})"
        )
        evidence.append(f"all {len(recs)} adjacencies proven by {how}")
        blanks = [r["seq"] for r in recs if "blank_page" in (r.get("flags") or [])]
        if blanks:
            evidence.append(f"blank page(s) accepted by page number, worth a glance: screens {blanks[:30]}")
    end = cap.get("end") or {}
    if end.get("verified"):
        evidence.append(f"end: 'next' changed nothing {end.get('next_noop_presses')}x while 'previous' worked")
    else:
        problems.append("end of book not proven")
    recovered = [s for s in b.m["suspects"] if s["kind"] == "multi_advance"]
    if recovered:
        evidence.append(f"{len(recovered)} multi-screen turn(s) detected and the skipped screens recovered")
    status = "verified" if not problems else ("heuristic" if recs else "failed")
    return {
        "status": status,
        "evidence": evidence,
        "problems": problems,
        "screens": len(recs),
        "scope": "every screen the reader app navigates through, in its own order; content the reader does not "
        "display (e.g. a sample's missing chapters) cannot be detected",
    }


def _photo_numbers(idx: dict, read: dict[int, int], expected_range) -> tuple[list[int | None], dict[int, str]]:
    """Each page's printed number for the completeness count, in reading order: the number the OCR stage
    read (analysis.json, which recovers folio lines the first OCR pass at acquire missed), else, for an
    unnumbered page, the missing number of the gap it sits in (the same placement acquire uses). Returns
    the numbers, and the photo behind each number that was inferred rather than read."""
    from .routes.photos import _place_unnumbered

    cands: list[dict[str, Any]] = []
    for e in idx["pages"]:
        ref = e.get("source_ref") or {}
        cands.append(
            {"printed_num": read.get(e["index"]), "photo": ref.get("photo") or str(e["index"]), "half": ref.get("half")}
        )
    _place_unnumbered(cands, list(range(len(cands))), expected_range)
    nums = [c["printed_num"] if c["printed_num"] is not None else c.get("inferred_printed") for c in cands]
    return nums, {c["inferred_printed"]: c["photo"] for c in cands if c.get("inferred_printed") is not None}


def photo_completeness(pl, ana: dict) -> dict:
    """Photos: read page numbers must not repeat or go backwards, and with the expected
    printed range stated, the number of pages placed in that range must equal its size.
    An unnumbered page, such as a chapter opener, fills a gap only by count. A picture plate, a blank
    page or the back cover fills it just as well when the page itself was never photographed, so such
    a book is not verified: the photos are named for the operator to check.
    Page numbers are the OCR stage's (analysis.json), not the first pass's that acquire ordered by."""
    seq = ana["book"]["printed_sequence"]
    opts = pl.book.m["options"]
    idx = pl.pages_index()
    evidence, problems = [], []
    read = {
        p["page"]: p["printed_num"]
        for p in ana["pages"]
        if p.get("printed_kind") == "arabic" and p.get("printed_num") is not None
    }
    nums = list(read.values())
    if not nums:
        return {
            "status": "heuristic",
            "evidence": [],
            "problems": ["no printed page numbers were read; order and completeness rest on capture order"],
        }
    if seq.get("repeats") or seq.get("backwards"):
        problems.append("printed page numbers repeat or go backwards")
    evidence.append(f"printed numbers read on {len(nums)} page(s), {min(nums)}–{max(nums)}")
    exp = opts.get("expected_printed_range")
    placed, inferred = _photo_numbers(idx, read, exp)
    if inferred:
        evidence.append(f"{len(inferred)} unnumbered page(s) placed into gaps of the sequence (inferred, not read)")
    status = "heuristic"
    if exp:
        lo, hi = int(exp[0]), int(exp[1])
        in_range = [n for n in placed if n is not None and lo <= n <= hi]
        need = hi - lo + 1
        if len(in_range) < need:
            problems.append(
                f"{need - len(in_range)} page(s) missing: {len(in_range)} photographed pages for printed pages {lo}–{hi} ({need})"
            )
        elif len(in_range) > need:
            problems.append(
                f"{len(in_range) - need} page(s) more than printed pages {lo}–{hi}: duplicate or misread numbers"
            )
        else:
            evidence.append(f"page count matches printed pages {lo}–{hi} ({need})")
        if seq.get("gaps") and len(in_range) == need and not problems:
            evidence.append("every gap in the read numbers is filled by an unnumbered page")
        guessed = [f"page {n}: {photo}" for n, photo in sorted(inferred.items()) if lo <= n <= hi]
        status = "failed" if problems else "heuristic" if guessed else "verified"
        if guessed:
            problems.append(
                f"{len(guessed)} photo(s) show no page number and were placed by count ({', '.join(guessed)}): "
                "check that each is that page, not a picture or cover in its place"
            )
    else:
        problems.append(
            "ends of the book unproven: give the printed page range to verify by page count "
            "(add-photos --expected-range FIRST LAST, or expected_printed_range in a batch job)"
        )
    return {"status": status, "evidence": evidence, "problems": problems}


RTL_PAGE_LETTERS = 20  # right-to-left letters that make a page an RTL page (a passage, not a stray symbol)
# The share of the book's letters in right-to-left script that stops the book. Below it (an epigraph, a
# quotation in an English book) the pages are named in validation.json and the run's log, and the book goes on.
RTL_BOOK_SHARE = 0.05


def rtl_census(pl, idx: dict) -> dict:
    """The pages (1-based) whose text holds a right-to-left passage, and the book's right-to-left and total
    letters. The text layer and OCR give such text in an order the page-cited Markdown can't rely on."""
    out, rtl, total = [], 0, 0
    for e in idx["pages"]:
        try:
            o = pl.ocr_for(e)
        except Exception:
            logger.debug("could not load OCR for a page", exc_info=True)
            continue
        text = " ".join(ln.get("text", "") for ln in (o or {}).get("lines", []))
        n = rtl_letters(text)
        rtl += n
        total += len(word_chars(text, digits=False))
        if n >= RTL_PAGE_LETTERS:
            out.append(e["index"])
    return {"pages": out, "rtl_letters": rtl, "letters": total}


def rtl_pages(pl, idx: dict) -> list[int]:
    """Pages (1-based) whose text holds a right-to-left passage."""
    return rtl_census(pl, idx)["pages"]


def evaluate(pl) -> dict:  # noqa: C901
    b = pl.book
    idx = pl.pages_index()
    ana = read_json(b.output_dir / "analysis.json") or {"pages": [], "book": {"flags": [], "printed_sequence": {}}}
    route = idx["route"]
    if route == "epub":
        return evaluate_epub(pl, idx)
    if route == "pdf":
        n_src = b.m["stages"]["acquire"].get("pdf_info", {}).get("pages")
        comp = {
            "status": "verified" if n_src == len(idx["pages"]) else "failed",
            "evidence": [f"source PDF pages preserved: {n_src}"],
            "problems": [] if n_src == len(idx["pages"]) else ["page count mismatch"],
        }
    elif route == "capture" and pl.route == "pdf":
        # a PDF rescanned through the capture process: every source page rendered once
        n_src = b.m["stages"]["acquire"].get("pdf_info", {}).get("pages")
        ok = n_src == len(idx["pages"])
        comp = {
            "status": "verified" if ok else "failed",
            "evidence": [f"every source PDF page rendered: {n_src}"],
            "problems": [] if ok else ["page count mismatch"],
        }
    elif route == "photos":
        comp = photo_completeness(pl, ana)
    else:
        comp = capture_completeness(pl)
    # PDF verification
    pdf_path = Path(b.m["pdf"]["path"])
    title, author = pl.title_author()
    if route == "pdf":
        pdf_rep = verify_preserved_pdf(pl, pdf_path, title, author)
    else:
        pdf_rep = pdfverify.verify_pdf(pdf_path, pl._pdf_pages(), title, author)
        links = b.stage("pdf").get("links")
        if links:
            from .pdfbuild import verify_links

            lp = verify_links(pdf_path, links)
            import pikepdf

            from .linkaudit import audit

            with pikepdf.open(pdf_path) as _pdf:
                _labels = [str(pikepdf.Page(pg).label) for pg in _pdf.pages]
            la = audit(links.get("placed") or [], pl._pdf_pages(), _labels)
            lp += la["problems"]
            pdf_rep.setdefault("checks", {})["links"] = {
                "web": links["web"],
                "internal": links["internal"],
                "unresolved": len(links["unresolved"]),
                "unplaced": len(links.get("unplaced", [])),
                "audit": {"checked": la["checked"], "kinds": la["kinds"]},
                "problems": lp[:20],
            }
            if lp:
                pdf_rep["problems"] = pdf_rep.get("problems", []) + [f"links: {x}" for x in lp[:5]]
                pdf_rep["ok"] = False
    # Quality gate. Each problem is (key, text): the key names it the same way on every rebuild, so a
    # problem the operator has accepted for this book stays accepted (`bookcap accept` records the keys).
    from . import readercheck

    items: list[tuple[str, str]] = []
    info_only = ROUTE_INFO_ONLY.get(route, set())
    page_flags = [f for p in ana["pages"] for f in p["flags"]]
    all_flags = page_flags + ana["book"]["flags"] + [s for s in b.m["suspects"] if s.get("stage") == "acquire"]
    rc: dict[str, Any] = {"available": False}
    if route == "capture":
        try:
            rc = readercheck.check(b.root, idx["pages"], pdf_path)
        except Exception as e:  # the check is evidence; its failure is reported, never a pass
            rc = {"available": False, "error": f"{type(e).__name__}: {e}"}
    cleared = []
    for f in all_flags:
        if f["kind"] in BLOCKING and f["kind"] not in info_only and f.get("severity") in ("review", "error"):
            why = readercheck.clears(f, rc, idx["pages"])
            if why:
                cleared.append({"kind": f["kind"], "page": f.get("page"), "why": why})
                continue
            items.append(
                (
                    f"{f['kind']}:{f.get('page') or ''}",
                    f"{f['kind']}" + (f" (page {f.get('page')})" if f.get("page") else "") + f": {f['detail']}",
                )
            )
    lowp = [p["page"] for p in ana["pages"] if any(f["kind"] == "low_confidence_page" for f in p["flags"])]
    low_open = []
    for p in lowp:
        why = readercheck.clears({"kind": "low_confidence_page", "page": p}, rc, idx["pages"])
        if why:
            cleared.append({"kind": "low_confidence_page", "page": p, "why": why})
        else:
            low_open.append(p)
    if low_open and len(low_open) > max(1, LOW_CONF_PAGE_SHARE * len(ana["pages"])):
        items.append(
            (
                "low_confidence_pages:" + ",".join(map(str, low_open)),
                f"{len(low_open)} page(s) with low OCR confidence (first: {low_open[:5]})",
            )
        )
    if rc.get("available") and not rc["ok"]:
        for p in rc["failed_pages"]:
            info = rc["pages"][p]
            items.append(
                (
                    f"reader_text:{p}",
                    f"text differs from Apple Books' own text (page {p}): "
                    + (
                        f"words missing from the PDF: '{info['lost'][0][:80]}'"
                        if info["lost"]
                        else f"letters {info['letters']:.0%}"
                    ),
                )
            )
        for k, v in readercheck.BOOK_MIN.items():
            if rc["rates"][k] < v:
                items.insert(
                    0,
                    (
                        f"reader_text_book:{k}",
                        f"book {k} {rc['rates'][k]:.2%} against Apple Books' own text (bar {v:.0%})",
                    ),
                )
    census = rtl_census(pl, idx)
    rtl = census["pages"]
    rtl_share = census["rtl_letters"] / max(1, census["letters"])
    rtl_note = {}
    if rtl and rtl_share < RTL_BOOK_SHARE:
        # a passage or two in an otherwise left-to-right book: named, not a stop
        rtl_note = {
            "pages": rtl,
            "share_of_letters": round(rtl_share, 4),
            "note": "short right-to-left passage(s) (Arabic or Hebrew script): the Markdown may give their words "
            "in the wrong order; check these pages against the PDF",
        }
    elif rtl:
        t = (
            f"right-to-left text is not supported: {len(rtl)} page(s) hold Arabic or Hebrew script "
            f"(first: {rtl[:5]}), which the Markdown would give in the wrong order"
        )
        items.insert(0, ("rtl_text:", t))
    if comp["status"] != "verified":
        t = f"completeness {comp['status']}: " + "; ".join(comp["problems"])
        items.insert(0, ("completeness:" + t, t))
    if not pdf_rep["ok"]:
        t = "PDF verification failed: " + "; ".join(pdf_rep["problems"][:3])
        items.insert(0, ("pdf:" + t, t))
    accepted_keys = set((b.m.get("options") or {}).get("accepted_flags") or {})
    earlier = _accepted_texts(b.m.get("state_history") or [])
    accepted, blocking, keys, legacy = [], [], [], []
    for k, t in items:
        ek = evidence_key(k, t)
        if ek in accepted_keys or t in earlier:
            accepted.append(t)
        else:
            blocking.append(t)
            keys.append(ek)
            if k in accepted_keys:  # accepted under an old kind:page key, without its evidence
                legacy.append(t)
    queue = build_review_queue(pl, ana)
    decision = "PDF_READY" if not blocking else "NEEDS_REVIEW"
    cover = b.m.get("cover") or {}
    if cover and (cover.get("title_matches_record") is False or cover.get("author_matches_record") is False):
        cover["note"] = "the cover's title or author differs from the record: check the book's details"
    return {
        "decision": decision,
        "completeness": comp,
        "pdf": pdf_rep,
        "blocking": blocking,
        "blocking_keys": keys,
        "accepted_earlier": accepted,
        "cleared_by_reader_text": cleared,
        **({"reopened_legacy_acceptances": legacy} if legacy else {}),
        "reader_text": {k: v for k, v in rc.items() if k != "pages"},
        "review_queue": queue,
        "route": route,
        **({"cover": cover} if cover else {}),
        "flag_counts": _counts(all_flags),
        **({"rtl_passages": rtl_note} if rtl_note else {}),
    }


EVIDENCE_KEY_VERSION = "v2"


def evidence_key(key: str, text: str) -> str:
    """The name an operator acceptance is recorded under: the check and page (`key`) plus a digest of
    the problem as shown (`text`: kind, page and the finding's detail, which carries the region, the
    missing words or the measured rate). The same finding on a rebuild gets the same name; a different
    finding on the same page (another region, other missing text) gets a new one and is asked again.
    Whitespace and case are normalized; notes and times are not part of it. Keys from before this
    version (bare `kind:page`) no longer match: such a finding is asked once more, then recorded here."""
    norm = " ".join(text.split()).casefold()
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return f"{EVIDENCE_KEY_VERSION}:{key.split(':', 1)[0]}:{_key_page(key)}:{digest}"


def _key_page(key: str) -> str:
    rest = key.split(":", 1)[1] if ":" in key else ""
    return rest if rest.isdigit() or rest == "" else ""


def _accepted_texts(history: list[dict]) -> set[str]:
    """Problems the operator accepted before keys were recorded: the texts of a NEEDS_REVIEW stop that an
    operator acceptance followed. The same text on a rebuild is the same problem, already decided."""
    out: set[str] = set()
    for a, nxt in zip(history, history[1:], strict=False):
        if a.get("state") == "NEEDS_REVIEW" and "operator accepted" in str(nxt.get("reason", "")):
            out.add(str(a.get("reason", "")))
    texts = set()
    for r in out:
        texts.add(r)
        texts.update(x for x in re.split(r"; (?=[a-z_]+ \(page|\d+ page\(s\)|completeness|PDF verification)", r) if x)
    return texts


def _counts(flags):
    c: dict[str, int] = {}
    for f in flags:
        c[f["kind"]] = c.get(f["kind"], 0) + 1
    return c


def verify_preserved_pdf(pl, pdf_path: Path, title: str, author: str) -> dict:
    """Checks for a preserved/cleaned/repaired source PDF."""
    import random

    from . import native
    from .routes import pdf_source
    from .util import run

    problems, checks = [], {}
    idx = pl.pages_index()
    info = pdf_source.inspect_pdf(pdf_path)
    checks["pages"] = info["pages"]
    if info["pages"] != len(idx["pages"]):
        problems.append("page count changed")
    checks["markup_remaining"] = info["markup"]
    if info["markup"]:
        problems.append(f"markup annotations remain: {info['markup']}")
    base_info = pdf_source.inspect_pdf(pl.absp(idx["base_pdf"]))
    changed = [
        i + 1
        for i, (a, c) in enumerate(zip(base_info["content_hashes"], info["content_hashes"], strict=False))
        if a != c
    ]
    need = set(idx.get("need_ocr", []))
    unexpected = [p for p in changed if p not in need]
    checks["content_changed_pages"] = changed[:50]
    if idx["mode"] != "rebuild" and unexpected:
        problems.append(f"page content changed on pages {unexpected[:10]}")
    q = run(["qpdf", "--check", str(pdf_path)], timeout=600, check=False)
    checks["qpdf_check"] = {"exit": q.returncode, "tail": q.stdout.strip().splitlines()[-1:] if q.stdout else []}
    if q.returncode == 2:
        problems.append("qpdf --check reports errors")
    # Two independent extractions agree per page
    a = pdfverify.pdftotext_pages(pdf_path)
    bpages = pdfverify.pypdf_pages(pdf_path)
    content = [
        (i + 1, pdfverify.content_overlap(x, y), pdfverify.similarity(x, y))
        for i, (x, y) in enumerate(zip(a, bpages, strict=False))
        if len(pdfverify.letters(x)) > 40
    ]
    checks["second_extraction"] = {
        **({} if content else {"status": "not compared"}),
        "pages_compared": len(content),
        "content_min": round(min(c for _, c, _ in content), 4) if content else None,
        "content_mean": round(sum(c for _, c, _ in content) / len(content), 4) if content else None,
        "order_differs_pages": [p for p, _, o in content if o < 0.95][:50],
        "content_differs_pages": [(p, round(c, 3)) for p, c, _ in content if c < 0.97][:50],
    }
    bad = [p for p, c, _ in content if c < 0.97]
    if bad:
        problems.append(f"pdftotext and pypdf extract different content on {len(bad)} page(s): {bad[:10]}")

    # Text exists on every inked page
    def ocr_letters(e):
        """Letters OCR found on the page, or None when the page wasn't OCR'd."""
        try:
            o = pl.ocr_for(e) if e.get("ocr") else None
        except Exception:
            logger.debug("could not load OCR for a page", exc_info=True)
            o = None
        return None if o is None else sum(len(pdfverify.letters(ln.get("text", ""))) for ln in o.get("lines", []))

    textless: list[int] = []
    pictures: list[int] = []
    for i, t in enumerate(a):
        if len(pdfverify.letters(t)) >= 10 or idx["pages"][i].get("blank"):
            continue
        n = ocr_letters(idx["pages"][i])
        # a picture with no words (a drawing, a photo) has nothing to put in a text layer
        (pictures if n is not None and n < 10 else textless).append(i + 1)
    checks["inked_pages_without_text"] = textless[:50]
    checks["picture_pages_without_words"] = pictures[:50]
    if textless:
        problems.append(f"{len(textless)} inked page(s) still have no text layer: {textless[:10]}")
    # PDFKit opens it and finds sampled words on the right pages
    rng = random.Random(3)
    # Whole words from the middle of lines only: a word the book hyphenates across a
    # line break is legitimately not findable as one word in Preview.
    cand = []
    for e in idx["pages"]:
        o = pl.ocr_for(e)
        if not o:
            continue
        for ln in o["lines"]:
            ws = ln.get("words") or []
            for w in ws[1:-1]:
                t = w["text"]
                if len(t) >= 8 and t.isalpha() and unicodedata.bidirectional(t[0]) not in ("R", "AL"):
                    cand.append((e["index"], t))  # (right-to-left words: PDFKit's search depends on stored order)
    sample = rng.sample(cand, min(12, len(cand)))
    try:
        res = native.pdfcheck(pdf_path, [w for _, w in sample])
        found = {f["query"]: f["pages"] for f in res["finds"]}
        miss = [(p, w) for p, w in sample if p not in found.get(w, [])]
        checks["pdfkit"] = {
            "page_count": res["page_count"],
            "title": res["title"],
            "author": res["author"],
            "search_missed": miss,
        }
        if miss:
            problems.append(f"PDFKit search missed {len(miss)} sampled word(s)")
        if res["page_count"] != info["pages"]:
            problems.append("PDFKit page count differs")
    except Exception as e:
        problems.append(f"PDFKit could not open the PDF: {e}")
    checks["metadata"] = {"title": info["docinfo"].get("Title", ""), "author": info["docinfo"].get("Author", "")}
    if title and info["docinfo"].get("Title") != title:
        problems.append("title metadata not set")
    return {"ok": not problems, "checks": checks, "problems": problems}


def evaluate_epub(pl, idx: dict) -> dict:
    """EPUB: complete = every spine file present and parsed, every contents entry resolves,
    and a second, independent extraction (textutil) agrees on each spine item's letters."""

    b = pl.book
    data = read_json(b.root / "work" / "epub_text.json")
    problems, evidence = [], []
    per = []
    for i, (bl, sec) in enumerate(zip(data["blocks"], data["second"], strict=False), 1):
        first = " ".join(t for _, t in bl)
        if len(pdfverify.letters(first)) < 20 and len(pdfverify.letters(sec)) < 20:
            continue
        per.append((i, round(pdfverify.content_overlap(first, sec), 4)))
    low = [(i, c) for i, c in per if c < 0.97]
    if low:
        problems.append(f"second extraction disagrees on {len(low)} spine item(s): {low[:5]}")
    elif not per:
        # nothing to compare is no evidence (a book of pictures, or text neither extractor could read)
        problems.append("second extraction not compared: no spine item has enough text to compare")
    else:
        evidence.append(f"second extraction agrees on all {len(per)} text-bearing spine items")
    if idx.get("toc_unresolved"):
        problems.append(f"{len(idx['toc_unresolved'])} contents entries do not resolve: {idx['toc_unresolved'][:3]}")
    else:
        evidence.append(f"all {idx.get('toc_entries', 0)} contents entries resolve to spine files")
    art = b.m["artifacts"].get("permanent_source", {})
    if art and art.get("sha256") and art["sha256"] == sha256_file(art["path"]):
        evidence.append("EPUB preserved; artifact hash recorded")
    comp = {"status": "verified" if not problems else "failed", "evidence": evidence, "problems": problems}
    blocking = [] if not problems else ["completeness failed: " + "; ".join(problems)]
    return {
        "decision": "PDF_READY" if not blocking else "NEEDS_REVIEW",
        "completeness": comp,
        "pdf": {"ok": not problems, "checks": {"second_extraction": per[:300]}, "problems": problems},
        "blocking": blocking,
        "review_queue": {"items": 0, "est_tokens": 0, "within_budget": True, "by_kind": {}},
        "route": "epub",
        "flag_counts": {},
    }
