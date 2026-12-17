#!/usr/bin/env python3
"""Mechanical checks for a three-level book summary (summary-framework 3.2; QUALITY_CONTROL.md part B).

Usage:  python3 -I check_summary.py "<Summary>.md" "<Source text>.md" [--source <permanent PDF/EPUB>]
                                    [--analysis analysis.md] [--json out.json]
Exit:   0 = no FAIL, 1 = at least one FAIL, 2 = usage error.

Checks form, transcription and compression, not meaning: front matter; the three levels and their lengths;
chapter coverage in Level 3; the closing argument; citations (valid, inside their chapter); quotations
(verbatim and on the cited page); quoted share; unquoted near-verbatim copying from the book; numbers
against their cited pages; repetition across levels; proportion; the index; process words; figures;
overall compression. WARN lines are for the validator to review.

This is the tested copy; a summary framework's own tools may run it from here.
Standard library only; no book content.
"""

import hashlib
import json
import re
import sys
import unicodedata

LEVELS = [
    ("level1", re.compile(r"^level\s*1\b", re.I), "Level 1: Quick Refresher"),
    ("level2", re.compile(r"^level\s*2\b", re.I), "Level 2: Conceptual Overview"),
    ("level3", re.compile(r"^level\s*3\b", re.I), "Level 3: Chapter-by-Chapter Reference"),
    ("index", re.compile(r"^index\b", re.I), "Index of Concepts and Methods"),
]
BANDS = {
    "level1": (300, 600, 250, 700, 1000),
    "level2": (1500, 2500, 1300, 2800, 4000),
}  # target lo/hi, warn lo/hi, fail hi
MUST = re.compile(
    r"^(introduction|preface|prologue|part\b|chapter\b|conclusion|epilogue|afterword|appendix|"
    r"\d+[\s.:]|[ivxlc]+[.:]\s)",
    re.I,
)
BACK = re.compile(
    r"^(front matter|praise|contents|table of contents|acknowledg|notes|endnotes|references|bibliography|"
    r"index|about the author|also by|copyright|dedication|contact|further reading|permissions|credits|"
    r"title page|cover|epigraph|other books|reading group|discussion questions|glossary|transcription notes)",
    re.I,
)
REQ = [
    "doc_type",
    "format",
    "title",
    "author",
    "processed",
    "book_id",
    "source_file",
    "source_sha256",
    "source_text_sha256",
    "location_scheme",
    "summary_policy",
    "topics",
    "genre",
    "extraction_status",
    "validation_status",
    "validation_rounds",
    "accepted_issues",
]
METADATA = ["published", "edition", "category", "read"]
ENUMS = {
    "doc_type": {"book_summary"},
    "format": {"three-level"},
    "location_scheme": {"printed_page", "paragraph"},
    "extraction_status": {"verified", "verified_with_issues", "unverified"},
    "validation_status": {"production", "provisional", "incomplete"},
}
CITE = re.compile(
    r"\b(pp?)\.\s?((?:[0-9]+|[ivxlcdm]+)(?:\s?[-–]\s?(?:[0-9]+|[ivxlcdm]+))?"
    r"(?:,\s?(?:[0-9]+|[ivxlcdm]+)(?:\s?[-–]\s?(?:[0-9]+|[ivxlcdm]+))?)*)"
)
PCITE = re.compile(r"¶\s?(\d+)\.(\d+)(?:\s?[-–]\s?(?:(\d+)\.)?(\d+))?")
PDFCITE = re.compile(r"\bPDF (\d+)\b")
CHREF = re.compile(r"\(Chs?\.\s?(\d+)(?:\s?[-–,]\s?(\d+))*")
QUOTE = re.compile(r"“([^”\n]+)”|(?<![\w=])\"([^\"\n]+)\"")
STOP = set(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "that",
        "this",
        "from",
        "by",
        "as",
        "at",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "it",
        "its",
        "their",
        "his",
        "her",
        "they",
        "them",
        "he",
        "she",
        "you",
        "your",
        "our",
        "we",
        "not",
        "but",
        "if",
        "then",
        "than",
        "so",
        "such",
        "can",
        "may",
        "into",
        "about",
        "more",
        "most",
        "how",
        "what",
        "why",
        "when",
        "which",
        "who",
        "whom",
        "each",
        "every",
        "all",
        "any",
    ]
)
COPY_N = 12  # words in a shingle for the copying check
COPY_WARN, COPY_FAIL = 15, 30
DUP_N = 8  # words in a shingle for the cross-level repetition check


