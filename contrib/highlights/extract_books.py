"""Extract Apple Books highlights to per-book markdown, verbatim. Reads WORKING COPIES only.
Usage: python3 -I extract_books.py <AEAnnotation.sqlite> <BKLibrary.sqlite> <toc dir> <Book List.xlsx>
                                   <inventory.csv> <ibooks_inventory.json> <Book Summaries.md> <out dir> <report.json>"""

import collections
import datetime
import difflib
import json
import os
import re
import sqlite3
import sys
import unicodedata

if len(sys.argv) != 10:  # the usage above, not a traceback
    sys.exit("usage: python3 -I extract_books.py " + __doc__.split("extract_books.py", 1)[1].split("\n\n")[0].strip())

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library"))
import settings as S  # noqa: E402

from bookcap.util import words as util_words  # noqa: E402  (settings put the repository on sys.path)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import book_order  # noqa: E402
import extracted_date  # noqa: E402

DATA = str(S.HIGHLIGHTS_DATA)  # hand-approved fixes and lists: private, outside Git
import xml.etree.ElementTree as ET

try:
    import openpyxl
except ImportError:  # one line, not a traceback
    sys.exit(
        "extract_books.py reads the Book List spreadsheet with openpyxl, which is not installed: "
        ".venv/bin/pip install -r requirements-optional.txt"
    )

ANN, LIB, TOCDIR, XLSX, INV_CSV, INV_JSON, DOC_MD, OUT, REPORT = sys.argv[1:10]
EPOCH = 978307200
con = sqlite3.connect(f"file:{LIB}?mode=ro", uri=True)
con.execute(f"ATTACH 'file:{ANN}?mode=ro' AS a")


def write_note(name, text):
    """Write one built note into OUT, its `extracted:` date filled in (see extracted_date.py)."""
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
        fh.write(extracted_date.stamp(text, S.HIGHLIGHT_NOTES / name))


def q(s, *p):
    return con.execute(s, p).fetchall()


rep = {
    "normalized_whitespace": 0,
    "escaped_line_starts": 0,
    "multi_paragraph": 0,
    "cfi_unparsed": 0,
    "cfi_spine_mismatch": 0,
    "skipped_no_text": [],
    "files": [],
}


def day(x):
    return datetime.datetime.fromtimestamp(float(x) + EPOCH, datetime.UTC).strftime("%Y-%m-%d")


def y(s):
    return json.dumps(s, ensure_ascii=False) if s else ""


def tkey(t):
    return re.sub(r"\W+", " ", (t or "").replace(" ", " ")).strip().lower()


# ---------------- CFI ordering --------------------------------------------------------------
def cfi_key(cfi):
    """epubcfi(parent[,start,end]) -> list of ints: path steps of parent+start, then char offset."""
    m = re.match(r"^epubcfi\((.*)\)$", cfi or "")
    if not m:
        return None
    body = re.sub(r"\[[^\]]*\]", "", m.group(1))  # drop id assertions
    body = re.sub(r";[^,/:!]*", "", body)  # drop side-bias / parameters
    parts = body.split(",")
    path = parts[0] + (parts[1] if len(parts) > 1 else "")
    key = []
    for tok in re.findall(r"/\d+|:\d+|!", path):
        if tok[0] in "/:":
            key.append(int(tok[1:]))
    return key or None


# ---------------- text normalization (whitespace only) ---------------------------------------
# (2026-11-20) No-break spaces (U+00A0, U+202F, U+2007) become ordinary spaces, so a doubled
# pair collapses to one like any other run of spaces. Set to False to keep them as Apple saved them.
NBSP_TO_SPACE = True


def norm_text(s):
    orig = s
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    if NBSP_TO_SPACE:
        n = len(re.findall("[\u00a0\u202f\u2007]", s))
        if n:
            s = re.sub("[\u00a0\u202f\u2007]", " ", s)
            rep["nbsp_replaced"] = rep.get("nbsp_replaced", 0) + n
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.split("\n")]
    lines = [ln for ln in lines if ln]
    if len(lines) > 1:
        rep["multi_paragraph"] += 1
    out = []
    for ln in lines:
        if re.match(r"^(#|>|---)", ln):
            ln = "\\" + ln
            rep["escaped_line_starts"] += 1
        out.append(ln)
    res = "  \n".join(out)  # one highlight = one paragraph; inner breaks = hard line breaks
    if res.replace("  \n", "\n") != orig:
        rep["normalized_whitespace"] += 1
    return res


# ---------------- ledger --------------------------------------------------------------------
def short_key(t):
    t = unicodedata.normalize("NFKD", str(t or "")).replace("’", "'").lstrip("*").strip()
    t = re.split(r"\s+[Bb]y\s+", t)[0].split(":")[0]
    return " ".join(util_words(t, fold_accents=True))


def read_date(v):
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d")
    s = str(v or "").strip()
    m = re.match(r"^(\d\d)/(\d\d)/(\d\d)$", s)  # ledger text dates are yy/mm/dd
    return f"20{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else s


def have_read_rows(xlsx):
    """Have Read rows as dicts by header name (the Sheet gained Captured/Highlighted columns on 2026-12-09)."""
    ws = openpyxl.load_workbook(xlsx)["Have Read"]
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h or "").strip() for h in rows[0]]
    col = {k: head.index(k) for k in ("Read", "Category", "Title & Author")}
    return [
        {"read": r[col["Read"]], "category": r[col["Category"]], "title": r[col["Title & Author"]]}
        for r in rows[1:]
        if r and len(r) > col["Title & Author"] and r[col["Title & Author"]]
    ]


