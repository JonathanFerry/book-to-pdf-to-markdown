"""Per-book iBooks inventory + diff against the Doc inventory. Read-only on the working copies.
Usage: python3 -I inventory_ibooks.py <AEAnnotation.sqlite> <BKLibrary.sqlite> <inventory.csv> <out.json>

inventory.csv is the reading inventory exported from the owner's notes document, one row per entry, with the
columns tab, entry_id, title_line, category, state and words (entry_id and words are whole numbers); only rows of
tab "Tab 1" are read."""

import collections
import csv
import datetime
import difflib
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the repository: bookcap.util
from bookcap.util import words as util_words  # noqa: E402

if len(sys.argv) != 5:
    sys.exit("usage: inventory_ibooks.py <AEAnnotation.sqlite> <BKLibrary.sqlite> <inventory.csv> <out.json>")
ann, lib, inv_path, out = sys.argv[1:5]
INV_COLUMNS = {"tab", "entry_id", "title_line", "category", "state", "words"}
try:
    with open(inv_path, encoding="utf-8") as _f:
        _missing = INV_COLUMNS - set(csv.DictReader(_f).fieldnames or [])
except OSError as e:
    sys.exit(f"cannot read the inventory export {inv_path}: {e.strerror} (library.toml inventory_csv)")
if _missing:
    sys.exit(f"{inv_path}: missing column(s) {', '.join(sorted(_missing))}; it needs {', '.join(sorted(INV_COLUMNS))}")
doc = [r for r in csv.DictReader(open(inv_path, encoding="utf-8")) if r["tab"] == "Tab 1"]
_bad = [
    r["entry_id"]
    for r in doc
    if not (r["entry_id"] or "").strip().isdigit() or not (r["words"] or "").strip().isdigit()
]
if _bad:
    sys.exit(
        f"{inv_path}: entry_id and words must be whole numbers (rows with entry_id {', '.join(map(repr, _bad[:5]))})"
    )
con = sqlite3.connect(f"file:{lib}?mode=ro", uri=True)
con.execute(f"ATTACH 'file:{ann}?mode=ro' AS a")


def q(s, *p):
    return con.execute(s, p).fetchall()


EPOCH = 978307200


def day(x):
    return datetime.datetime.fromtimestamp(float(x) + EPOCH, datetime.UTC).strftime("%Y-%m-%d") if x else ""


SRC = {
    "com.apple.ibooks.plugin.Bookshelf.platformDataSource.BookKit": "store (local)",
    "com.apple.ibooks.datasource.ubiquity": "iCloud Drive (added by you)",
    "com.apple.ibooks.datasource.jalisco.purchases": "store purchase (cloud only)",
}
books = {}
for (
    aid,
    title,
    author,
    state,
    path,
    ds,
    ctype,
    size,
) in q("""SELECT ZASSETID, ZTITLE, ZAUTHOR, ZSTATE, ZPATH, ZDATASOURCEIDENTIFIER, ZCONTENTTYPE, ZFILESIZE
                                                     FROM ZBKLIBRARYASSET WHERE ZDATASOURCEIDENTIFIER != 'com.apple.ibooks.BKLibraryDataSourceSeries'"""):
    books[aid] = {
        "asset_id": aid,
        "title": title,
        "author": author,
        "state": state,
        "downloaded": "yes" if (state == 1 and path) else ("no (in cloud)" if state == 3 else f"state {state}"),
        "source": SRC.get(ds, ds),
        "content_type": ctype,
        "path_kind": None,
        "file_size": size,
    }
    if path:
        p = path.replace(str(__import__("os").path.expanduser("~")), "~")
        books[aid]["path_kind"] = re.sub(r"/[^/]+$", "/<asset>", p) if p else None

counts = collections.defaultdict(lambda: collections.Counter())
dates = collections.defaultdict(list)
words = collections.Counter()
for (
    aid,
    t,
    d,
    sel,
    note,
    cdate,
) in q("""SELECT ZANNOTATIONASSETID, ZANNOTATIONTYPE, ZANNOTATIONDELETED, ZANNOTATIONSELECTEDTEXT, ZANNOTATIONNOTE, ZANNOTATIONCREATIONDATE
                                        FROM a.ZAEANNOTATION WHERE ZANNOTATIONASSETID != ''"""):
    c = counts[aid]
    if t == 2 and d == 0:
        c["highlights"] += 1
        dates[aid].append(cdate)
        words[aid] += len((sel or "").split())
        if sel:
            c["with_text"] += 1
        if note and note.strip():
            c["notes"] += 1
    elif t == 2 and d == 1:
        c["deleted_highlights"] += 1
    elif t == 1:
        c["bookmarks"] += 1
    elif t == 3:
        c["reading_position"] += 1
orphans = [aid for aid in counts if aid not in books]
for aid in orphans:
    books[aid] = {
        "asset_id": aid,
        "title": None,
        "author": None,
        "state": None,
        "downloaded": "not in library",
        "source": "not in library",
        "content_type": None,
        "path_kind": None,
        "file_size": None,
    }
