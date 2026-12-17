"""New-book checks (built 2026-11-21). Read-only. Run after extract_books.py and verify_books.py on every refresh.

Lists anything in the built notes that may need a decision before upload (Master Rules section 11):
  footnote marks, words run together, spaces before punctuation, duplicates/overlaps, picture or empty highlights,
  cut-short highlights, two editions in one book, capitals at a highlight's start, reserved characters ({ }),
  bracketed capitals ("[S]tressing"), own comments, bookmarks, books not on Have Read, and every chapter heading
  against the book's own table of contents (or a list of books whose contents can't be read).
Nothing here changes a note. Anything that would change highlight text waits for the operator's OK.
Flags already reviewed are listed in checks_accepted.json (by check, note and key) and reported only as counts.

Usage: python3 -I new_book_checks.py <AEAnnotation copy> <build dir> <build report.json> <store books dir> <side-loaded books dir>
                                     <image-highlight-rows.tsv> <toc baseline.json> <out.md> <out.json>
The side-loaded books folder, image-highlight rows and contents baseline are optional: pass "" for one you don't
have, and the report says which checks ran without it.
"""

import collections
import csv
import json
import os
import re
import sqlite3
import sys
import unicodedata

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library"))
import settings as S  # noqa: E402

from bookcap.util import words as util_words  # noqa: E402  (settings put the repository on sys.path)

DATA = str(S.HIGHLIGHTS_DATA)  # hand-approved fixes and lists: private, outside Git
import xml.etree.ElementTree as ET

if len(sys.argv) != 10:  # the usage above, not a traceback
    sys.exit(
        "usage: python3 -I new_book_checks.py " + __doc__.split("new_book_checks.py", 1)[1].split("\n\n")[0].strip()
    )
DB, BUILD, REPORT, STORE, SIDE, IMG_TSV, TOC_BASE, OUT_MD, OUT_JSON = sys.argv[1:10]
HERE = os.path.dirname(os.path.abspath(__file__))
rep = json.load(open(REPORT, encoding="utf-8"))
con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
ACC_PATH = os.path.join(DATA, "checks_accepted.json")
ACCEPTED = json.load(open(ACC_PATH, encoding="utf-8"))["accepted"] if os.path.exists(ACC_PATH) else []
acc_keys = {(a["check"], a["file"], a["key"]) for a in ACCEPTED}
files = [f for f in rep["files"] if f.get("source") != "gdoc"]
by_file = {f["file"]: f for f in files}
rows = rep.get("highlight_rows", [])
assert rows, "build report has no highlight_rows: rebuild with the 2026-11-21 extractor"
img_uuids = (
    {r["apple_highlight_uuid"] for r in csv.DictReader(open(IMG_TSV, encoding="utf-8"), delimiter="\t")}
    if IMG_TSV
    else set()
)
not_given = [
    what
    for what, path in (
        ("no image-highlight rows file: picture highlights already written up are flagged again", IMG_TSV),
        ("no side-loaded books folder: only store books' contents are checked", SIDE),
        ("no contents baseline: headings reviewed in an earlier contents check are flagged again", TOC_BASE),
    )
    if not path
]
uuid_asset = dict(
    con.execute(
        "SELECT ZANNOTATIONUUID, ZANNOTATIONASSETID FROM ZAEANNOTATION WHERE ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0"
    )
)
raw_text = dict(
    con.execute(
        "SELECT ZANNOTATIONUUID, ZANNOTATIONSELECTEDTEXT FROM ZAEANNOTATION WHERE ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0"
    )
)

flags = []  # {"check", "file", "key", "detail"}


def flag(check, file, key, detail):
    flags.append(
        {"check": check, "file": file, "key": key, "detail": detail, "accepted": (check, file, key) in acc_keys}
    )


def ctx(t, m, w=45):
    return "…" + t[max(0, m.start() - w) : m.end() + w].replace("\n", " ") + "…"