ledger = []
for r in have_read_rows(XLSX):
    ledger.append(
        {
            "title": str(r["title"]),
            "category": r["category"],
            "read": read_date(r["read"]),
            "key": short_key(r["title"]),
        }
    )
# other Book List tabs ("Title & Author" in column B): used only for naming when a book isn't on Have Read
other_titles = []
for ws in openpyxl.load_workbook(XLSX).worksheets:
    if ws.title == "Have Read":
        continue
    for r in ws.iter_rows(min_row=2, values_only=True):
        if len(r) > 1 and isinstance(r[1], str) and " by " in r[1]:
            other_titles.append({"title": r[1].strip(), "key": short_key(r[1])})
# No versions in titles (2026-11-18): drop edition labels such as ", 6th ed." / ", Third Edition"
ED = r"(?:\d+(?:st|nd|rd|th)|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|revised|updated|expanded|anniversary)"


def strip_version(t):
    return re.sub(rf",?\s*\(?\b{ED}(?:\s+(?:and|&)\s+{ED})*\s+(?:ed\.|edition)\)?", "", t, flags=re.I).strip(" ,")


def ledger_match(title):
    k = short_key(title)

    def sc(ln):
        if ln["key"] == k:
            return 3
        if ln["key"].startswith(k + " ") or k.startswith(ln["key"] + " "):
            return 2
        r = difflib.SequenceMatcher(None, ln["key"], k).ratio()
        return 1 + r if r >= 0.9 else 0

    scored = sorted(((sc(ln), ln) for ln in ledger), key=lambda x: -x[0])
    best = [ln for s, ln in scored if s and s == scored[0][0]]
    return best, {3: "exact", 2: "prefix"}.get(
        scored[0][0], f"fuzzy {scored[0][0] - 1:.2f}" if scored[0][0] else "none"
    )


# ---------------- TOC (NCX preferred, nav fallback) --------------------------------------------
def load_toc(aid):
    d = os.path.join(TOCDIR, aid)
    if not os.path.isdir(d):
        return None, "unavailable"
    try:
        cont = ET.parse(os.path.join(d, "META-INF", "container.xml")).getroot()
        opf_rel = cont.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile").get("full-path")
        opf = ET.parse(os.path.join(d, opf_rel)).getroot()
    except Exception as e:
        return None, f"unreadable OPF ({e.__class__.__name__})"
    base = os.path.dirname(opf_rel)
    items = {i.get("id"): i for i in opf.iter("{http://www.idpf.org/2007/opf}item")}
    spine = opf.find("{http://www.idpf.org/2007/opf}spine")
    ncx = items.get(spine.get("toc")) if spine is not None and spine.get("toc") else None
    if ncx is not None:
        try:
            t = ET.parse(os.path.join(d, base, ncx.get("href"))).getroot()
            titles = []
            for np in t.iter("{http://www.daisy.org/z3986/2005/ncx/}navPoint"):
                lab = np.find(
                    "{http://www.daisy.org/z3986/2005/ncx/}navLabel/{http://www.daisy.org/z3986/2005/ncx/}text"
                )
                if lab is not None and lab.text:
                    titles.append(lab.text.strip())
            if titles:
                return titles, "toc.ncx"
        except Exception:
            pass
    nav = [i for i in items.values() if "nav" in (i.get("properties") or "")]
    if nav:
        try:
            t = ET.parse(os.path.join(d, base, nav[0].get("href"))).getroot()
            titles = ["".join(a.itertext()).strip() for a in t.iter("{http://www.w3.org/1999/xhtml}a")]
            if titles:
                return titles, "nav"
        except Exception:
            pass
    return None, "TOC files present but unreadable"


# Page numbers (2026-11-19): left out of the notes. Only 41% of highlights had one (23 of 61 books),
# so the notes are kept uniform. Apple still stores them; set True to bring them back.
SHOW_PAGE_NUMBERS = False

# Chapter-heading clean-up (2026-11-20): one label scheme, ": " separators, APA title case and
# punctuation tidy-ups. Rules and the groups left unchanged for now are in headings_normalize.py. False = Apple's names as-is.
NORMALIZE_HEADINGS = True
# (2026-11-20) A highlight whose Apple Books note is just "Skipped" marks a chapter you skipped.
# It is written as one line, "*Skipped*", under the chapter heading instead of the repeated title plus "> Note: Skipped".
SKIPPED_LINES = True


def is_skip(h):
    return SKIPPED_LINES and (h.get("note") or "").strip().lower() == "skipped"


# (2026-11-20) Highlights of printed tables laid out as Markdown tables (layout_overrides.json, by UUID).
# Layout only: the words, in order, must equal Apple's saved text (after the approved fixes), or the build stops.
LAYOUT_TABLES = True
LAYOUT_PATH = os.path.join(DATA, "layout_overrides.json")
LAYOUT = (
    {o["uuid"]: o for o in json.load(open(LAYOUT_PATH, encoding="utf-8"))["overrides"]}
    if (LAYOUT_TABLES and os.path.exists(LAYOUT_PATH))
    else {}
)


def layout_words(s):
    return re.sub(r"^\|?(\s*:?-+:?\s*\|)+\s*$", " ", s, flags=re.M).replace("|", " ").split()


layout_hits = collections.Counter()
import importlib.util as _ilu