def parse_value(v):
    v = v.strip()
    if v.startswith('"'):
        end = v.find('"', 1)
        return v[1:end] if end > 0 else v[1:]
    if v.startswith("["):
        end = v.find("]")
        return [x.strip().strip('"') for x in (v[1:end] if end > 0 else v[1:]).split(",") if x.strip()]
    return re.split(r"\s+#", v)[0].strip()


def front_matter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None, text, 0
    fm = {}
    for line in m.group(1).splitlines():
        km = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if km:
            fm[km.group(1)] = parse_value(km.group(2))
    return fm, text[m.end() :], m.end()


def blank_code(text):
    text = re.sub(r"(?ms)^```.*?^```", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    return re.sub(r"`[^`\n]*`", lambda m: " " * len(m.group(0)), text)


# Letters and digits of any script, as bookcap.util.word_chars and words count them (this file runs on its
# own, standard library only, so the rule is repeated here).
def norm(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s).lower())


def toks(s):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", s).lower())


def numnorm(s):
    s = re.sub(r"(?<=\d),(?=\d{3})", "", s.lower())
    return re.sub(r"\s+", " ", s)


def key_contains(a, b):
    """True when key b sits inside key a on word boundaries ("chapter 3" in "chapter 3 the gap", not "chapter i" in "chapter ii")."""
    return len(b) > 8 and re.search(r"(?:^|\s)" + re.escape(b) + r"(?:$|\s)", a) is not None


def key_of(title):
    t = re.sub(r"[*_]", "", title).strip()
    m = re.match(r"^(chapter|part)\s+([\w]+)", t, re.I)
    if m:
        return f"{m.group(1).lower()} {m.group(2).lower()}"
    return norm(t)


def words_of(text):
    return len(re.findall(r"\S+", re.sub(r"(?m)^#+ .*$|^\|.*$", "", text)))


def expand_pages(spec):
    out = []
    for part in re.split(r",\s?", spec):
        m = re.match(r"^([0-9]+|[ivxlcdm]+)(?:\s?[-–]\s?([0-9]+|[ivxlcdm]+))?$", part.strip())
        if not m:
            continue
        a, b = m.group(1), m.group(2)
        if a.isdigit() and (b is None or b.isdigit()):
            lo, hi = int(a), int(b) if b else int(a)
            if hi < lo and b and len(b) < len(a):  # "141-2" style
                hi = int(a[: len(a) - len(b)] + b)
            out += [str(x) for x in range(lo, min(hi, lo + 60) + 1)]
        else:
            out += [a] + ([b] if b else [])
    return out


def load_fulltext(path):
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    fm, body, _ = front_matter(raw)
    fm = fm or {}
    code_free = blank_code(body)
    marks, alias = [], {}
    for m in re.finditer(r"⟦([^⟧]*)⟧", code_free):
        s = m.group(1).strip()
        mp = re.match(r"^(?:PDF (\d+))?(?:\s*·\s*)?p\. ([0-9]+|[ivxlcdm]+)$", s)
        mpdf = re.match(r"^PDF (\d+)$", s)
        mq = re.match(r"^¶\s*(\d+)\.(\d+)$", s)
        if mp:
            marks.append((m.start(), mp.group(2)))
            if mp.group(1):
                alias[f"PDF {mp.group(1)}"] = mp.group(2)
        elif mpdf:
            marks.append((m.start(), f"PDF {mpdf.group(1)}"))
        elif mq:
            marks.append((m.start(), f"{mq.group(1)}.{mq.group(2)}"))
    loc_text, loc_raw, order = {}, {}, []
    for i, (pos, lab) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(body)
        seg = re.sub(r"⟦[^⟧]*⟧", " ", body[pos:end])
        loc_text[lab] = norm(seg)
        loc_raw[lab] = numnorm(seg)
        order.append(lab)
    heads = [(m.start(), m.group(1).strip()) for m in re.finditer(r"(?m)^## (.+)$", code_free)]
    divs = []
    for i, (pos, title) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(body)
        prev = [lab for p, lab in marks if p <= pos]
        inside = [lab for p, lab in marks if pos < p < end]
        labs = ([prev[-1]] if prev else []) + inside
        seg = body[pos:end].split("\n", 1)[-1]
        words = len(re.findall(r"\S+", re.sub(r"⟦[^⟧]*⟧|\{[^}]*\}", " ", seg)))
        divs.append(
            {
                "title": title,
                "key": key_of(title),
                "locs": labs,
                "words": words,
                "figures": len(re.findall(r"\{Figure|⟦issue: figure", seg)),
            }
        )
    plain = re.sub(r"⟦[^⟧]*⟧|\{[^}]*\}", " ", body.split("\n## Transcription notes")[0])
    whole = norm(plain)
    src_toks = toks(plain)
    shingles = {hash(" ".join(src_toks[i : i + COPY_N])) for i in range(max(0, len(src_toks) - COPY_N + 1))}
    sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return {
        "fm": fm,
        "loc_text": loc_text,
        "loc_raw": loc_raw,
        "order": order,
        "divs": divs,
        "whole": whole,
        "words": len(src_toks),
        "sha": sha,
        "alias": alias,
        "shingles": shingles,
    }


