"""Text-layer scorecard: a finished book PDF's extractable text (PDFKit's page strings, what a copy in
Preview gives) against the reader's own page text (Apple Books' `page_text`, captured with every screen),
page by page. Books without reader text (scans, photos, EPUBs) are not scored.

Per page the two word sequences are aligned (difflib on lowercase letters and digits) and every
difference is put in one class:
  missing      reader words absent from the PDF text (not figure text)
  figure       reader words absent from the PDF that are the page's figure text (allowed by the rule)
  reader_dup   reader words the reader's text repeats (a paragraph carrying the next ones again)
  page_spill   reader words on the PDF page before or after (the screen page runs past the printed one)
  moved        reader words present in the PDF but out of order (split columns, a box mid-sentence)
  letters      a word with wrong letters ("tbe" for "the")
  spacing      a word split or two joined ("some thing")
  end_punct    a sentence's closing . ? ! missing in the PDF
  punct        other punctuation the reader has and the PDF lacks (comma, quote, apostrophe)
  extra        PDF words the reader text doesn't have (picture text left in, OCR noise, contents pages)
Rates per book and a proposed pass bar go to scorecard.json, rates.json and SCORECARD.md. Read-only:
nothing in the workspace changes."""

from __future__ import annotations

import collections
import difflib
import json
import logging
import re
import unicodedata
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .util import join_line_hyphens, word_chars

logger = logging.getLogger(__name__)

TR = str.maketrans(
    {
        "\u200b": "",
        "\u200c": "",
        "\u200d": "",
        "\ufeff": "",
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "′": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "″": '"',
        "­": "",
        "‐": "-",
        "‑": "-",
        " ": " ",
        " ": " ",
        " ": " ",
        " ": " ",
    }
)
DASH = re.compile(r"[‒–—―]|--+")


def norm_text(t):
    t = unicodedata.normalize("NFKC", t).translate(TR)
    return DASH.sub(" — ", t)


# a note marker glued to a word: "sleep.I", 'how."61', "Waal15", "tail.*1", "nations.II,III"
MARK = re.compile(r'(?:(?<=[.,;:!?"\')\]])(?:\*?\d{1,3}|[IVXL]{1,5}(?:,[IVXL]{1,5})*)|(?<=[a-z]{3})\*?\d{1,3})$')


def words(t):
    return [MARK.sub("", w) for w in norm_text(t).split() if w != "—" and not re.fullmatch(r"[*†‡]\d*", w)]


def key(w):
    return word_chars(w)


def pdf_pages(pdf) -> list[str]:
    from . import native

    pages = []
    for p in native.pdftext(Path(pdf)):
        # a word broken over a line end ("prod-" / "ucts.") is one word when the text is read
        p = join_line_hyphens(p)
        p = re.sub(r"(\w)[-‐]\n(?=[A-Z0-9])", r"\1-", p)  # "Knows-" / "Best": a real hyphen
        pages.append(p)
    return pages


END = re.compile(r'[.?!][\'")\]]*$')