# ---- 1. text patterns, highlight by highlight ---------------------------------------------------------------------
PATTERNS = {
    "footnote mark": [
        r"[a-z]{2}\d{1,3}(?=[\s,.;:!?”’\")]|$)",  # existence14
        r"(?:(?<!\d)[.,;:!?]|[)\]”’\"])\d{1,3}(?=[\s.,;:”’\"]|$)",  # culprit.22   protein 2)3.
        r"\[\d{1,3}\]",  # them.[1]
        r"[\w.,;:!?”’\")\]]\*(?=\s|$)",  # health.* Yet
        r"[¹²³⁴⁵⁶⁷⁸⁹⁰]",
        r"[†‡§¶]",  # superscripts, daggers
        r"[.,;:!?”’\")](?:i{1,3}|iv|vi{0,3}|ix|x{1,3})(?=\s|$)",  # sleep.iii (Roman-numeral marks)
    ],
    "words run together": [
        r"\b\d+(?:\.\d+)*\.?[A-Z][a-z]{2,}",  # Worksheet 3.3Social   1.Extraordinary
        r"[a-z]{2}[.!?][A-Z][a-z]",  # end.Next
        r"[a-z]{3}[A-Z][a-z]{2}",  # theRoom
        r"[a-z][,;:][A-Za-z]",  # word,word
    ],
    "space before punctuation": [
        r"\w [,;:!?](?=\s|$)",
        r"[a-z] \.(?=\s|$)(?! \.)",
    ],  # not the book's spaced ellipsis ". . ."
    "reserved { }": [r"[{}]"],
    "bracketed capital": [r"\[[A-Z]\][a-z]"],
    "capitals at the start": [r"^[“\"]?(?:[A-Z][A-Z'’\-]{2,}[,.:;!?]?\s+){2,}"],
}
PATTERNS = {k: [re.compile(p) for p in v] for k, v in PATTERNS.items()}
for r in rows:
    t = r["text"]
    for check, rxs in PATTERNS.items():
        seen = set()
        for rx in rxs:
            for m in rx.finditer(t):
                k = f"{r['uuid']}|{m.group(0)}"
                if k in seen:
                    continue
                seen.add(k)
                flag(check, r["file"], k, ctx(t, m))


# ---- 2. duplicates and overlaps inside one note ------------------------------------------------------------------
def alnum(s):
    return " ".join(util_words(s, fold_accents=True))


per_file = collections.defaultdict(list)
for r in rows:
    per_file[r["file"]].append(r)
for fn, rs in per_file.items():
    ns = [(r, alnum(r["text"])) for r in rs]
    for _i, (a, na) in enumerate(ns):
        if len(na) < 40:
            continue  # short repeats (a recurring "Q&A" heading, a worksheet title) aren't copies
        for b, nb in ns:
            if a is b or len(nb) < len(na) or (len(nb) == len(na) and a["uuid"] > b["uuid"]):
                continue
            if na in nb and len(na) >= 0.5 * len(nb):
                flag(
                    "duplicate or overlap",
                    fn,
                    f"{a['uuid']}|{b['uuid']}",
                    f"“{a['text'][:70]}…” is inside “{b['text'][:70]}…”",
                )

# ---- 3. picture or empty highlights ------------------------------------------------------------------------------
asset_file = {}
for f in files:
    for aid in [f["asset_id"]] + f.get("merged_from", []):
        asset_file[aid] = f["file"]
for u, aid, txt in con.execute(
    "SELECT ZANNOTATIONUUID, ZANNOTATIONASSETID, ZANNOTATIONSELECTEDTEXT FROM ZAEANNOTATION WHERE ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0"
):
    if aid in asset_file and not (txt or "").strip() and u not in img_uuids:
        flag(
            "picture or empty highlight",
            asset_file[aid],
            u,
            "Books saved no text: likely a picture or table. Ask for a screenshot.",
        )
TITLE = re.compile(
    r"^(?:Figure|Fig\.|Table|Worksheet|Exhibit|Chart|Diagram|Graph|Illustration|Map)\s+[\dIVX]+(?:\.\d+)*\b"
)
for r in rows:
    if TITLE.match(r["text"]) and len(r["text"]) < 100 and r["uuid"] not in img_uuids:
        flag(
            "picture or empty highlight",
            r["file"],
            r["uuid"],
            f"Saved only a title, “{r['text'][:80]}”: the picture may be part of it.",
        )

