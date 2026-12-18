"""Verify ./books against the working DB, identify orphans via chapter titles vs ledger, compare word counts.
Usage: python3 -I verify_books.py <AEAnnotation.sqlite> <books dir> <extract_report.json> <Book List.xlsx> <out.json>"""

import datetime
import json
import os
import re
import sqlite3
import sys

if len(sys.argv) != 6:  # the usage above, not a traceback
    sys.exit("usage: python3 -I verify_books.py " + __doc__.split("verify_books.py", 1)[1].split("\n\n")[0].strip())

try:
    import openpyxl
except ImportError:  # one line, not a traceback
    sys.exit(
        "verify_books.py reads the Book List spreadsheet with openpyxl, which is not installed: "
        ".venv/bin/pip install -r requirements-optional.txt"
    )

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library"))
import settings as S  # noqa: E402

from bookcap.util import normalize_text, words as util_words  # noqa: E402  (settings put the repository on sys.path)

DATA = str(S.HIGHLIGHTS_DATA)  # hand-approved fixes and lists: private, outside Git
ANN, BOOKS, REP, XLSX, OUT = sys.argv[1:6]
con = sqlite3.connect(f"file:{ANN}?mode=ro", uri=True)
rep = json.load(open(REP))
res = {"fidelity": [], "orphans": [], "word_flags": []}


def ws_norm(s):
    return re.sub(r"\s+", " ", s).strip()


_fx = os.path.join(DATA, "highlight_fixes.json")
FIXES = json.load(open(_fx, encoding="utf-8")) if os.path.exists(_fx) else []
_dr = os.path.join(DATA, "drop_highlights.json")
DROPS = (
    {d["uuid"] for d in json.load(open(_dr, encoding="utf-8"))["drops"]} if os.path.exists(_dr) else set()
)  # approved duplicate drops
_cf = os.path.join(DATA, "case_fixes.json")
CASE_FIXES = (
    json.load(open(_cf, encoding="utf-8"))["fixes"] if (os.path.exists(_cf) and rep.get("case_fixes_on")) else []
)  # approved case fixes, only if the build used them
_lo = os.path.join(DATA, "layout_overrides.json")
LAYOUT = (
    {o["uuid"]: o for o in json.load(open(_lo, encoding="utf-8"))["overrides"]}
    if (os.path.exists(_lo) and rep.get("layout_tables_on"))
    else {}
)  # table layouts, only if the build used them


def layout_words(s):
    return re.sub(r"^\|?(\s*:?-+:?\s*\|)+\s*$", " ", s, flags=re.M).replace("|", " ").split()


def fixed(slug, t, uuid=None):  # same hand-approved fixes the extractor applies
    for f in FIXES:
        if f.get("uuid") and f["uuid"] != uuid:
            continue  # one-highlight fixes
        if f["book"] == slug and ws_norm(f["find"]) in ws_norm(t):
            t = ws_norm(t).replace(ws_norm(f["find"]), ws_norm(f["replace"]))
    for f in CASE_FIXES:
        if f["book"] != slug:
            continue
        fn, tn = ws_norm(f["find"]), ws_norm(t)
        if (f["mode"] == "whole" and tn == fn) or (f["mode"] == "start" and tn.startswith(fn) and tn != fn):
            t = ws_norm(f["replace"]) + tn[len(fn) :]
    if rep.get("brackets_to_parens_on"):
        t = t.replace("[", "(").replace("]", ")")  # book brackets become parentheses (2026-11-21)
    return t