_hs = _ilu.spec_from_file_location(
    "headings_normalize", os.path.join(os.path.dirname(os.path.abspath(__file__)), "headings_normalize.py")
)
_HN = _ilu.module_from_spec(_hs)
_hs.loader.exec_module(_HN)

# (2026-11-21) Two lines under each Apple Books note's title saying how to read it, for an LLM
# summarizing "my version" of the book. The highlights themselves are unchanged (no grouping). False = no guide.
READING_GUIDE = False  # off since 2026-11-21: these how-to-read lines are kept once in the private rules file instead of in each note
READING_GUIDE_LINES = [
    "*Each paragraph is one highlight, in reading order. Anything between two highlights was not highlighted. A highlight that starts in lower case begins mid-sentence.*",
    "*Summarize only from these highlights. Don't fill in skipped text from outside knowledge of the book.*",
]
# A third line (2026-11-21), only in notes that need it: a chapter marked Skipped (see above), and picture or table
# write-ups. Some books use [brackets] themselves ("[i.e. the second method]"), so the line names write-up brackets only.
GUIDE_SKIPPED = "A chapter marked Skipped was not read."
GUIDE_PICTURES = "Text in {curly braces} describes a picture or table. It isn't the book's words."
# Was True for a few hours on 2026-11-21 (book [ ] -> ( ), to keep [ ] for write-ups). The operator then chose to keep the book's
# [ ] as printed ("within [their] reach") and mark write-up descriptions with { } instead, which no book uses.
BRACKETS_TO_PARENS = False
# (2026-11-21) Approved picture/table write-ups, keyed by Apple's highlight UUID (image_writeups.json, made by
# build_writeups.py from "Image highlights - write-ups.md"). A highlight Books saved with no text is written as its write-up;
# one that saved a title is written as the title, then the write-up. Write-ups describe layout in { }; the book's words are as approved.
WRITEUPS_ON = True
_wp = os.path.join(DATA, "image_writeups.json")
WRITEUPS = (
    {w["uuid"]: w for w in json.load(open(_wp, encoding="utf-8"))["writeups"]}
    if (WRITEUPS_ON and os.path.exists(_wp))
    else {}
)
WRITEUP_UUIDS = set(WRITEUPS)
writeup_hits = collections.Counter()

# (2026-11-19, built 2026-11-21) A re-read gets every Have Read date in the header, oldest first,
# e.g. "read: 2020-12-26, 2026-04-18". False = first read only.
ALL_READ_DATES = True


def join_reads(ds):
    return ", ".join(dict.fromkeys(sorted(ds))) if ALL_READ_DATES else sorted(ds)[0]


# ---------------- data --------------------------------------------------------------------------
lib = {
    r[0]: {"title": r[1], "author": r[2], "source": r[3]}
    for r in q(
        "SELECT ZASSETID, ZTITLE, ZAUTHOR, ZDATASOURCEIDENTIFIER FROM ZBKLIBRARYASSET WHERE ZDATASOURCEIDENTIFIER NOT LIKE '%Series'"
    )
}
# Duplicate highlights approved for leaving out (same passage highlighted twice), by Apple's permanent UUID.
DROPS_PATH = os.path.join(DATA, "drop_highlights.json")
DROPS = (
    {d["uuid"]: d for d in json.load(open(DROPS_PATH, encoding="utf-8"))["drops"]} if os.path.exists(DROPS_PATH) else {}
)
rows_all = q("""SELECT Z_PK, ZANNOTATIONASSETID, ZANNOTATIONSELECTEDTEXT, ZANNOTATIONNOTE, ZFUTUREPROOFING5, ZFUTUREPROOFING1,
                   ZANNOTATIONLOCATION, ZPLLOCATIONRANGESTART, ZANNOTATIONCREATIONDATE, ZANNOTATIONUUID
            FROM a.ZAEANNOTATION WHERE ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0 AND ZANNOTATIONASSETID != ''""")
rep["dropped_duplicates"] = collections.Counter(DROPS[r[9]]["book"] for r in rows_all if r[9] in DROPS)
rep["drops_unmatched"] = sorted(set(DROPS) - {r[9] for r in rows_all})
# A kept copy with no page number takes its removed duplicate's page when both start with the same text
# (2026-11-19: one book lost a page when its shorter copy was dropped).
_by_uuid = {r[9]: r for r in rows_all}


def _ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


PAGE_FROM_DROP = {}
for _u, _d in DROPS.items():
    _dr, _kr = _by_uuid.get(_u), _by_uuid.get(_d.get("kept_uuid"))
    if _dr and _kr and (_dr[5] or "").strip() and not (_kr[5] or "").strip() and _ws(_kr[2]).startswith(_ws(_dr[2])):
        PAGE_FROM_DROP[_d["kept_uuid"]] = _dr[5]
rep["pages_from_dropped_copy"] = {_by_uuid[k][1]: v for k, v in PAGE_FROM_DROP.items()}
rows = [r[:5] + (PAGE_FROM_DROP.get(r[9], r[5]),) + r[6:10] for r in rows_all if r[9] not in DROPS]
by_asset = collections.defaultdict(list)
for pk, aid, sel, note, ch, page, cfi, rs, cd, uid in rows:
    k = cfi_key(cfi)
    if k is None:
        rep["cfi_unparsed"] += 1
    elif len(k) >= 2 and k[0] == 6 and rs is not None and k[1] // 2 - 1 != rs:
        rep["cfi_spine_mismatch"] += 1
    sm = re.match(r"^epubcfi\(/\d+/(\d+)(?:\[([^\]]*)\])?", cfi or "")  # spine step: book file number [file id]
    by_asset[aid].append(
        {
            "pk": pk,
            "uuid": uid,
            "cfi": cfi or "",
            "sel": sel,
            "note": note,
            "ch": (re.sub(r"\s+", " ", ch).strip() if ch else ""),
            "page": (page or "").strip(),
            "key": k or [10**9],
            "cd": cd or 0,
            "sidx": int(sm.group(1)) if sm else 10**9,
            "grp": (sm.group(2) or sm.group(1)) if sm else "?",
            "rest": (k[2:] if k and len(k) >= 2 else [10**9]),
        }
    )
