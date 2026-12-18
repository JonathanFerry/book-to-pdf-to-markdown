"""search.py "terms" [--book ID] [-k N] [--highlights]   BM25 page search over the library on Drive (porter stemming; index cached, rebuilt when Drive changes).
FTS syntax works: "exact phrase", a OR b, NEAR(a b, 10), prefix*. --highlights searches only the owner's ★ highlights."""

import argparse
import re
import sqlite3
import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
from _lib import cite, db, page_labels

a = argparse.ArgumentParser()
a.add_argument("q")
a.add_argument("--book")
a.add_argument("-k", type=int, default=10)
a.add_argument("--highlights", action="store_true")
o = a.parse_args()
c = db()
labels = {}  # book -> its printed page labels


def page_of(book, page):
    if book not in labels:
        labels[book] = page_labels(c, book)
    return cite(page, labels[book]) if page else "notes"


def safe(q):  # hyphens/punctuation break FTS syntax: quote plain words, keep operators and "phrases"
    return " ".join(
        t if t in ("OR", "AND", "NOT") or t.startswith('"') or t.endswith("*") else '"' + t.replace('"', "") + '"'
        for t in re.findall(r'"[^"]*"|\S+', q)
    )


try:
    c.execute("select 1 from p where p match ?", (o.q,)).fetchone()
except sqlite3.OperationalError:
    o.q = safe(o.q)
if o.highlights:
    sql = (
        "select book, page, kind, snippet(hf, 3, '[', ']', ' … ', 40) from hf where hf match ?"
        + (" and book=?" if o.book else "")
        + " order by bm25(hf) limit ?"
    )
    for b, p, k, s in c.execute(sql, [o.q] + ([o.book] if o.book else []) + [o.k]):
        print(f"★ {b} {page_of(b, p)} ({k}): {s}")
else:
    sql = (
        "select book, page, chapter, snippet(p, 5, '[', ']', ' … ', 50) from p where p match ?"
        + (" and book=?" if o.book else "")
        + " order by bm25(p) limit ?"
    )
    for b, p, ch, s in c.execute(sql, [o.q] + ([o.book] if o.book else []) + [o.k]):
        print(f"=== {b} {page_of(b, p)} — {ch}\n{s}\n")