# ---- 1. fidelity: every DB highlight text appears in its file, paragraph count == highlight_count
problems = 0
for f in rep["files"]:
    if f.get("source") == "gdoc":
        continue
    txt = open(os.path.join(BOOKS, f["file"]), encoding="utf-8").read()
    fm, body = txt.split("\n---\n", 1)
    hc = int(re.search(r"^highlight_count: (\d+)$", fm, re.M).group(1))
    nc = int(re.search(r"^note_count: (\d+)$", fm, re.M).group(1))
    guide = f.get("reading_guide", rep.get("reading_guide", []))  # the how-to-read lines under the title (2, or 3)
    title_line = next(ln for ln in body.split("\n") if ln.startswith("# "))
    guide_ok = (
        (
            body.split(title_line + "\n\n", 1)[1].startswith("\n\n".join(guide) + "\n\n")
            and all(body.count(g) == 1 for g in guide)
        )
        if guide
        else not any(ln.startswith("*Each paragraph is one highlight") for ln in body.split("\n"))
    )
    # picture/table write-ups. Each must appear once; one that follows a saved title must come right after that highlight's text.
    wus = [w for w in rep.get("writeups_inserted", []) if w["file"] == f["file"]] if rep.get("writeups_on") else []
    wu_bad, n_empty, body_wo = 0, 0, body
    for w in wus:
        if body.count(w["markdown"]) != 1:
            wu_bad += 1
            continue
        row = con.execute(
            "SELECT ZANNOTATIONSELECTEDTEXT, ZANNOTATIONASSETID, ZANNOTATIONTYPE, ZANNOTATIONDELETED FROM ZAEANNOTATION WHERE ZANNOTATIONUUID=?",
            (w["uuid"],),
        ).fetchone()
        if not row or row[2] != 2 or row[3] != 0 or row[1] not in [f["asset_id"]] + f.get("merged_from", []):
            wu_bad += 1
            continue
        if not (row[0] or "").strip():
            n_empty += 1
        else:
            before = body[: body.index(w["markdown"])].rstrip("\n").split("\n\n")[-1]
            if ws_norm(before.replace("  \n", " ")) != ws_norm(fixed(f["file"][:-3], row[0], w["uuid"])):
                wu_bad += 1
        body_wo = body_wo.replace(w["markdown"], "", 1)
    blocks = [
        b
        for b in body_wo.split("\n\n")
        if b.strip()
        and b.strip() not in guide
        and not b.lstrip().startswith("#")
        and not b.startswith("Apple Books asset id:")
        and not b.startswith("Stored chapter titles:")
        and not b.startswith("- ")
    ]
    notes = sum(1 for b in blocks if "\n> Note: " in b)
    ids = [f["asset_id"]] + f.get("merged_from", [])  # an old copy merged into this note counts too
    db_rows = [
        (t, n, u)
        for i in ids
        for (t, u, n) in con.execute(
            "SELECT ZANNOTATIONSELECTEDTEXT, ZANNOTATIONUUID, ZANNOTATIONNOTE FROM ZAEANNOTATION WHERE ZANNOTATIONASSETID=? AND ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0 AND TRIM(ZANNOTATIONSELECTEDTEXT) != ''",
            (i,),
        )
        if u not in DROPS
    ]
    db = [t for t, _, _ in db_rows]
    lay = {k: LAYOUT[u] for k, (_, _, u) in enumerate(db_rows) if u in LAYOUT}  # laid out as a table, same words
    extra = sum(x["extra_blocks"] for x in rep.get("layout_changes", []) if x["file"] == f["file"])
    skip_k = {
        k
        for k, (_, n, _) in enumerate(db_rows)
        if rep.get("skipped_lines_on") and (n or "").strip().lower() == "skipped"
    }  # written as "*Skipped*"
    flat_body = ws_norm(body.replace("  \n", " "))

    def alnum(t):
        return " ".join(util_words(t))

    n_own = len(db) - sum(
        1
        for i in f.get("merged_from", [])
        for _ in con.execute(
            "SELECT 1 FROM ZAEANNOTATION WHERE ZANNOTATIONASSETID=? AND ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0 AND TRIM(ZANNOTATIONSELECTEDTEXT) != ''",
            (i,),
        )
    )
    missing = sum(
        1
        for k, t in enumerate(db)
        if k not in skip_k and k not in lay
        if (ws_norm(fixed(f["file"][:-3], t, db_rows[k][2])) not in flat_body)
        if k < n_own or alnum(t) not in alnum(body)
    )
    missing += sum(
        1
        for k, o in lay.items()
        if layout_words(o["markdown"]) != fixed(f["file"][:-3], db[k], db_rows[k][2]).split()
        or ws_norm(o["markdown"]) not in flat_body
    )
    skip_lines = sum(1 for b in blocks if b.strip() == "*Skipped*")  # merged old copy: punctuation-insensitive
    stray = (
        0 if not rep.get("brackets_to_parens_on") else sum(1 for b in blocks if "[" in b or "]" in b)
    )  # no book brackets left (write-ups aside)
    stray += sum(
        1 for b in blocks if "{" in b or "}" in b
    )  # { } are kept for write-up descriptions (2026-11-21); no book text may use them (allow in write-ups)
    gp = rep.get(
        "reading_guide_parts", {}
    )  # third line: Skipped only with *Skipped* lines, pictures only with write-ups
    line3 = guide[2] if len(guide) > 2 else ""
    line3_ok = not gp or (
        (gp["skipped"] in line3) == (skip_lines > 0)
        and (gp["pictures"] in line3) == (f.get("writeups_inserted", 0) > 0)
        and len(guide) <= 3
    )
    ok = (
        (len(blocks) - extra == hc - n_empty == len(db) - f.get("merge_duplicates", 0))
        and hc == f["highlights"]
        and wu_bad == 0
        and missing == 0
        and notes == nc
        and skip_lines == len(skip_k)
        and guide_ok
        and line3_ok
        and stray == 0
    )
    problems += not ok
    res["fidelity"].append(
        {
            "file": f["file"],
            "blocks": len(blocks),
            "table_layouts": len(lay),
            "highlight_count": hc,
            "db": len(db),
            "missing_text": missing,
            "notes": notes,
            "skipped_lines": skip_lines,
            "skipped_in_books": len(skip_k),
            "reading_guide_ok": guide_ok and line3_ok,
            "guide_line3": line3,
            "book_brackets_left": stray,
            "writeups": len(wus),
            "writeups_for_pictures": n_empty,
            "writeup_problems": wu_bad,
            "ok": ok,
        }
    )
print(f"fidelity: {len(res['fidelity'])} apple_books files checked, problems: {problems}")
for r in res["fidelity"]:
    if not r["ok"]:
        print("   ", r)