inv = json.load(open(INV_JSON))
doc_by_asset = {}
for d in inv["doc"]:
    for b in d["ibooks"]:
        doc_by_asset[b["asset_id"]] = d

os.makedirs(OUT, exist_ok=True)


def norm_author(a):
    """Apple credit -> Book List author rules: drop degrees/honorifics; 2 names 'A & B'; 3+ 'A et al.'."""
    a = re.sub(r",?\s*\b(Ph\.?\s?D\.?|M\.?D\.?|PhD|MD)(?=\s|,|&|$)", "", a or "")
    a = re.sub(r"^(Dr|Rev|Prof)\.\s+", "", a.strip())
    names = [n.strip() for n in re.split(r"\s*&\s*|,\s+(?!Jr\.)|\s+and\s+", a) if n.strip()]
    return (
        names[0]
        if len(names) == 1
        else (f"{names[0]} & {names[1]}" if len(names) == 2 else f"{names[0]} et al.")
        if names
        else a
    )


used_slugs = set()


def slugify(display):
    """File name = the Book List's "Title & Author" (else "Title by Author" from Apple Books), minus .md.
    Colons become " - " (macOS Finder shows a stored ":" as "/"); "/" becomes "-"."""
    s = re.sub(r"\s*:\s*", " - ", display.strip()).replace("/", "-")
    s = re.sub(r"\s+", " ", s).strip() or "untitled"
    base, n = s, 2
    while s.lower() in used_slugs:
        s = f"{base} ({n})"
        n += 1
    used_slugs.add(s.lower())
    return s


# Hand-approved text fixes to single highlights (e.g. dropping a footnote number). Exact substring, applied once each.
FIXES_PATH = os.path.join(DATA, "highlight_fixes.json")
FIXES = json.load(open(FIXES_PATH, encoding="utf-8")) if os.path.exists(FIXES_PATH) else []
fix_hits = collections.Counter()
# Hand-approved chapter headings by book file, for books whose Apple chapter names are sub-section titles.
HEADINGS_PATH = os.path.join(DATA, "heading_overrides.json")
ORPHANS_PATH = os.path.join(DATA, "orphan_books.json")
ORPHAN_CFG = json.load(open(ORPHANS_PATH, encoding="utf-8")) if os.path.exists(ORPHANS_PATH) else {}
IDENTIFY, MERGE = ORPHAN_CFG.get("identify", {}), ORPHAN_CFG.get("merge", {})  # MERGE: old asset id -> current asset id
MERGE_INTO = collections.defaultdict(list)
for _old, _new in MERGE.items():
    MERGE_INTO[_new].append(_old)
HEADINGS = (
    {k: v for k, v in json.load(open(HEADINGS_PATH, encoding="utf-8")).items() if not k.startswith("_")}
    if os.path.exists(HEADINGS_PATH)
    else {}
)


def apply_fixes(slug, t, uuid=None):
    # An entry with a "uuid" applies only to that one Apple highlight (2026-11-21: titles Books saved cut short).
    for k, f in enumerate(FIXES):
        if f.get("uuid") and f["uuid"] != uuid:
            continue
        if f["book"] == slug and f["find"] in t:
            t = t.replace(f["find"], f["replace"])
            fix_hits[k] += 1
    return t


# (2026-11-20) Approved letter-case changes to single highlights (chapter openings printed in capitals,
# headings you highlighted). Letter case only; one switch turns them all off.
FIX_CASE = True
CASE_PATH = os.path.join(DATA, "case_fixes.json")
CASE_FIXES = json.load(open(CASE_PATH, encoding="utf-8"))["fixes"] if os.path.exists(CASE_PATH) else []
for _f in CASE_FIXES:
    assert _f["find"].lower() == _f["replace"].lower(), _f  # never more than letter case
case_hits = collections.Counter()


def apply_case(slug, t):
    if not FIX_CASE:
        return t
    t0 = t
    for k, f in enumerate(CASE_FIXES):
        if f["book"] != slug:
            continue
        if (f["mode"] == "whole" and t == f["find"]) or (
            f["mode"] == "start" and t.startswith(f["find"]) and t != f["find"]
        ):
            t = f["replace"] + t[len(f["find"]) :]
            case_hits[k] += 1
    if t != t0:
        rep.setdefault("case_changes", []).append({"file": f"{slug}.md", "before": t0, "after": t})
    return t