def neighbours(ft, labs):
    out, order = set(), ft["order"]
    idx = {lab: i for i, lab in enumerate(order)}
    for lab in labs:
        if lab in idx:
            i = idx[lab]
            out.update(order[max(0, i - 1) : i + 2])
    return out


def cites_in(text):
    labs = []
    for m in CITE.finditer(text):
        labs += expand_pages(m.group(2))
    for m in PDFCITE.finditer(text):
        labs.append(f"PDF {m.group(1)}")
    for m in PCITE.finditer(text):
        c, n, c2, n2 = m.group(1), int(m.group(2)), m.group(3) or m.group(1), m.group(4)
        if n2 and c2 == c:
            labs += [f"{c}.{x}" for x in range(n, int(n2) + 1)]
        else:
            labs.append(f"{c}.{n}")
            if n2:
                labs.append(f"{c2}.{n2}")
    return labs


def blocks_of(text, with_meta=False):
    """Paragraphs and list items (with their continuation lines), skipping headings and tables."""
    out, cur, meta = [], [], None
    for line in text.split("\n"):
        s = line.strip()
        starts_item = bool(re.match(r"^(?:[-*+]|\d+\.)\s", s))
        if not s or s.startswith("#") or s.startswith("|"):
            if cur:
                out.append((" ".join(cur), *meta))
                cur = []
            continue
        if starts_item and cur:
            out.append((" ".join(cur), *meta))
            cur = []
        if not cur:
            meta = (starts_item, starts_item and line[:1] in (" ", "\t"))
        cur.append(s)
    if cur:
        out.append((" ".join(cur), *meta))
    return out if with_meta else [b for b, _, _ in out]


def near_cites(b, pos_start, pos_end, alias=None):
    ms = [(m.start(), m.end(), m.group(0)) for rx in (CITE, PCITE, PDFCITE) for m in rx.finditer(b)]
    before = [x for x in ms if x[1] <= pos_start]
    after = [x for x in ms if x[0] >= pos_end]
    chosen = ([max(before)] if before else []) + ([min(after)] if after else [])
    labs = []
    for _, _, g in chosen:
        labs += cites_in(g)
    return [(alias or {}).get(ln, ln) for ln in labs]


def on_cited_page(ft, n, labs):
    order, lt = ft["order"], ft["loc_text"]
    idx = {lab: i for i, lab in enumerate(order)}
    cited = set(labs)
    for lab in labs:
        if lab not in idx:
            continue
        i = idx[lab]
        cur = lt.get(lab, "")
        if n in cur:
            return True
        prev = lt.get(order[i - 1], "") if i > 0 else ""
        nxt = lt.get(order[i + 1], "") if i + 1 < len(order) else ""
        if n in prev + cur and (n not in prev or (i > 0 and order[i - 1] in cited)):
            return True
        if n in cur + nxt and (n not in nxt or (i + 1 < len(order) and order[i + 1] in cited)):
            return True
    return False


def unquoted(text):
    return QUOTE.sub(" ¤ ", text)


def shingles(text, n):
    t = toks(unquoted(text))
    return {" ".join(t[i : i + n]) for i in range(max(0, len(t) - n + 1))}


def copied_runs(text, ft):
    """Runs of unquoted words that reproduce the book verbatim, as (length, sample)."""
    runs = []
    for b in blocks_of(text):
        for piece in re.split(r"¤", unquoted(b)):
            t = toks(piece)
            hit = [hash(" ".join(t[i : i + COPY_N])) in ft["shingles"] for i in range(max(0, len(t) - COPY_N + 1))]
            i = 0
            while i < len(hit):
                if hit[i]:
                    j = i
                    while j + 1 < len(hit) and hit[j + 1]:
                        j += 1
                    runs.append((j - i + COPY_N, " ".join(t[i : i + min(16, j - i + COPY_N)])))
                    i = j + 1
                else:
                    i += 1
    return runs


