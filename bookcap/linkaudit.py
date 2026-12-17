"""Link audit: does every link in a built PDF go somewhere that makes sense?

`pdfbuild.verify_links` proves each placed link is in the PDF, on its own words and pointing at a real
page. This module checks the destination's *meaning*, link by link, by kind:

- web/email: a complete address (no dangling hyphen or dot);
- a contents entry: the page it opens shows that title near the top, or, for front matter without a
  heading, a page that fits the entry ("About the Author" -> a biography);
- a heading that links back: it opens a contents page;
- a chapter reference ("chapter 5"): the page it opens starts chapter 5;
- a note number or note reference: it opens a different page (pairing is checked when built);
- an index number: it opens the page whose printed-page label includes that number;
- anything else: the page it opens contains the link's text.

Returns readable problems ("p. 7: 'Interlude' opens p. 8, which doesn't show that title"). Nothing here
changes a PDF.
"""

from __future__ import annotations

import re

from .pdfbuild import _NUMBER_WORDS, _chapter_number, _close, _matter_score, _norm_words, index_pages
from .util import join_line_hyphens

_WEB_OK = re.compile(r"^(https?://[^\s]+\.[A-Za-z]{2,}[^\s]*|mailto:[^\s@]+@[^\s@]+\.[A-Za-z]{2,})$")


def _notes_page(lines: list[str]) -> bool:
    """A page of notes: lines that start with a note number or mark ("1 This method of travel ...")."""
    return sum(1 for ln in lines if re.match(r"^(\d{1,3}|[*\u2020\u2021])\s+\w", ln)) >= 1 and any(
        re.match(r"^(\d{1,3}|[*\u2020\u2021])\s+\w", ln) for ln in lines[:3]
    )


_FRONT = {"dedication", "title page", "epigraph", "half title", "title"}


def _heading_run(key: str, top: str) -> bool:
    """The entry is the page's heading read as one run from the top ("chapter 10 i the bureaucracy" is
    "chapter 10 the harbour" with the bar misread)."""
    import difflib

    if len(key.split()) < 2 or not top:
        return False
    return (
        top.startswith(key)
        or difflib.SequenceMatcher(None, key, top[: len(key) + 2]).ratio() >= 0.9
        or (len(key.split()) >= 3 and key in top)
    )  # under a chapter label: "HABIT 7 / ... / PRINCIPLES OF ..."


def _label_has(label: str, n: int) -> bool:
    a, _, b = (label or "").replace("–", "-").partition("-")
    if not a.isdigit():
        return False
    return int(a) <= n <= int(b or a)


