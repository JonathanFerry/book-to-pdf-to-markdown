"""check.py BOOK_ID PAGE "quote" [...more BOOK_ID PAGE "quote" triples]
PAGE is the page as cited: the printed number where the book has them (105, xi), or PDF93 for PDF page 93.
Verdict per citation: OK (verbatim on that page or ±1), WRONG PAGE (verbatim elsewhere: gives the page), NOT FOUND."""

import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
from _lib import cite, db, norm, page_labels
from pageref import is_page, resolve

a = sys.argv[1:]
if not a or len(a) % 3 or not all(is_page(a[i + 1]) for i in range(0, len(a), 3)):
    sys.exit('usage: check.py BOOK_ID PAGE "quote" [BOOK_ID PAGE "quote" ...]   (PAGE: a page as cited, or PDF93)')
c = db()
bad = 0
for i in range(0, len(a), 3):
    b, q = a[i], norm(a[i + 2])
    labels = page_labels(c, b)
    pages = resolve(a[i + 1], labels)
    where = f"{b} {cite(pages[0], labels) if pages else a[i + 1]}"
    rows = {pg: norm(t) for pg, t in c.execute("select page, text from p where book=?", (b,))}
    if q and any(q in "".join(rows.get(x, "") for x in (p - 1, p, p + 1)) for p in pages):
        print(f"OK         {where}")
        continue
    if not q:  # no letter or digit to look for: never "found" (an empty quote is in every page)
        bad += 1
        print(f"NOT FOUND  {where}: the quote has no letters or digits: {a[i + 2][:60]}")
        continue
    hit = [pg for pg, t in sorted(rows.items()) if q in t] or [
        pg for pg in sorted(rows) if q in rows[pg] + rows.get(pg + 1, "")
    ]
    bad += 1
    print(f"WRONG PAGE {where} → {cite(hit[0], labels)}" if hit else f"NOT FOUND  {where}: {a[i + 2][:60]}")
sys.exit(1 if bad else 0)