def render(aid, hl, title, author, category, read, slug, header_extra=None, heading=None, merge_hl=None):  # noqa: C901
    # Book order (2026-11-18): by book file, then exact position inside it. A file is keyed by its id when the location
    # names one, and files are ordered by the lowest spine number seen for that id, so highlights recorded against two
    # editions with different spine numbering still land in reading order.
    gmin = {}
    for h in hl:
        gmin[h["grp"]] = min(gmin.get(h["grp"], 10**9), h["sidx"])
    hl.sort(key=lambda h: (gmin[h["grp"]], h["rest"], h["cd"]))
    keep = [
        h for h in hl if (h["sel"] and h["sel"].strip()) or h["uuid"] in WRITEUPS
    ]  # a picture with a write-up counts as a highlight
    skipped = [h for h in hl if not (h["sel"] and h["sel"].strip()) and h["uuid"] not in WRITEUPS]
    if skipped:
        rep["skipped_no_text"].append({"file": f"{slug}.md", "title": title, "count": len(skipped)})
    merge_info = None
    if merge_hl:
        # Highlights from an older copy of the same book (different file, so positions aren't comparable). A highlight already
        # in this copy (same text, or contained in / containing one) is a duplicate and is skipped; it also serves as an anchor.
        # Each new one goes right after the latest anchor or inserted highlight in the same chapter, else at that chapter's start.
        # Where the book has been captured, its page text then puts them in exact order (book_order.py).
        def wsn(t):
            return " ".join(util_words(t))  # editions differ in punctuation (“in-love” vs in-love)

        mk = [h for h in sorted(merge_hl, key=lambda h: (h["key"], h["cd"])) if h["sel"] and h["sel"].strip()]
        tn = [wsn(h["sel"]) for h in keep]
        last, dups, added = {}, 0, []
        for m in mk:
            s_ = wsn(m["sel"])
            i = next(
                (j for j, t in enumerate(tn) if t and (s_ == t or s_ in t or t in s_)), None
            )  # never match an empty (picture) highlight
            if i is not None:
                dups += 1
                last[m["ch"]] = keep[i]
                continue
            a = last.get(m["ch"])
            if a is not None:
                pos = next(j for j, h in enumerate(keep) if h is a) + 1
                grp = a["grp"]
            else:
                pos = next(j for j, h in enumerate(keep) if h["ch"] == m["ch"])
                grp = keep[pos]["grp"]
            m = dict(m, grp=grp, page="")
            keep.insert(pos, m)
            tn.insert(pos, s_)
            last[m["ch"]] = m
            added.append(m)
        book = book_order.book_text([h["sel"] for h in keep], S.BOOKS) if added else ""
        moved = 0
        if book:
            keep, moved = book_order.reorder(keep, added, book)
        elif added:
            print(f"CHECK {slug}: {len(added)} highlights from an older copy are placed by chapter only (no page text)")
        merge_info = {
            "merged_highlights": len(mk),
            "merge_duplicates": dups,
            "merge_added": len(added),
            "merge_reordered": moved,
        }
    # Chapter names: a blank name takes the nearest named highlight's name in the same file (previous, else next);
    # a file whose names alternate (A, B, A) uses its most common name throughout.
    files = collections.OrderedDict()
    for h in keep:
        files.setdefault(h["grp"], []).append(h)
    for hs in files.values():
        names = [h["ch"] for h in hs if h["ch"]]
        runs_f = [n for i, n in enumerate(names) if i == 0 or n != names[i - 1]]
        common = collections.Counter(names).most_common(1)[0][0] if names else ""
        for h in hs:
            h["chap"] = (common if len(runs_f) != len(set(runs_f)) else h["ch"]) if h["ch"] else ""
        prev = ""
        for h in hs:
            if h["chap"]:
                prev = h["chap"]
            else:
                h["chap"] = prev
        nxt = ""
        for h in reversed(hs):
            if h["chap"]:
                nxt = h["chap"]
            else:
                h["chap"] = nxt
    if aid in HEADINGS:  # heading from the book file, not Apple's chapter name
        used = {h["grp"] for h in keep}
        unused = sorted(set(HEADINGS[aid]) - used)
        if unused:
            rep.setdefault("heading_overrides_unused", {})[slug] = unused
        for h in keep:
            if h["grp"] in HEADINGS[aid]:
                h["chap"] = HEADINGS[aid][h["grp"]]  # files not listed keep Apple's names
    seq = [h["chap"] for h in keep]
    runs = [c for i, c in enumerate(seq) if i == 0 or c != seq[i - 1]]
    chapters = runs
    noncontig = sorted(c for c, n in collections.Counter(runs).items() if n > 1)
    toc, toc_status = load_toc(aid)
    order_src = "book position"
    matched = None
    toc_order_differs = None
    if toc:
        idx = {}
        for i, t in enumerate(toc):
            idx.setdefault(tkey(t), i)
        named = [c for c in dict.fromkeys(runs) if c]
        matched = sum(1 for c in named if tkey(c) in idx)
        toc_order_differs = [c for c in named if tkey(c) in idx] != sorted(
            [c for c in named if tkey(c) in idx], key=lambda c: idx[tkey(c)]
        )
    # body
    words = 0
    out = [
        "---",
        f"title: {y(title)}",
        f"author: {y(author)}",
        f"category: {category or ''}",
        f"read: {read}",
        f"highlight_count: {len(keep)}",
        f"note_count: {sum(1 for h in keep if h['note'] and h['note'].strip() and not is_skip(h))}",
        "source: apple_books",
        "extracted:",  # filled in by extracted_date.stamp when the note is written
        "---",
        "",
    ]
    out.append(heading or (f"# {title} by {author}" if author else f"# {title}"))
    out.append("")
    guide = []
    if READING_GUIDE:
        parts = ([GUIDE_SKIPPED] if any(is_skip(h) for h in keep) else []) + (
            [GUIDE_PICTURES] if any(h.get("uuid") in WRITEUP_UUIDS for h in keep) else []
        )
        guide = READING_GUIDE_LINES + (["*" + " ".join(parts) + "*"] if parts else [])
        for g in guide:
            out += [g, ""]
    if header_extra:
        out += header_extra

    def para(h):
        nonlocal words
        t = apply_case(slug, apply_fixes(slug, norm_text(h["sel"] or ""), h["uuid"]))
        words += len(t.split())
        if BRACKETS_TO_PARENS and ("[" in t or "]" in t):
            rep.setdefault("bracket_swaps", []).append(
                {"file": f"{slug}.md", "uuid": h["uuid"], "brackets": t.count("[") + t.count("]")}
            )
            t = t.replace("[", "(").replace("]", ")")
        if is_skip(h):
            rep.setdefault("skipped_lines", []).append({"file": f"{slug}.md", "chapter": h["chap"], "highlight": t})
            out.append("*Skipped*")
            out.append("")
            return
        if h["uuid"] in LAYOUT:
            o = LAYOUT[h["uuid"]]
            assert o["book"] == slug and layout_words(o["markdown"]) == t.split(), (
                "layout override words differ from Apple's text",
                h["uuid"],
            )
            rep.setdefault("layout_changes", []).append(
                {"file": f"{slug}.md", "uuid": h["uuid"], "extra_blocks": o["markdown"].count("\n\n")}
            )
            t = o["markdown"]
            layout_hits[h["uuid"]] += 1
        # one row per highlight for new_book_checks.py (its chapter before heading clean-up, location, final text)
        rep.setdefault("highlight_rows", []).append(
            {
                "file": f"{slug}.md",
                "uuid": h.get("uuid"),
                "cfi": h.get("cfi", ""),
                "chapter": h["chap"],
                "apple_chapter": h["ch"],
                "heading": h.get("_disp", ""),
                "text": t,
            }
        )
        if SHOW_PAGE_NUMBERS and h["page"]:
            t += f" [p. {h['page']}]"
        if h["note"] and h["note"].strip():
            t += "\n> Note: " + re.sub(r"\s+", " ", h["note"]).strip()
        if h["uuid"] in WRITEUPS:
            w = WRITEUPS[h["uuid"]]
            writeup_hits[h["uuid"]] += 1
            assert w["book"] in title or title.startswith(w["book"].split(",")[0].split(":")[0]), (
                "write-up book mismatch",
                w["row"],
                title,
            )
            rep.setdefault("writeups_inserted", []).append(
                {
                    "file": f"{slug}.md",
                    "uuid": h["uuid"],
                    "row": w["row"],
                    "empty_highlight": not t.strip(),
                    "markdown": w["markdown"],
                }
            )
            if t.strip():
                out.append(t)
                out.append("")
            out.append(w["markdown"])
            out.append("")
            return
        out.append(t)
        out.append("")

    cur = None
    for h in keep:
        if h["chap"] != cur:
            cur = h["chap"]
            disp = cur or "Unsectioned"
            if NORMALIZE_HEADINGS and cur:
                disp = _HN.normalize_heading(cur, title)
                if disp != cur:
                    rep.setdefault("heading_changes", []).append({"file": f"{slug}.md", "before": cur, "after": disp})
            out.append(f"## {disp}")
            out.append("")
        h["_disp"] = disp
        para(h)
    uns = [h for h in keep if not h["chap"]]
    write_note(f"{slug}.md", "\n".join(out).rstrip("\n") + "\n")
    return {
        "file": f"{slug}.md",
        "asset_id": aid,
        "title": title,
        "author": author,
        "category": category or "",
        "read": read,
        "highlights": len(keep),
        "notes": sum(1 for h in keep if h["note"] and h["note"].strip() and not is_skip(h)),
        "skipped_lines": sum(1 for h in keep if is_skip(h)),
        "skipped_no_text": len(skipped),
        "chapters": len(chapters),
        "unsectioned": len(uns),
        "toc": toc_status,
        "chapter_order": order_src,
        "toc_titles_matched": matched,
        "toc_order_differs_from_location": toc_order_differs,
        "noncontiguous_chapters": noncontig,
        "reading_guide": guide,
        "writeups_inserted": sum(1 for h in keep if h["uuid"] in WRITEUPS),
        "words": words,
        "first_highlight": day(min(h["cd"] for h in hl)),
        "apple_chapter_names": sorted(set(h["ch"] for h in keep if h["ch"])),
        **(merge_info or {}),
    }