for aid, b in books.items():
    c = counts.get(aid, collections.Counter())
    b.update(
        {
            k: c.get(k, 0)
            for k in ("highlights", "with_text", "notes", "deleted_highlights", "bookmarks", "reading_position")
        }
    )
    b["highlight_words"] = words.get(aid, 0)
    ds = sorted(x for x in dates.get(aid, []) if x)
    b["first_highlight"], b["last_highlight"] = (day(ds[0]), day(ds[-1])) if ds else ("", "")


# ---- Doc inventory
def unesc(s):
    return re.sub(r"\\(.)", r"\1", s)


def key(t):
    t = unesc(str(t or "")).lstrip("*").strip().replace("’", "'")
    t = re.split(r"\s+[Bb]y\s+", t)[0].split(":")[0]
    return " ".join(util_words(t))


def score(a, b):
    if not a or not b:
        return 0
    if a == b:
        return 3
    if a.startswith(b + " ") or b.startswith(a + " "):
        return 2
    r = difflib.SequenceMatcher(None, a, b).ratio()
    return 1 + r if r >= 0.88 else 0


for d in doc:
    dk = key(d["title_line"])
    cands = sorted(
        ((score(dk, key(b["title"])), b) for b in books.values() if b["title"]),
        key=lambda x: (-x[0], -x[1]["highlights"]),
    )
    best = [b for s, b in cands if s and s == cands[0][0]]
    d["_match"] = best
    d["_quality"] = {3: "exact", 2: "prefix"}.get(
        cands[0][0], f"fuzzy {cands[0][0] - 1:.2f}" if cands[0][0] else "none"
    )
    for b in best:
        b.setdefault("doc_entries", []).append(d["entry_id"])

res = {
    "library_rows_total": q("SELECT COUNT(*) FROM ZBKLIBRARYASSET")[0][0],
    "orphans": orphans,
    "books": list(books.values()),
    "doc": [],
}
for d in doc:
    m = d["_match"]
    hl = sum(b["highlights"] for b in m)
    res["doc"].append(
        {
            "entry": int(d["entry_id"]),
            "title": unesc(d["title_line"]).lstrip("*"),
            "category": d["category"],
            "doc_state": d["state"],
            "doc_words": int(d["words"]),
            "match": d["_quality"],
            "ibooks": [
                {
                    k: b[k]
                    for k in (
                        "asset_id",
                        "title",
                        "downloaded",
                        "source",
                        "highlights",
                        "deleted_highlights",
                        "bookmarks",
                        "highlight_words",
                        "first_highlight",
                        "last_highlight",
                    )
                }
                for b in m
            ],
            "ibooks_highlights": hl,
            "ibooks_words": sum(b["highlight_words"] for b in m),
        }
    )
json.dump(res, open(out, "w"), ensure_ascii=False, indent=1)

# ---- console
B = [b for b in books.values()]
print(
    "library books (non-series):",
    sum(1 for b in B if b["source"] != "not in library"),
    " by source:",
    collections.Counter(b["source"] for b in B),
)
print("downloaded:", collections.Counter(b["downloaded"] for b in B))
print("path kinds:", collections.Counter(b["path_kind"] for b in B if b["path_kind"]))
print(
    "books with live highlights:",
    sum(1 for b in B if b["highlights"]),
    " total live highlights:",
    sum(b["highlights"] for b in B),
)
print("orphan annotation asset ids (not in library):", len(orphans), [(o, counts[o]["highlights"]) for o in orphans])
print(
    "cloud-only purchases:",
    [(b["title"], b["highlights"], b["bookmarks"], b["reading_position"]) for b in B if b["state"] == 3],
)
print("annotations on not-downloaded books:", sum(b["highlights"] + b["bookmarks"] for b in B if b["state"] == 3))
print("\nDoc matches that are not exact:")
for d in res["doc"]:
    if d["match"] != "exact":
        print(f"  {d['entry']:>2} {d['title'][:45]:45} -> {d['match']:12} {[x['title'][:45] for x in d['ibooks']]}")
print("\nDoc books with NO live highlights in iBooks:")
for d in res["doc"]:
    if d["ibooks_highlights"] == 0:
        print(
            f"  {d['entry']:>2} {d['title'][:50]:50} {d['doc_state']:9} in library: {[(x['title'][:30], x['downloaded'], x['source'], 'del=' + str(x['deleted_highlights'])) for x in d['ibooks']] or 'NO'}"
        )
print("\niBooks books with live highlights but not in the Doc:")
for b in sorted(B, key=lambda b: -b["highlights"]):
    if b["highlights"] and not b.get("doc_entries"):
        print(
            f"  {str(b['title'])[:50]:50} {str(b['author'])[:22]:22} hl={b['highlights']:<4} {b['downloaded']:14} {b['source']}"
        )