def score_page(rtext, ptext, figwords, near=""):
    R = [w for w in words(rtext) if key(w)]
    P = [w for w in words(ptext) if key(w)]
    rk, pk = [key(w) for w in R], [key(w) for w in P]
    c = collections.Counter()
    ex = collections.defaultdict(list)
    sm = difflib.SequenceMatcher(None, rk, pk, autojunk=False)
    miss_idx, extra_idx = [], []

    def pair(ri, pi):
        r, p = R[ri], P[pi]
        if END.search(r) and not END.search(p):
            c["end_punct"] += 1
            ex["end_punct"].append(f"{r} -> {p}")
            return
        pr = collections.Counter(re.sub(r"[0-9A-Za-z-]", "", r))
        pq = collections.Counter(re.sub(r"[0-9A-Za-z-]", "", p))
        if pr - pq:  # punctuation the reader has and the PDF lacks (a hyphen at a line end is neutral)
            c["punct"] += 1
            ex["punct"].append(f"{r} -> {p}")
        elif pq - pr:  # the PDF has more: the reader drops a carried-over paragraph's last stop
            c["punct_extra"] += 1

    for op, a0, a1, b0, b1 in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                pair(a0 + d, b0 + d)
            continue
        ra, pa = list(range(a0, a1)), list(range(b0, b1))
        if op == "replace":
            if "".join(rk[a0:a1]) == "".join(pk[b0:b1]):  # split or joined words
                c["spacing"] += len(ra)
                ex["spacing"].append(" ".join(R[a0:a1]) + " -> " + " ".join(P[b0:b1]))
                continue
            if len(ra) == len(pa):
                left_r, left_p = [], []
                for i, j in zip(ra, pa, strict=False):
                    if difflib.SequenceMatcher(None, rk[i], pk[j]).ratio() >= 0.6:
                        c["letters"] += 1
                        ex["letters"].append(f"{R[i]} -> {P[j]}")
                    else:
                        left_r.append(i)
                        left_p.append(j)
                ra, pa = left_r, left_p
        miss_idx += ra
        extra_idx += pa
    # out of order: a missing word found among the extra words of the page
    pool = collections.Counter(pk[j] for j in extra_idx)
    still = []
    for i in miss_idx:
        if pool[rk[i]] > 0:
            pool[rk[i]] -= 1
            c["moved"] += 1
        else:
            still.append(i)
    # the reader's own text sometimes repeats itself (a paragraph carrying the next ones again): a run of
    # missing words found elsewhere in the page's reader text is the reader's duplicate, not a loss
    dup, spill = set(), set()
    joined = " " + " ".join(rk) + " "
    run = []
    for i in still + [None]:
        if i is not None and (not run or i == run[-1] + 1):
            run.append(i)
            continue
        if len(run) >= 4:
            s = " " + " ".join(rk[j] for j in run) + " "
            k0 = joined.find(s)
            if k0 >= 0 and joined.find(s, k0 + 1) >= 0:
                dup.update(run)
            elif s in near:
                # the reader's screen page running on into the next printed page (or starting on the one
                # before): the words are on that PDF page
                spill.update(run)
        run = [i] if i is not None else []
    c["reader_dup"] += len(dup)
    c["page_spill"] += len(spill)
    still = [i for i in still if i not in dup and i not in spill]
    for i in still:
        if rk[i] in figwords:
            c["figure"] += 1
        else:
            c["missing"] += 1
            ex["missing"].append(R[i])
    c["extra"] += sum(pool.values())
    ex["extra"] = [P[j] for j in extra_idx if pool.get(pk[j], 0) > 0][:40]
    c["words"] = len(R)
    return c, ex


def book(d: str | Path):
    d = Path(d)
    b = d.name
    try:
        pages = json.loads((d / "pages.json").read_text())["pages"]
    except (OSError, ValueError, KeyError):
        logger.debug("no pages.json in %s", d, exc_info=True)
        return b, None
    try:
        art = json.loads((d / "manifest.json").read_text()).get("artifacts", {}).get("searchable_pdf") or {}
    except (OSError, ValueError, AttributeError):
        logger.debug("no manifest artifacts in %s", d, exc_info=True)
        art = {}
    pdfs = [art["path"]] if art.get("path") and Path(art["path"]).exists() else []
    if not pdfs or sum(1 for e in pages if e.get("page_text")) < 0.8 * len(pages):
        return b, {"skipped": "no output PDF" if not pdfs else "no reader text"}
    pp = pdf_pages(pdfs[-1])
    tot: collections.Counter[str] = collections.Counter()
    worst = []
    examples: collections.defaultdict[str, list] = collections.defaultdict(list)
    for i, e in enumerate(pages):
        rt = e.get("page_text")
        if not rt or i >= len(pp):
            continue
        rt = "\n".join(rt) if isinstance(rt, list) else rt
        figw: set = set()
        f = d / "ocr" / f"page_{i + 1:04d}.json"
        if f.exists():
            for ln in json.loads(f.read_text()).get("figure_lines", []):
                figw.update(key(w) for w in words(ln.get("text", "")))
        near = " " + " ".join(key(w) for q in (i - 1, i + 1) if 0 <= q < len(pp) for w in words(pp[q]) if key(w)) + " "
        c, ex = score_page(rt, pp[i], figw, near)
        tot.update(c)
        bad = c["missing"] + c["moved"] + c["letters"] + c["end_punct"] + c["spacing"]
        if bad:
            worst.append(
                (bad, i + 1, {k: c[k] for k in ("missing", "moved", "letters", "spacing", "end_punct") if c[k]})
            )
        for k, v in ex.items():
            if v and len(examples[k]) < 60:
                examples[k].append((i + 1, v[:8]))
    worst.sort(reverse=True)
    return b, {
        "pdf": Path(pdfs[-1]).name,
        "pages": len(pages),
        "totals": dict(tot),
        "worst_pages": worst[:25],
        "examples": dict(examples),
    }