# ---- 4. cut-short highlights: same text node, Apple's range is longer than the saved text ---------------------------
CFI = re.compile(r"^epubcfi\((.*?),((?:/[\d/]+)?):(\d+),((?:/[\d/]+)?):(\d+)\)$")  # same node: ",:121,:304"
for r in rows:
    m = CFI.match(r["cfi"] or "")
    raw = raw_text.get(r["uuid"]) or ""
    if m and m.group(2) == m.group(4):
        want = int(m.group(5)) - int(m.group(3))
        if len(raw) < want - 3 and not re.search(
            r"[.!?:;”’\")\]]\s*$", raw
        ):  # a book update shifts offsets; whole sentences are fine
            flag(
                "cut short",
                r["file"],
                r["uuid"],
                f"Apple's range covers {want} characters but saved {len(raw)}: “{raw[-60:]}”. Remove and redo the highlight in Books.",
            )

# ---- 5. two editions in one book: the same book file at two spine positions ----------------------------------------
SP = re.compile(r"^epubcfi\(/\d+/(\d+)\[([^\]]*)\]")
for f in files:
    seen = collections.defaultdict(set)
    for _u, cfi in con.execute(
        "SELECT ZANNOTATIONUUID, ZANNOTATIONLOCATION FROM ZAEANNOTATION WHERE ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0 AND ZANNOTATIONASSETID=?",
        (f["asset_id"],),
    ):
        m = SP.match(cfi or "")
        if m:
            seen[m.group(2)].add(int(m.group(1)))
    moved = sorted(k for k, v in seen.items() if len(v) > 1)
    if moved:
        flag(
            "two editions",
            f["file"],
            ",".join(moved),
            f"{len(moved)} book files sit at two different positions: the book was updated while you read. Check the order.",
        )

# ---- 6. own comments, bookmarks, books not on Have Read --------------------------------------------------------------
for f in files:
    if f.get("notes"):
        flag("own comments", f["file"], "notes", f'{f["notes"]} comment(s) of yours, shown as "> Note:" lines.')
    n = con.execute(
        "SELECT COUNT(*) FROM ZAEANNOTATION WHERE ZANNOTATIONTYPE=1 AND ZANNOTATIONDELETED=0 AND ZANNOTATIONASSETID=?",
        (f["asset_id"],),
    ).fetchone()[0]
    if n:
        flag(
            "bookmarks",
            f["file"],
            "bookmarks",
            f"{n} bookmark(s). The notes ignore them: highlight the page to keep it.",
        )
for x in rep.get("not_have_read", []):
    flag(
        "not on Have Read",
        x["title"],
        x.get("asset_id", ""),
        f"{x['highlights']} highlights, no note until it is logged on Have Read.",
    )

# ---- 7. chapter headings against the book's own table of contents -----------------------------------------------------
NS = {
    "c": "urn:oasis:names:tc:opendocument:xmlns:container",
    "opf": "http://www.idpf.org/2007/opf",
    "ncx": "http://www.daisy.org/z3986/2005/ncx/",
    "x": "http://www.w3.org/1999/xhtml",
}


def enc_files(d):
    p = os.path.join(d, "META-INF", "encryption.xml")
    return (
        {cr.get("URI") for cr in ET.parse(p).getroot().iter("{http://www.w3.org/2001/04/xmlenc#}CipherReference")}
        if os.path.exists(p)
        else set()
    )