def main(argv):  # noqa: C901
    if len(argv) < 3:
        print(__doc__)
        return 2
    spath, fpath = argv[1], argv[2]

    def opt(k):
        return argv[argv.index(k) + 1] if k in argv else None

    ft = load_fulltext(fpath)
    with open(spath, encoding="utf-8") as fh:
        raw = fh.read()
    fm, body, _ = front_matter(raw)
    fails, warns, info = [], [], {}

    def cites(t):
        return [ft["alias"].get(ln, ln) for ln in cites_in(t)]

    # S1 front matter
    if fm is None:
        fails.append("S1 front matter: none (--- … --- block missing)")
        fm = {}
    for k in REQ:
        if k not in fm or fm[k] in ("", []):
            fails.append(f"S1 front matter: missing '{k}'")
    for k in METADATA:
        if not fm.get(k):
            warns.append(f"S1 front matter: '{k}' is empty (library metadata; never invent it)")
    for k, allowed in ENUMS.items():
        if fm.get(k) and fm[k] not in allowed:
            fails.append(f"S1 front matter: {k} = '{fm[k]}' (allowed: {', '.join(sorted(allowed))})")
    if fm.get("source_text_sha256"):
        given = fm["source_text_sha256"].rstrip("…").rstrip(".")
        if not ft["sha"].startswith(given):
            fails.append(
                f"S1 front matter: source_text_sha256 {given[:12]}… doesn't match the source text ({ft['sha'][:12]}…)"
            )
    src = opt("--source")
    if src and fm.get("source_sha256"):
        with open(src, "rb") as fh:
            h = hashlib.sha256(fh.read()).hexdigest()
        if not h.startswith(fm["source_sha256"].rstrip("…")):
            fails.append(f"S1 front matter: source_sha256 doesn't match the permanent source file ({h[:12]}…)")

    # levels
    text = blank_code(body)
    h2 = [(m.start(), m.group(1).strip()) for m in re.finditer(r"(?m)^## (.+)$", text)]
    secs = {}
    order_seen = []
    for i, (pos, title) in enumerate(h2):
        end = h2[i + 1][0] if i + 1 < len(h2) else len(text)
        for key, rx, _ in LEVELS:
            if rx.match(re.sub(r"[*_]", "", title)):
                secs[key] = {"title": title, "text": text[pos:end].split("\n", 1)[-1], "start": pos}
                order_seen.append(key)
    for key, _, name in LEVELS:
        if key not in secs:
            fails.append(f"S2 levels: '## {name}' missing")
    if [k for k in order_seen if k in secs] != [k for k, _, _ in LEVELS if k in secs]:
        fails.append("S2 levels: sections are out of order (Level 1, Level 2, Level 3, Index)")
    stray = [t for _, t in h2 if not any(rx.match(re.sub(r"[*_]", "", t)) for _, rx, _ in LEVELS)]
    if stray:
        fails.append(f"S2 levels: other `##` sections not allowed (use `###` inside a level): {', '.join(stray[:5])}")
    lw = {k: words_of(v["text"]) for k, v in secs.items()}
    info["words_by_level"] = lw
    words_total = sum(v for k, v in lw.items() if k != "index") or words_of(text)
    for k, (lo, hi, wlo, whi, fhi) in BANDS.items():
        if k in lw:
            if lw[k] > fhi:
                fails.append(
                    f"S2 length: {k} has {lw[k]:,} words (target {lo:,}-{hi:,}; over {fhi:,} it no longer does its job)"
                )
            elif lw[k] < wlo or lw[k] > whi:
                warns.append(f"S2 length: {k} has {lw[k]:,} words (target {lo:,}-{hi:,})")
    l1 = secs.get("level1", {}).get("text", "").lower()
    fiction = str(fm.get("form", "")).lower() == "fiction"
    info["form"] = "fiction" if fiction else "nonfiction"
    for label in ("premise", "themes") if fiction else ("thesis", "takeaway"):
        if l1 and label not in l1:
            warns.append(f"S2 level 1: no '{label}' element (template B3)")
    l2 = secs.get("level2", {}).get("text", "")
    if l2:
        subs = re.findall(r"(?m)^### (.+)$", l2)
        if len(subs) < 3:
            warns.append(f"S2 level 2: {len(subs)} `###` sub-heading(s); the template has six")
        bullets = sum(len(b.split()) for b, is_item, _ in blocks_of(l2, True) if is_item)
        if lw.get("level2") and bullets > 0.4 * lw["level2"]:
            warns.append(
                f"S2 level 2: {100 * bullets // lw['level2']}% of its words are list items; it should read as explanation"
            )

    # Level 3 chapter sections
    l3 = secs.get("level3", {}).get("text", "")
    h3 = [(m.start(), m.group(1).strip()) for m in re.finditer(r"(?m)^### (.+)$", l3)]
    chapters, closing = [], None
    for i, (pos, title) in enumerate(h3):
        end = h3[i + 1][0] if i + 1 < len(h3) else len(l3)
        sec = {"title": title, "key": key_of(title), "text": l3[pos:end]}
        if title.lower().startswith("the ending" if fiction else "closing argument"):
            closing = sec
        else:
            chapters.append(sec)

    # S3 chapter coverage
    matched = []
    for d in ft["divs"]:
        t = re.sub(r"[*_]", "", d["title"])
        hit = next((s for s in chapters if s["key"] == d["key"]), None) or next(
            (s for s in chapters if key_contains(d["key"], s["key"]) or key_contains(s["key"], d["key"])), None
        )
        if hit:
            matched.append((d, hit))
        elif BACK.match(t):
            if d["words"] >= 300 and not re.match(
                r"^(front matter|praise|contents|acknowledg|notes|endnotes|references|bibliography|index|transcription)",
                t,
                re.I,
            ):
                warns.append(
                    f"S3 chapters: '{d['title']}' ({d['words']} words) not summarized — confirm it has no substance"
                )
        elif MUST.match(t) or d["words"] >= 300:
            fails.append(f"S3 chapters: no Level 3 section for '## {d['title']}' ({d['words']} words)")
    info["chapters_matched"] = len(matched)
    chapter_nums = {int(m.group(1)) for s in chapters for m in [re.match(r"^chapter\s+(\d+)", s["title"], re.I)] if m}

    # S4 closing argument and chapter sections
    if l3 and not closing:
        fails.append(
            "S4 closing argument: '### The ending' missing from Level 3 (fiction variant)"
            if fiction
            else "S4 closing argument: '### Closing argument' missing from Level 3"
        )
    elif closing:
        steps = re.findall(r"(?m)^\s*\d+\.\s", closing["text"])
        if len(steps) < 3:
            warns.append(
                f"S4 closing argument: {len(steps)} numbered step(s); reconstruct it as an argument (template B5)"
            )
    for s in chapters:
        if s["key"].startswith("part "):
            continue
        low = s["text"].lower()
        if fiction and "**events.**" not in low and "**argument.**" not in low:
            warns.append(
                f"S4 chapter section: '{s['title'][:60]}' has no **Events.** paragraph (or **Argument.** for apparatus)"
            )
        elif not fiction and "**argument.**" not in low:
            warns.append(f"S4 chapter section: '{s['title'][:60]}' has no **Argument.** paragraph")
    long_no_q = (
        []
        if fiction
        else [
            s["title"][:40] for d, s in matched if d["words"] > 3000 and "**qualifications.**" not in s["text"].lower()
        ]
    )
    if long_no_q:
        warns.append(
            f"S4 qualifications: {len(long_no_q)} long chapter(s) without a **Qualifications.** paragraph "
            f"(check the book has none): {', '.join(long_no_q[:6])}"
        )

    # S5 citations
    all_labs = cites(text)
    bad = sorted({ln for ln in all_labs if ln not in ft["loc_text"]}, key=lambda x: (len(x), x))
    if bad:
        fails.append(f"S5 citations: {len(bad)} location(s) not in the book: {', '.join(bad[:15])}")
    info["citations"] = len(all_labs)
    for d, s in matched:
        locs = set(d["locs"])
        outside = [ln for ln in cites(s["text"]) if ln in ft["loc_text"] and ln not in locs]
        if outside:
            warns.append(
                f"S5 citations: '{s['title'][:50]}' cites {len(outside)} location(s) outside its chapter "
                f"(e.g. {', '.join(sorted(set(outside))[:5])}) — check they are cross-references"
            )
    bad_ch = sorted(
        {int(n) for m in CHREF.finditer(text) for n in m.groups() if n and chapter_nums and int(n) not in chapter_nums}
    )
    if bad_ch:
        fails.append(f"S5 citations: chapter reference(s) to chapters that don't exist: {bad_ch}")

    # S6 uncited statements (Level 2 paragraphs; Level 3 blocks)
    unc2 = [b[:90] for b in blocks_of(l2) if len(b.split()) >= 25 and not cites_in(b) and not CHREF.search(b)]
    if unc2:
        warns.append(
            f"S6 uncited: {len(unc2)} Level 2 paragraph(s) of 25+ words without a page or chapter reference, e.g. «{unc2[0]}»"
        )
    unc3 = []
    for s in chapters + ([closing] if closing else []):
        parts = re.split(r"(?m)^(####\s.*)$", s["text"])
        inherited = False
        for chunk in parts:
            if chunk.startswith("####"):
                inherited = bool(cites_in(chunk))
                continue
            lead_cited = parent_cited = False
            for b, is_item, indented in blocks_of(chunk, with_meta=True):
                has = bool(cites_in(b))
                inherit = inherited or (is_item and lead_cited) or (indented and parent_cited)
                if not is_item:
                    lead_cited = has and b.rstrip().endswith(":")
                elif not indented:
                    parent_cited = has
                if len(b.split()) < 12 or has or inherit:
                    continue
                unc3.append(f"{s['title'][:30]}: {b[:80]}")
    if unc3:
        warns.append(
            f"S6 uncited: {len(unc3)} Level 3 paragraph(s)/bullet(s) of 12+ words without a citation, e.g. «{unc3[0]}»"
        )

    # S7-S8 quotations and quoted share
    body_no_index = text.replace(secs.get("index", {}).get("text", "\x00"), "")
    quoted_words, not_found, off_page, one_word = 0, [], [], []
    for b in blocks_of(body_no_index):
        for m in QUOTE.finditer(b):
            q = m.group(1) or m.group(2)
            quoted_words += len(q.split())
            pieces = [p for p in re.split(r"…|\.\.\.|\[[^\]]*\]", q) if norm(p)]
            after = near_cites(b, m.start(), m.end(), ft["alias"])
            for p in pieces:
                n = norm(p)
                nw = len(p.split())
                if n not in ft["whole"]:
                    (not_found if nw >= 2 else one_word).append(p.strip()[:70])
                    continue
                if after and not on_cited_page(ft, n, after):
                    (off_page if nw >= 2 else one_word).append(f"{p.strip()[:60]} (cited {', '.join(after[:3])})")
    if not_found:
        fails.append(
            f"S7 quotations: {len(not_found)} not found word for word in the book: " + "; ".join(not_found[:8])
        )
    if off_page:
        fails.append(
            f"S7 quotations: {len(off_page)} not on the cited page (or across its page break): "
            + "; ".join(off_page[:8])
        )
    if one_word:
        warns.append(f"S7 quotations: {len(one_word)} one-word quotation(s) not verified: " + "; ".join(one_word[:8]))
    share = 100.0 * quoted_words / max(words_total, 1)
    info["quoted_share_pct"] = round(share, 1)
    if share > 10:
        fails.append(f"S8 quoted share: {share:.1f}% of words (limit 10%; target ≤5%)")
    elif share > 5:
        warns.append(f"S8 quoted share: {share:.1f}% of words (target ≤5%; give the reason in the log)")

    # S9 near-verbatim reproduction outside quotation marks
    runs = copied_runs(body_no_index, ft)
    copied = sum(n for n, _ in runs)
    info["copied_unquoted_words"] = copied
    long_runs = [f"{n} words: «{s}…»" for n, s in sorted(runs, reverse=True) if n >= COPY_WARN]
    if any(n >= COPY_FAIL for n, _ in runs):
        fails.append(
            f"S9 copying: {sum(n >= COPY_FAIL for n, _ in runs)} unquoted passage(s) of {COPY_FAIL}+ words "
            f"reproduce the book verbatim: " + " | ".join(long_runs[:4])
        )
    elif long_runs:
        warns.append(
            f"S9 copying: {len(long_runs)} unquoted run(s) of {COPY_WARN}+ words match the book verbatim "
            f"(paraphrase, or quote and cite): " + " | ".join(long_runs[:4])
        )
    if copied > 0.03 * max(words_total, 1):
        warns.append(
            f"S9 copying: {copied:,} unquoted words ({100 * copied / max(words_total, 1):.1f}%) sit in {COPY_N}-word runs copied from the book"
        )

    # S10 numbers against cited pages
    num_issues = []
    for b in blocks_of(body_no_index):
        labs_b = cites(b)
        if not labs_b:
            continue
        spans = [m.span() for rx in (CITE, PCITE, PDFCITE, CHREF) for m in rx.finditer(b)]
        for m in re.finditer(r"(?<![\w.])\$?\d[\d,]*(?:\.\d+)?%?", b):
            if any(a <= m.start() < z for a, z in spans):
                continue
            pre = b[max(0, m.start() - 9) : m.start()].lower()
            if re.search(r"(chapter|ch\.?|part|step|question|no\.|level)\s*$", pre) or (
                m.start() == 0 and re.match(r"^\d+\.\s", b[:4])
            ):
                continue
            tok = m.group(0).rstrip(",.")
            num = numnorm(tok).strip("$%")
            if len(num.replace(".", "")) < 2 and not tok.endswith("%"):
                continue
            near = neighbours(ft, near_cites(b, m.start(), m.end(), ft["alias"]) or labs_b)
            if not any(re.search(rf"(?<!\d){re.escape(num)}(?!\d)", ft["loc_raw"].get(x, "")) for x in near):
                num_issues.append(f"{tok} in «{b[max(0, m.start() - 40) : m.end() + 30]}»")
    if num_issues:
        warns.append(
            f"S10 numbers: {len(num_issues)} number(s) not found on the cited pages (±1); check each: "
            + " | ".join(num_issues[:6])
        )
    info["numbers_unverified"] = num_issues

    # S11 repetition across levels
    sh = {k: shingles(secs[k]["text"], DUP_N) for k in ("level1", "level2", "level3") if k in secs}
    if len(sh) == 3:
        d1 = len(sh["level1"] & (sh["level2"] | sh["level3"])) / max(len(sh["level1"]), 1)
        d2 = len(sh["level2"] & sh["level3"]) / max(len(sh["level2"]), 1)
        info["repeated_8gram_share"] = {"level1_in_2_or_3": round(d1, 3), "level2_in_3": round(d2, 3)}
        if d1 > 0.10:
            warns.append(
                f"S11 repetition: {100 * d1:.0f}% of Level 1's 8-word phrases recur verbatim in Levels 2-3 (rephrase; add depth, don't repeat)"
            )
        if d2 > 0.10:
            warns.append(f"S11 repetition: {100 * d2:.0f}% of Level 2's 8-word phrases recur verbatim in Level 3")
    seen, rep = {}, 0
    for s in chapters:
        for g in shingles(s["text"], 10):
            if g in seen and seen[g] != s["key"]:
                rep += 1
            seen.setdefault(g, s["key"])
    if rep > 0.02 * max(lw.get("level3", 0), 1):
        warns.append(f"S11 repetition: {rep} 10-word phrase(s) repeated between Level 3 chapter sections")

    # S12 proportion (Level 3 only)
    if matched:
        sw = {id(s): words_of(s["text"]) for _, s in matched}
        tot_s, tot_b = sum(sw.values()), sum(d["words"] for d, _ in matched)
        rows = []
        for d, s in matched:
            rs, rb = sw[id(s)] / max(tot_s, 1), d["words"] / max(tot_b, 1)
            ratio = rs / rb if rb else 0
            rows.append(f"{s['title'][:40]}: {100 * rs:.1f}% vs book {100 * rb:.1f}% (×{ratio:.2f})")
            if rb > 0.02 and (ratio < 0.5 or ratio > 2.0):
                warns.append(
                    f"S12 proportion: {s['title'][:50]} gets ×{ratio:.2f} its share of the book (record why if right)"
                )
        info["proportion"] = rows

    # S13 index
    idx_sec = secs.get("index")
    if idx_sec:
        terms = [
            r.split("|")[1].strip()
            for r in idx_sec["text"].split("\n")
            if r.startswith("|") and not re.match(r"^\|\s*(term|-)", r.lower())
        ]
        bold = {norm(x) for x in re.findall(r"\*\*([^*\n]+?)\*\*", body_no_index)}
        missing = [
            t
            for t in terms
            if norm(t) and not any(norm(t) == x or (len(x) > 3 and (norm(t) in x or x in norm(t))) for x in bold)
        ]
        if missing:
            warns.append(f"S13 index: {len(missing)} term(s) not bold anywhere in the body: {', '.join(missing[:10])}")
        if len(terms) < 3:
            warns.append(f"S13 index: only {len(terms)} term(s)")
        info["index_terms"] = len(terms)

    # S14 process words
    hard = re.findall(
        r"⟦|\b(?:this summary|the summary (?:was|is based)|chapter analysis|content inventory|summary policy|"
        r"preference profile|summary-framework|the reader's highlights|reader preferences|source text file)\b",
        body,
        re.I,
    )
    if hard:
        fails.append(f"S14 process words in the body: {', '.join(sorted(set(h.lower() for h in hard)))}")
    soft = re.findall(
        r"\b(?:transcri\w*|inventory|highlight\w*|validat\w*|preference\w*|personaliz\w*|prompt\w*|LLM|Claude|benchmark\w*)\b",
        body,
    )
    if soft:
        warns.append(
            f"S14 possible process words (fine if they are the book's own subject): {', '.join(sorted(set(w.lower() for w in soft)))}"
        )

    # S15 figures
    fig_missing = [
        s["title"][:40]
        for d, s in matched
        if d["figures"]
        and not re.search(
            r"\b(figure|diagram|chart|table|graph|illustrat|matrix|model|grid|drawing|map)\w*", s["text"], re.I
        )
    ]
    if fig_missing:
        warns.append(
            f"S15 figures: chapter(s) with figures in the book whose section never mentions one: {', '.join(fig_missing[:8])}"
        )
    info["figures_in_book"] = sum(d["figures"] for d in ft["divs"])

    # S16 compression
    basis = sum(d["words"] for d, _ in matched) or ft["words"]
    pct = 100.0 * words_total / max(basis, 1)
    info["words"], info["pct_of_book"], info["summarized_book_words"] = words_total, round(pct, 1), basis
    if basis >= 5000 and pct > 20:
        warns.append(
            f"S16 compression: {words_total:,} words = {pct:.1f}% of {basis:,} substantive source words "
            "(over 20%: editorial review required; compress redundant examples and avoid book-like paraphrase)"
        )
    elif basis >= 5000 and pct > 15:
        warns.append(
            f"S16 compression: {words_total:,} words = {pct:.1f}% of {basis:,} substantive source words "
            "(above the 8–15% target: tighten, or record why; about 15–18% is acceptable for a framework-dense practical book)"
        )
    elif pct < 5:
        warns.append(
            f"S16 compression: {words_total:,} words = {pct:.1f}% of the {basis:,} words summarized "
            "(under 5%: check nothing load-bearing is missing)"
        )

    # S17 analysis items (optional)
    ana = opt("--analysis")
    if ana:
        cur, thin = None, []
        by_key = {s["key"]: s for s in chapters}
        with open(ana, encoding="utf-8") as f:
            ana_text = f.read()
        for line in ana_text.split("\n"):
            h = re.match(r"^##+ (.+)$", line)
            if h:
                k = key_of(h.group(1))
                cur = by_key.get(k) or next(
                    (s for s in chapters if key_contains(s["key"], k) or key_contains(k, s["key"])), None
                )
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
            if len(cells) >= 4 and cells[1] in ("L", "S") and cur is not None:
                terms = sorted(
                    {w for w in re.findall(r"[A-Za-z][A-Za-z'-]{4,}", cells[3]) if w.lower() not in STOP},
                    key=len,
                    reverse=True,
                )[:4]
                low = cur["text"].lower()
                if terms and sum(t.lower() in low for t in terms) < (len(terms) + 1) // 2:
                    thin.append(f"{cells[0]} ({cells[1]}): {cells[3][:60]}")
        if thin:
            warns.append(
                f"S17 analysis: {len(thin)} L/S item(s) whose key words are mostly absent from their section: "
                + " | ".join(thin[:8])
            )
        info["analysis_unmatched"] = thin

    print(f"Summary check: {spath}")
    print(
        f"  words {words_total:,} ({info['pct_of_book']}% of the summarized book text) | by level {lw} | citations {info['citations']} | "
        f"quoted {info['quoted_share_pct']}% | copied unquoted {info['copied_unquoted_words']} | chapter sections matched {info['chapters_matched']}"
    )
    for r in info.get("proportion", []):
        print(f"    {r}")
    for f in fails:
        print(f"FAIL {f}")
    for w in warns:
        print(f"WARN {w}")
    print(f"Result: {len(fails)} FAIL, {len(warns)} WARN")
    if opt("--json"):
        with open(opt("--json"), "w", encoding="utf-8") as f:
            json.dump(
                {"summary": spath, "source_text": fpath, "fails": fails, "warns": warns, "info": info},
                f,
                indent=1,
                ensure_ascii=False,
            )
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