def rates(t):
    n = max(1, t.get("words", 0))
    return {
        "words": t.get("words", 0),
        "coverage": 1 - t.get("missing", 0) / n,
        "order": 1 - t.get("moved", 0) / n,
        "letters": 1 - (t.get("letters", 0) + t.get("spacing", 0)) / n,
        "end_punct_missing": t.get("end_punct", 0),
        "figure_out": t.get("figure", 0),
        "extra": t.get("extra", 0),
        "punct_missing": t.get("punct", 0),
    }


def run(books_dir: Path, out: Path, books: list[str] | None = None, workers: int = 6) -> dict:
    """Score `books` (default: every book folder) and write the results to `out`. Returns the per-book rates."""
    from . import native

    out.mkdir(parents=True, exist_ok=True)
    native.ensure_built()  # once, before the workers (each would build it at the same time)
    dirs = [books_dir / b for b in books] if books else sorted(p for p in books_dir.iterdir() if p.is_dir())
    res = {}
    with ProcessPoolExecutor(workers) as pool:
        for b, r in pool.map(book, [str(p) for p in dirs]):
            if r is not None:
                res[b] = r
    (out / "scorecard.json").write_text(json.dumps(res, indent=1))
    rows = [(b, rates(r["totals"])) for b, r in sorted(res.items()) if "skipped" not in r]
    (out / "rates.json").write_text(json.dumps(dict(rows), indent=1))
    report(out, res, rows)
    return dict(rows)


NONE_SCORED = "No book was scored"
# proposed pass bar (the operator sets the final numbers)
BAR = {"coverage": 0.999, "order": 0.999, "letters": 0.999, "stops_per_10k": 1.0, "punct_per_10k": 5.0}


def report(out, res, rows):
    L = [
        "# Text-layer scorecard",
        "",
        "Each finished PDF read the way Preview copies it (PDFKit), word by word against Apple Books' own page text.",
        "Proposed pass bar: coverage, order and letters at least 99.9%; at most 1 missing sentence stop and 5 other",
        'missing punctuation marks per 10,000 words. "Extra" (PDF words the reader text lacks: picture text left in,',
        "OCR noise, the contents page) is reported, not yet scored.",
        "",
        "| Book | Words | Coverage | Order | Letters | Stops /10k | Punct /10k | Extra | Pass |",
        "|---|---:|---:|---:|---:|---:|---:|---:|:---:|",
    ]
    n_pass = 0
    for b, x in sorted(rows, key=lambda r: r[1]["coverage"] + r[1]["order"] + r[1]["letters"]):
        k = x["words"] / 10000 or 1
        stops, punct = x["end_punct_missing"] / k, x["punct_missing"] / k
        ok = (
            x["coverage"] >= BAR["coverage"]
            and x["order"] >= BAR["order"]
            and x["letters"] >= BAR["letters"]
            and stops <= BAR["stops_per_10k"]
            and punct <= BAR["punct_per_10k"]
        )
        n_pass += ok
        L.append(
            f"| {b} | {x['words']:,} | {x['coverage']:.2%} | {x['order']:.2%} | {x['letters']:.2%} | "
            f"{stops:.1f} | {punct:.1f} | {x['extra']:,} | {'yes' if ok else 'no'} |"
        )
    skipped = [(b, r["skipped"]) for b, r in sorted(res.items()) if "skipped" in r]
    not_scored = f"Not scored: {len(skipped)} ({', '.join(f'{b} ({why})' for b, why in skipped)})."
    head = (
        f"**{n_pass} of {len(rows)} scored books pass.**"
        if rows
        else f"**{NONE_SCORED}.** Only an Apple Books capture has the reader's page text to score against."
    )
    L[1:1] = ["", f"{head} {not_scored}"]
    (Path(out) / "SCORECARD.md").write_text("\n".join(L) + "\n")