# ---------------- library books ------------------------------------------------------------------
EXCLUDE_PATH = os.path.join(DATA, "exclude_books.json")
EXCLUDE = {
    k: v
    for k, v in (json.load(open(EXCLUDE_PATH, encoding="utf-8")) if os.path.exists(EXCLUDE_PATH) else {}).items()
    if not k.startswith("_")
}
rep["excluded"] = {aid: dict(v, highlights=len(by_asset.get(aid, []))) for aid, v in EXCLUDE.items()}
orphans = []
for aid, hl in by_asset.items():
    if aid in EXCLUDE:
        continue  # no note wanted (removed, or still being read)
    if aid not in lib:
        orphans.append(aid)
        continue
    b = lib[aid]
    lm, quality = ledger_match(b["title"])
    if not lm:  # notes only for books logged on Have Read (decided 2026-11-19)
        rep.setdefault("not_have_read", []).append({"asset_id": aid, "title": b["title"], "highlights": len(hl)})
        continue
    cat = next((str(ln["category"]) for ln in lm if ln["category"] and str(ln["category"]) != "-"), "")
    dates = sorted(ln["read"] for ln in lm if ln["read"])
    read = join_reads(dates) if dates else day(min(h["cd"] for h in hl))
    om = [] if lm else [o for o in other_titles if o["key"] == short_key(b["title"])]
    sheet_title = lm[0]["title"] if lm else (om[0]["title"] if om else None)
    apple_title = strip_version(b["title"])
    slug = slugify(sheet_title or f"{apple_title} by {norm_author(b['author'])}")
    # header title/author come from the Book List's "Title & Author" (split at the last " by "); Apple metadata otherwise
    m = re.match(r"^(.*)\s+by\s+(.+)$", sheet_title) if sheet_title else None
    disp_title, disp_author = (m.group(1).strip(), m.group(2).strip()) if m else (apple_title, norm_author(b["author"]))
    mh = [h for old in MERGE_INTO.get(aid, []) for h in by_asset.get(old, [])]
    r = render(aid, hl, disp_title, disp_author, cat, read, slug, merge_hl=mh or None)
    if mh:
        r["merged_from"] = MERGE_INTO[aid]
    r.update(
        {"apple_title": b["title"], "apple_author": b["author"], "header_from": "book list" if m else "apple books"}
    )
    r.update(
        {
            "ledger_match": quality,
            "ledger_titles": [ln["title"] for ln in lm],
            "ledger_reads": dates,
            "ledger_category_raw": [ln["category"] for ln in lm],
            "read_from": "ledger" if dates else "earliest highlight",
            "source_kind": b["source"].split(".")[-1],
        }
    )
    d = doc_by_asset.get(aid)
    if d:
        r.update({"doc_entry": d["entry"], "doc_words": d["doc_words"], "doc_state": d["doc_state"]})
    rep["files"].append(r)