# ---- 2. orphans: chapter titles vs 86 ledger titles (+ date proximity as a separate, weaker hint)
STOP = set(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "your",
        "you",
        "my",
        "our",
        "is",
        "are",
        "be",
        "how",
        "what",
        "why",
        "who",
        "from",
        "at",
        "by",
        "as",
        "it",
        "its",
        "this",
        "that",
        "not",
        "do",
        "does",
        "can",
    ]
)
GENERIC = {"chapter", "introduction", "part", "conclusion", "preface", "prologue", "epilogue", "contents"}


def toks(s):
    found = re.findall(r"[^\W\d_]+", normalize_text(s).lower())  # words of letters, any script
    return {w for w in found if w not in STOP and w not in GENERIC and len(w) > 2}


def stem(w):
    return re.sub(r"s$", "", w)


ledger = []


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


for row in have_read_rows(XLSX):
    r0 = row["read"]
    d = (
        r0.strftime("%Y-%m-%d")
        if isinstance(r0, datetime.datetime)
        else (lambda m: f"20{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else str(r0))(
            re.match(r"^(\d\d)/(\d\d)/(\d\d)$", str(r0))
        )
    )
    ledger.append({"title": str(row["title"]), "read": d})
# ---- 1b. read dates: the header shows every Have Read date for the book, oldest first (or the first only)
rd_bad, rd_multi = [], 0
for f in rep["files"]:
    titles = f.get("ledger_titles") or ([f["title"]] if f.get("source") == "gdoc" else [])
    want = sorted(
        {
            ln["read"]
            for ln in ledger
            if ln["title"] in titles or (f.get("source") == "gdoc" and ln["title"].startswith(f["title"]))
        }
    )
    if not want:
        continue  # read date from the earliest highlight (no Have Read date)
    exp = ", ".join(want) if rep.get("all_read_dates_on") else want[0]
    got = (
        re.search(r"^read: (.*)$", open(os.path.join(BOOKS, f["file"]), encoding="utf-8").read(), re.M).group(1).strip()
    )
    rd_multi += len(want) > 1
    if got != exp:
        rd_bad.append((f["file"], got, exp))
res["read_dates"] = {"checked": sum(1 for f in rep["files"]), "re_reads": rd_multi, "problems": rd_bad}
print(f"read dates: {len(rep['files'])} notes, {rd_multi} with more than one read, problems: {len(rd_bad)}")
for b in rd_bad:
    print("   ", b)

for f in rep["files"]:
    if not f["file"].startswith("unidentified-"):
        continue
    ct = f["stored_chapter_titles"]
    ctoks = {stem(w) for c in ct for w in toks(c)}
    scored = []
    for ln in ledger:
        lt = {stem(w) for w in toks(ln["title"])}
        ov = ctoks & lt
        if ov:
            scored.append((len(ov), sorted(ov), ln))
    scored.sort(key=lambda x: -x[0])
    lo, hi = f["first_highlight"], f["last_highlight"]
    d0 = datetime.date.fromisoformat(lo) - datetime.timedelta(days=3)
    d1 = datetime.date.fromisoformat(hi) + datetime.timedelta(days=45)
    near = [
        ln
        for ln in ledger
        if re.match(r"\d{4}-\d\d-\d\d$", ln["read"]) and d0 <= datetime.date.fromisoformat(ln["read"]) <= d1
    ]
    o = {
        "file": f["file"],
        "asset_id": f["asset_id"],
        "highlights": f["highlights"],
        "first": lo,
        "last": hi,
        "stored_chapter_titles": ct,
        "title_matches": [{"ledger": ln["title"], "overlap": ov, "n": n} for n, ov, ln in scored[:3]],
        "ledger_read_within_window": [{"ledger": ln["title"], "read": ln["read"]} for ln in near],
    }
    res["orphans"].append(o)
    print(f"\n{f['file']} ({f['highlights']} hl, {lo}→{hi}) chapter titles: {[c[:40] for c in ct] or 'none'}")
    print("   title-token matches:", [(m["ledger"][:50], m["overlap"]) for m in o["title_matches"]] or "none")
    print(
        "   ledger reads in window:", [(m["ledger"][:45], m["read"]) for m in o["ledger_read_within_window"]] or "none"
    )

# ---- 3. word counts vs inventory.csv (Doc)
for f in rep["files"]:
    if "doc_words" in f:
        diff = (f["words"] - f["doc_words"]) / f["doc_words"]
        f["diff"] = diff
        if abs(diff) > 0.15:
            res["word_flags"].append(
                {
                    "file": f["file"],
                    "extracted_words": f["words"],
                    "doc_words": f["doc_words"],
                    "diff_pct": round(100 * diff, 1),
                    "doc_entry": f.get("doc_entry"),
                }
            )
print(
    "\nword-count differences >15% vs inventory.csv:",
    [(w["file"], w["extracted_words"], w["doc_words"], w["diff_pct"]) for w in res["word_flags"]],
)
d = sorted((round(100 * f["diff"], 1), f["file"]) for f in rep["files"] if "diff" in f)
print("range of diffs:", d[:3], "...", d[-3:], " n =", len(d))
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