def audit(placed: list[dict], pages: list[dict], labels: list[str] | None = None) -> dict:  # noqa: C901
    """placed: [{"page": 1-based, "text", "target": 1-based page or URL}] from the PDF build;
    pages: the build's page dicts (with "ocr"); labels: PDF page labels by page."""
    lines = [
        [
            _norm_words(ln.get("text", ""))
            for ln in sorted(
                (p.get("ocr") or {}).get("lines", []) + (p.get("ocr") or {}).get("figure_lines", []),
                key=lambda ln: (ln.get("box") or [0, 0])[1],
            )
        ]
        for p in pages
    ]

    def joined(p):
        """The page's lines top to bottom, plus each hyphen-broken heading read whole ("CHAP-" / "TER 2")."""
        o = p.get("ocr") or {}
        ls = sorted(o.get("lines", []) + o.get("figure_lines", []), key=lambda ln: (ln.get("box") or [0, 0])[1])
        out = []
        for a in ls:
            ta = (a.get("text") or "").strip()
            if ta.endswith("-") and len(ta) > 1 and ta[-2].isalpha() and a.get("box"):
                ax, ay, aw, ah = a["box"]
                below = [
                    b
                    for b in ls
                    if b.get("box")
                    and ay + ah * 0.5 < b["box"][1] < ay + ah * 2.5
                    and b["box"][0] < ax + aw
                    and ax < b["box"][0] + b["box"][2]
                ]
                if below:
                    out.append(_norm_words(ta[:-1] + (min(below, key=lambda ln: ln["box"][1]).get("text") or "")))
        return out

    top = [ls[:6] + joined(p)[:2] for ls, p in zip(lines, pages, strict=False)]
    labels = labels or [str(i + 1) for i in range(len(pages))]
    internal = [e for e in placed if isinstance(e["target"], int)]
    per_page: dict[int, int] = {}
    for e in internal:
        per_page[e["page"]] = per_page.get(e["page"], 0) + 1

    def numeric(t):
        return bool(re.fullmatch(r"\d{1,4}\.?", (t or "").strip()))

    # a notes page: several numbered links, most pointing back to where the references are (a numbered
    # contents page points forward)
    notes_pages = set()
    for pg in per_page:
        nums = [e for e in internal if e["page"] == pg and numeric(e["text"])]
        if len(nums) >= 3 and sum(1 for e in nums if e["target"] < pg) > len(nums) / 2:
            notes_pages.add(pg)
    idx = {i + 1 for i in index_pages(pages)}
    hubs = {pg for pg, n in per_page.items() if n >= 5 and pg not in notes_pages and pg not in idx}
    # a note's number links back to where it is referenced: (note page, reference page)
    back_pairs = {(e["page"], e["target"]) for e in internal if numeric(e.get("text"))}

    # each page's top as one run ("PART 6" / "THE LONG ROAD" reads "part 6 the long road"), and its whole text
    # with words broken across lines joined ("Profitabil-" / "ity"): a heading set over several lines
    def _text(p, n=None):
        o = p.get("ocr") or {}
        ls = sorted(o.get("lines", []) + o.get("figure_lines", []), key=lambda ln: (ln.get("box") or [0, 0])[1])
        raw = "\n".join((ln.get("text") or "").strip() for ln in (ls[:n] if n else ls))
        return _norm_words(join_line_hyphens(raw))

    tops = [_text(p, 8) for p in pages]
    whole = [_text(p) for p in pages]
    # the first chapter a contents page opens: front matter ("Dedication", "Title Page") comes before it
    first_chapter = min(
        (
            e["target"]
            for e in placed
            if e["page"] in hubs
            and isinstance(e["target"], int)
            and re.match(r"\s*(chapter\b|part\b|\d{1,3}[.\s])", e.get("text") or "", re.I)
        ),
        default=0,
    )
    if not first_chapter:
        # a contents page with unnumbered chapters ("Creative Destruction"): the first entry that isn't
        # front matter ("A Title", "Also by ...", "Copyright", "Dedication")
        _front_like = re.compile(
            r"(praise|also by|title page|half title|copyright|dedication|epigraph|"
            r"contents|table of contents|cover|map|about the author)\b"
        )
        first_chapter = min(
            (
                e["target"]
                for e in placed
                if e["page"] in hubs
                and isinstance(e["target"], int)
                and e["target"] > e["page"]
                and not _front_like.match(_norm_words(e.get("text") or ""))
            ),
            default=0,
        )
    problems: list[str] = []
    kinds: dict = {}
    # where the contents page says each chapter starts ("CHAPTER 7 Low Tide" -> its page): a
    # chapter reference opening that page is right even when the opener's numeral isn't in the text
    toc_chapter: dict = {}
    for e in placed:
        m = re.match(r"\s*chapter\s+(\d{1,3})\b", e.get("text") or "", re.I)
        if m and isinstance(e["target"], int) and e["page"] in hubs:
            toc_chapter.setdefault(int(m.group(1)), e["target"])

    # numbered worksheets, figures and tables: the caption each one opens ("Worksheet 1.1", "FIGURE 2.4. ...")
    from .pdfbuild import _LABEL, caption_pages

    cap_at: dict[int, set] = {}
    for (kind, num), (pi, _box) in caption_pages(pages).items():
        cap_at.setdefault(pi + 1, set()).update({(kind, num), (None, num)})

    def labelled(t):
        """(kind, number) a reference names, kind None for the bare "2.3" of "Worksheets 2.1 - 2.3"."""
        t = (t or "").strip().lstrip("(").rstrip(".,;:)")
        m = _LABEL.match(t)
        if m:
            return m.group(1).lower(), m.group(2).upper()
        if re.fullmatch(r"\d{1,3}\.\d{1,3}", t):
            return None, t
        return None

    def bad(e, why):
        problems.append(f"p. {e['page']}: '{(e['text'] or '')[:40]}' {why}")

    for e in placed:
        t, tgt, src = e.get("meaning") or e.get("text") or "", e["target"], e["page"]
        key = _norm_words(t)
        if not isinstance(tgt, int):
            kinds["web"] = kinds.get("web", 0) + 1
            if not _WEB_OK.match(str(tgt)) or str(tgt).endswith(("-", ".")):
                bad(e, f"links to an incomplete address ({tgt})")
            continue
        if not 1 <= tgt <= len(pages):
            bad(e, f"opens page {tgt}, outside the book")
            continue
        tl = top[tgt - 1]
        if e.get("kind") == "note":
            # a note and its reference, paired when built (a number with its note, a phrase with the place
            # in the text a "GO TO NOTE REFERENCE IN TEXT" goes back to)
            kinds["note"] = kinds.get("note", 0) + 1
            if tgt == src:
                bad(e, "points at its own page")
        elif src in idx and numeric(t.replace(",", "")):
            kinds["index"] = kinds.get("index", 0) + 1
            n_ = int(t.strip(".,"))
            # the screen labelled with that printed page, or one or two after it when the page runs on and
            # the entry's words are there (the index link goes to them: "Taylor, Breonna, 10")
            if not any(_label_has(labels[k], n_) for k in (tgt - 1, tgt - 2, tgt - 3) if 0 <= k < len(labels)):
                bad(e, f"opens p. {tgt} (labelled {labels[tgt - 1]}), not printed page {t.strip('.,')}")
        elif (numeric(t) and src not in hubs) or src in notes_pages or tgt in notes_pages:
            kinds["note"] = kinds.get("note", 0) + 1
            if tgt == src:
                bad(e, "points at its own page")
        elif labelled(t) and (labelled(t)[0] or any((None, labelled(t)[1]) in v for v in cap_at.values())):
            kinds["figure/table"] = kinds.get("figure/table", 0) + 1
            kind, num = labelled(t)
            have = cap_at.get(tgt, set())
            if (kind, num) not in have and (kind, num.replace(".", "")) not in have:
                bad(e, f"opens p. {tgt}, which doesn't show {(kind or '').title()} {num}".replace("  ", " "))
        elif src in hubs:
            kinds["contents"] = kinds.get("contents", 0) + 1
            mm = re.match(r"\s*chapters?\s+(\d{1,3})\b", t, re.I)
            ok = (
                (mm and len(key.split()) <= 3 and toc_chapter.get(int(mm.group(1))) == tgt)
                or (mm and any(ln == f"chapter {mm.group(1)}" for ln in tl))
                or any(
                    key and (key == ln or key in ln or (ln and ln in key and len(ln) > 3) or _close(key, ln))
                    for ln in tl
                )
                or _matter_score(key, lines[tgt - 1], lines[0] if lines else []) > 0
                or (key == "cover" and tgt == 1)
                or _heading_run(key, tops[tgt - 1])
                or (len(key.split()) >= 7 and key in whole[tgt - 1])
                # a name of four words or more the page prints without its article ("The National Society
                # of Garden Design" / "...by the National Society of Garden Design,")
                or (len(key.split()) >= 4 and re.sub(r"^(?:the|a|an) ", "", key) in whole[tgt - 1])
                or (key in _FRONT and tgt < first_chapter and len(lines[tgt - 1]) <= 20)
                # a section heading set mid-page ("FEARS/WORRIES" under the previous section's text)
                or any(ln and len(ln.split()) <= 4 and (ln == key or _close(key, ln)) for ln in lines[tgt - 1])
            )
            if not ok:
                bad(e, f"opens p. {tgt}, which doesn't show that title")
        elif tgt in hubs:
            kinds["back to contents"] = kinds.get("back to contents", 0) + 1
        elif _chapter_number(t) is not None or re.match(r"\s*chapters?\s+\d{1,3}\b", t, re.I):
            kinds["chapter"] = kinds.get("chapter", 0) + 1
            mm = re.match(r"\s*chapters?\s+(\d{1,3})\b", t, re.I)
            n = int(mm.group(1)) if mm else _chapter_number(t)
            if n is not None and toc_chapter.get(n) == tgt:
                pass
            elif n is not None and not any(
                ln in (f"chapter {n}", str(n))
                or ln.startswith(f"chapter {n} ")
                # an opener that spells its number ("two quiet rooms")
                or (ln.split() and len(ln.split()) <= 6 and _NUMBER_WORDS.get(ln.split()[0]) == n)
                for ln in tl
            ):
                bad(e, f"opens p. {tgt}, which doesn't start chapter {n}")
        elif len(key.split()) <= 2 and _notes_page(lines[tgt - 1]):
            kinds["note"] = kinds.get("note", 0) + 1  # a word carrying a note mark opens its note
            if tgt == src:
                bad(e, "points at its own page")
        elif (tgt, src) in back_pairs:
            kinds["note"] = kinds.get("note", 0) + 1  # a note reference and its note, which links back
        else:
            kinds["other"] = kinds.get("other", 0) + 1
            # (or a heading linking back to its shorter contents entry: "THANK YOU FOR READING" / "Thank You")
            if (
                key
                and not any(
                    key in ln or _close(key, ln) or (len(ln.split()) >= 2 and key.startswith(ln + " "))
                    for ln in lines[tgt - 1]
                )
                and not _heading_run(key, tops[tgt - 1])
            ):
                bad(e, f"opens p. {tgt}, which doesn't contain that text")
    return {"checked": len(placed), "kinds": kinds, "problems": problems}