# ---------------- orphans -> unidentified-N -------------------------------------------------------
orphans = [a for a in orphans if a not in MERGE]
orphans.sort(key=lambda a: min(h["cd"] for h in by_asset[a]))
n = 0
for aid in orphans:
    hl = by_asset[aid]
    hl_sorted = sorted(hl, key=lambda h: (h["key"], h["cd"]))
    stored = list(dict.fromkeys(h["ch"] for h in hl_sorted if h["ch"]))
    ident = IDENTIFY.get(aid)
    if not (ident and ledger_match(ident["title"])[0]):  # orphans too: only when identified and on Have Read
        rep.setdefault("not_have_read", []).append(
            {
                "asset_id": aid,
                "title": ident["title"] if ident else "(unidentified orphan)",
                "highlights": len(by_asset[aid]),
                "orphan": True,
            }
        )
        continue
    extra = [
        "Apple Books asset id: `"
        + aid
        + "` (book no longer in the library"
        + ("; identified from its highlight text" if ident and ident.get("identified", True) else "")
        + ")",
        "",
        "Stored chapter titles:",
        "",
    ]
    extra += [f"- {c}" for c in stored] if stored else ["- (none stored)"]
    extra.append("")
    if ident:
        disp = f"{ident['title']} by {ident['author']}" if ident["author"] else ident["title"]
        slug = slugify(disp)
        used_slugs.add(slug.lower())
        r = render(
            aid, hl, ident["title"], ident["author"], "", day(min(h["cd"] for h in hl)), slug, header_extra=extra
        )
        r["identified"] = ident["basis"]
    else:
        n += 1
        slug = f"unidentified-{n}"
        used_slugs.add(slug)
        r = render(
            aid, hl, "", "", "", day(min(h["cd"] for h in hl)), slug, header_extra=extra, heading=f"# Unidentified {n}"
        )
    r.update(
        {
            "stored_chapter_titles": stored,
            "last_highlight": day(max(h["cd"] for h in hl)),
            "read_from": "earliest highlight",
        }
    )
    rep["files"].append(r)

# ---------------- one book typed into a Google Doc (library.toml [gdoc_book]) ----------------------
GD = S.GDOC_BOOK
GD_T, GD_A, GD_W = GD.get("title", ""), GD.get("author", ""), GD.get("doc_words", 0)
L = open(DOC_MD, encoding="utf-8").read().split("\n") if GD_T else []
start = next(i for i, ln in enumerate(L) if ln.startswith("## ") and GD_T in ln) if GD_T else None
if GD_T:
    end = next(i for i in range(start + 1, len(L)) if re.match(r"^#{1,2}( |$)", L[i]))
    body = [ln.rstrip() for ln in L[start + 1 : end]]
    while body and not body[0]:
        body.pop(0)
    while body and not body[-1]:
        body.pop()
    lm, quality = ledger_match(GD_T)
    sw_read = join_reads([ln["read"] for ln in lm if ln["read"]])
    sw_cat = next(str(ln["category"]) for ln in lm)
    sw_slug = slugify(lm[0]["title"])
    body = [apply_fixes(sw_slug, ln) for ln in body]  # approved fixes to your typed notes too
    sw = [
        "---",
        f'title: "{GD_T}"',
        f'author: "{GD_A}"',
        f"category: {sw_cat}",
        f"read: {sw_read}",
        "highlight_count:",
        "note_count:",
        "source: gdoc",
        "extracted:",  # filled in by extracted_date.stamp when the note is written
        "---",
        "",
        f"# {GD_T} by {GD_A}",
        "",
    ] + body
    write_note(f"{sw_slug}.md", "\n".join(sw) + "\n")
    sw_words = sum(len(re.sub(r"\\(.)", r"\1", re.sub(r"^\s*\* ", "", ln)).split()) for ln in body if ln.strip())
    rep["files"].append(
        {
            "file": f"{sw_slug}.md",
            "title": GD_T,
            "author": GD_A,
            "category": sw_cat,
            "read": sw_read,
            "source": "gdoc",
            "lines": sum(1 for ln in body if ln.strip()),
            "words": sw_words,
            "doc_entry": 1,
            "doc_words": GD_W,
            "doc_lines": f"export lines {start + 2}-{end}",
        }
    )