def read_toc(d):  # same reading as ../toc-check/toc_read.py: NCX first, else an unencrypted nav
    opf_rel = (
        ET.parse(os.path.join(d, "META-INF", "container.xml")).getroot().find(".//c:rootfile", NS).get("full-path")
    )
    base = os.path.dirname(opf_rel)
    opf = ET.parse(os.path.join(d, opf_rel)).getroot()
    items = {i.get("id"): i for i in opf.iter("{%s}item" % NS["opf"])}
    spine = opf.find("opf:spine", NS)
    sp = [(ir.get("idref"), items[ir.get("idref")].get("href")) for ir in spine.findall("opf:itemref", NS)]
    enc, entries, src, tdir = enc_files(d), [], "none", ""
    ncx = (
        items.get(spine.get("toc"))
        if spine.get("toc")
        else next((i for i in items.values() if i.get("media-type") == "application/x-dtbncx+xml"), None)
    )
    if ncx is not None and os.path.join(base, ncx.get("href")).replace("\\", "/") not in enc:
        try:

            def walk(node, depth):
                for np_ in node.findall("ncx:navPoint", NS):
                    lab, c = np_.find("ncx:navLabel/ncx:text", NS), np_.find("ncx:content", NS)
                    entries.append(
                        {
                            "depth": depth,
                            "label": re.sub(r"\s+", " ", (lab.text or "")).strip() if lab is not None else "",
                            "src": c.get("src") if c is not None else "",
                        }
                    )
                    walk(np_, depth + 1)

            walk(ET.parse(os.path.join(d, base, ncx.get("href"))).getroot().find("ncx:navMap", NS), 1)
            src, tdir = "toc.ncx", os.path.dirname(ncx.get("href"))
        except ET.ParseError:
            src = "ncx parse error"
    if not entries:
        nav = [i for i in items.values() if "nav" in (i.get("properties") or "")]
        if nav and os.path.join(base, nav[0].get("href")) not in enc:

            def walkol(ol, depth):
                for li in ol.findall("x:li", NS):
                    a = li.find("x:a", NS)
                    if a is not None:
                        entries.append(
                            {
                                "depth": depth,
                                "label": re.sub(r"\s+", " ", "".join(a.itertext())).strip(),
                                "src": a.get("href"),
                            }
                        )
                    s_ = li.find("x:ol", NS)
                    if s_ is not None:
                        walkol(s_, depth + 1)

            for navel in ET.parse(os.path.join(d, base, nav[0].get("href"))).getroot().iter("{%s}nav" % NS["x"]):
                if (
                    "toc" in (navel.get("{http://www.idpf.org/2007/ops}type") or "")
                    and navel.find("x:ol", NS) is not None
                ):
                    walkol(navel.find("x:ol", NS), 1)
                    src, tdir = "nav", os.path.dirname(nav[0].get("href"))
        elif nav:
            src = "nav encrypted"
    for e in entries:
        fpart = e["src"].partition("#")[0]
        e["file"] = os.path.normpath(os.path.join(tdir, fpart)) if fpart else ""
    return sp, entries, src


TY = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "..."})


def N(s):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "").translate(TY)).strip().lower()


base = json.load(open(TOC_BASE, encoding="utf-8")) if TOC_BASE and os.path.exists(TOC_BASE) else {}
known = {
    (fn, N(h["heading"])) for fn, r in base.items() for h in r["headings"] if h["status"] != "ok"
}  # reviewed 2026-11-18
toc_stats, uncheckable = collections.Counter(), []
for f in files:
    aid = f["asset_id"]
    where = [os.path.join(STORE, aid + ".epub")] + ([os.path.join(SIDE, aid)] if SIDE else [])
    d = next((p for p in where if os.path.isdir(p)), None)
    if not d:
        uncheckable.append((f["file"], "no book file (a store book bought after the last copy: copy it via Finder)"))
        continue
    try:
        sp, ent, src = read_toc(d)
    except Exception as e:
        uncheckable.append((f["file"], f"contents unreadable ({e.__class__.__name__})"))
        continue
    if len(ent) < 2:
        uncheckable.append((f["file"], f"contents has {len(ent)} entr{'y' if len(ent) == 1 else 'ies'} ({src})"))
        continue
    for i, e in enumerate(ent):
        e["i"] = i
    byf = collections.defaultdict(list)
    for e in ent:
        byf[e["file"]].append(e)
    gov, cur = [], None
    for _, h in sp:
        es = byf.get(os.path.normpath(h))
        if es:
            cur = min(es, key=lambda e: (e["depth"], e["i"]))
        gov.append(cur)
    labels = {N(e["label"]): e for e in ent}
    groups = collections.OrderedDict()
    for r in per_file[f["file"]]:
        if uuid_asset.get(r["uuid"]) != aid:
            continue  # merged older copy: its positions aren't comparable
        m = SP.match(r["cfi"] or "") or re.match(r"^epubcfi\(/\d+/(\d+)()", r["cfi"] or "")
        if not m:
            continue
        ids = [i for i, (idref, _) in enumerate(sp) if idref == m.group(2)] if m.group(2) else []
        v = ids[0] if ids else int(m.group(1)) // 2 - 1
        groups.setdefault(r["chapter"], []).append(gov[v] if 0 <= v < len(gov) else None)
    for chap, gs in groups.items():
        exp = collections.Counter(g["label"] for g in gs if g)
        hit = labels.get(N(chap))
        g0 = next((g for g in gs if g), None)
        if len(exp) == 1 and N(next(iter(exp))) == N(chap):
            st = "ok"
        elif len(exp) > 1:
            st = "spans chapters"
        elif hit and g0 and hit["file"] == g0["file"] and hit["depth"] > g0["depth"]:
            st = "sub-section name"
        elif hit and g0 and hit["depth"] < g0["depth"]:
            st = "part or higher level"
        elif not hit:
            st = "not in contents"
        else:
            st = "other"
        toc_stats[st] += 1
        if st != "ok":
            k = f"{chap}"
            if (f["file"], N(chap)) in known and (("heading vs contents", f["file"], k) not in acc_keys):
                ACCEPTED.append(
                    {
                        "check": "heading vs contents",
                        "file": f["file"],
                        "key": k,
                        "why": "reviewed in the 2026-11-18 contents check",
                    }
                )
                acc_keys.add(("heading vs contents", f["file"], k))
            flag(
                "heading vs contents",
                f["file"],
                k,
                f"{st}: “{chap}” ({len(gs)} highlights); the contents puts them under {dict(exp) or 'nothing'}",
            )