rep["fixes_applied"] = {f"{FIXES[k]['book'][:40]} | {FIXES[k]['find']}": fix_hits[k] for k in range(len(FIXES))}
bad_fixes = [k for k in range(len(FIXES)) if fix_hits[k] != 1]
print(
    f"highlight fixes: {len(FIXES)} defined, {len(FIXES) - len(bad_fixes)} applied exactly once"
    + (f"; CHECK {bad_fixes}" if bad_fixes else "")
)
rep["case_fixes_on"] = FIX_CASE
rep["skipped_lines_on"] = SKIPPED_LINES
rep["layout_tables_on"] = LAYOUT_TABLES
rep["all_read_dates_on"] = ALL_READ_DATES
rep["reading_guide"] = READING_GUIDE_LINES if READING_GUIDE else []
rep["reading_guide_parts"] = {"skipped": GUIDE_SKIPPED, "pictures": GUIDE_PICTURES} if READING_GUIDE else {}
rep["brackets_to_parens_on"] = BRACKETS_TO_PARENS
rep["writeups_on"] = bool(WRITEUPS)
_bad_w = [w["row"] for u, w in WRITEUPS.items() if writeup_hits[u] != 1]
print(
    f"picture/table write-ups: {len(WRITEUPS)} defined, {len(WRITEUPS) - len(_bad_w)} inserted exactly once"
    + (f"; CHECK rows {sorted(_bad_w)}" if _bad_w else "")
)
print(
    f"book brackets -> parentheses: {sum(x['brackets'] for x in rep.get('bracket_swaps', []))} in {len(rep.get('bracket_swaps', []))} highlights, {len({x['file'] for x in rep.get('bracket_swaps', [])})} notes"
    if BRACKETS_TO_PARENS
    else "book brackets: kept"
)
print(
    f"table layouts: {len(LAYOUT)} defined, {sum(1 for u in LAYOUT if layout_hits[u] == 1)} applied exactly once"
    + ("" if all(layout_hits[u] == 1 for u in LAYOUT) else "; CHECK " + str([u for u in LAYOUT if layout_hits[u] != 1]))
)
print(f"skipped-chapter lines: {len(rep.get('skipped_lines', []))}" if SKIPPED_LINES else "skipped-chapter lines: off")
if FIX_CASE:
    bad_case = [k for k in range(len(CASE_FIXES)) if case_hits[k] != CASE_FIXES[k]["count"]]
    print(
        f"case fixes: {len(CASE_FIXES)} defined, {len(rep.get('case_changes', []))} highlights changed"
        + (f"; CHECK {bad_case}" if bad_case else ", every entry hit its count")
    )
json.dump(rep, open(REPORT, "w"), ensure_ascii=False, indent=1, default=str)
F = [f for f in rep["files"] if f.get("source") != "gdoc"]
print(
    f"files: {len(rep['files'])} (library {sum(1 for f in F if f.get('apple_title'))}, orphans {sum(1 for f in F if not f.get('apple_title'))}, gdoc 1)"
)
print(
    f"highlights rendered: {sum(f['highlights'] for f in F)}; notes: {sum(f['notes'] for f in F)}; skipped (no text): {sum(f['skipped_no_text'] for f in F)}"
)
print(f"cfi unparsed: {rep['cfi_unparsed']}; spine mismatch vs ZPLLOCATIONRANGESTART: {rep['cfi_spine_mismatch']}")
print(
    f"whitespace-normalized highlights: {rep['normalized_whitespace']}; multi-paragraph: {rep['multi_paragraph']}; escaped line starts: {rep['escaped_line_starts']}"
)
print(f"not on Have Read (no note): {[(x['title'], x['highlights']) for x in rep.get('not_have_read', [])]}")
print(f"dropped duplicates: {dict(rep['dropped_duplicates'])}; unmatched drops: {len(rep['drops_unmatched'])}")
print("toc status:", collections.Counter(f["toc"] for f in F))
print("chapter order:", collections.Counter(f["chapter_order"].split(" (")[0] for f in F))
for f in F:
    if f["toc"] != "unavailable":
        print(
            f"   {f['file']:40} {f['toc']:9} matched {f['toc_titles_matched']}/{f['chapters']} order={f['chapter_order'][:40]} differs={f['toc_order_differs_from_location']}"
        )
print("zero chapter titles:", [f["file"] for f in F if f["chapters"] == 0])
print(
    "noncontiguous chapters:", {f["file"]: len(f["noncontiguous_chapters"]) for f in F if f["noncontiguous_chapters"]}
)
print(
    "ledger matches not exact:",
    [(f["file"], f["ledger_match"], f["ledger_titles"][:1]) for f in F if f.get("ledger_match") not in ("exact", None)],
)
print("ledger multiple read dates:", [(f["file"], f["ledger_reads"]) for f in F if len(f.get("ledger_reads", [])) > 1])
print("ledger category '-':", [f["file"] for f in F if "-" in [str(c) for c in f.get("ledger_category_raw", [])]])
print("read from earliest highlight:", [f["file"] for f in F if f.get("read_from") == "earliest highlight"])