# ---- report ------------------------------------------------------------------------------------------------------------
new = [x for x in flags if not x["accepted"]]
acc = collections.Counter(x["check"] for x in flags if x["accepted"])
order = [
    "footnote mark",
    "words run together",
    "space before punctuation",
    "bracketed capital",
    "reserved { }",
    "capitals at the start",
    "duplicate or overlap",
    "picture or empty highlight",
    "cut short",
    "two editions",
    "heading vs contents",
    "own comments",
    "bookmarks",
    "not on Have Read",
]
L = [
    f"# New-book checks: {os.path.basename(BUILD)}",
    "",
    f"{len(files)} Apple Books notes, {len(rows)} highlights. Read-only: nothing in a note changes. "
    f"{len(new)} new flags to look at; {sum(acc.values())} already reviewed (in `checks_accepted.json`).",
    "",
    f"Contents check: {sum(toc_stats.values())} chapter headings in {len(files) - len(uncheckable)} notes"
    + ("; " + ", ".join(f"{v} {k}" for k, v in toc_stats.most_common()) if toc_stats else "")
    + ".",
    "",
]
if not_given:
    L += ["Inputs not given (library.toml, or refresh_highlights.py flags):"] + [f"- {w}" for w in not_given] + [""]
for c in order:
    xs = [x for x in new if x["check"] == c]
    L.append(f"## {c[0].upper() + c[1:]}: {len(xs)} new" + (f" ({acc[c]} reviewed before)" if acc[c] else ""))
    L.append("")
    for x in xs:
        L.append(f"- **{x['file'][:-3] if x['file'].endswith('.md') else x['file']}**: {x['detail']}")
    if xs:
        L.append("")
hand = {
    a["file"]: a["why"] for a in ACCEPTED if a["check"] == "contents not checkable"
}  # checked by hand from the operator's screenshots
L += (
    ["## Notes whose chapter headings couldn't be checked against the book's contents", ""]
    + [
        f"- **{fn[:-3]}**: {why}"
        + (
            f" Checked by hand: {hand[fn]}"
            if fn in hand
            else " **Open: needs a screenshot of the book's contents page.**"
        )
        for fn, why in uncheckable
    ]
    + [""]
)
open(OUT_MD, "w", encoding="utf-8").write("\n".join(L))
json.dump(
    {
        "flags": flags,
        "uncheckable": uncheckable,
        "toc_stats": toc_stats,
        "accepted_added_from_toc_baseline": [
            a for a in ACCEPTED if a.get("why") == "reviewed in the 2026-11-18 contents check"
        ],
    },
    open(OUT_JSON, "w", encoding="utf-8"),
    ensure_ascii=False,
    indent=1,
    default=list,
)
print(
    f"new-book checks: {len(new)} new flags, {sum(acc.values())} reviewed before; by check:",
    dict(collections.Counter(x["check"] for x in new)),
)
print(
    f"contents: {dict(toc_stats)}; not checkable: {len(uncheckable)} ({sum(1 for fn, _ in uncheckable if fn in hand)} checked by hand)"
)
if not_given:
    print("inputs not given:", "; ".join(not_given))
