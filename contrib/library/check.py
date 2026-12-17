"""check.py BOOK_ID PAGE "quote" [...more BOOK_ID PAGE "quote" triples]
Verdict per citation: OK (verbatim on that page or ±1), WRONG PAGE (verbatim elsewhere: gives the page), NOT FOUND."""

import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
from _lib import db, norm

a = sys.argv[1:]
if not a or len(a) % 3 or not all(a[i + 1].isdigit() for i in range(0, len(a), 3)):
    sys.exit('usage: check.py BOOK_ID PAGE "quote" [BOOK_ID PAGE "quote" ...]   (PAGE: a [p. N] number)')
c = db()
bad = 0
for i in range(0, len(a), 3):
    b, p, q = a[i], int(a[i + 1]), norm(a[i + 2])
    rows = {pg: norm(t) for pg, t in c.execute("select page, text from p where book=?", (b,))}
    near = "".join(rows.get(x, "") for x in (p - 1, p, p + 1))
    if q and q in near:
        print(f"OK         {b} p.{p}")
        continue
    if not q:  # no letter or digit to look for: never "found" (an empty quote is in every page)
        bad += 1
        print(f"NOT FOUND  {b} p.{p}: the quote has no letters or digits: {a[i + 2][:60]}")
        continue
    hit = [pg for pg, t in sorted(rows.items()) if q in t] or [
        pg for pg in sorted(rows) if q in rows[pg] + rows.get(pg + 1, "")
    ]
    bad += 1
    print(f"WRONG PAGE {b} p.{p} → p.{hit[0]}" if hit else f"NOT FOUND  {b} p.{p}: {a[i + 2][:60]}")
sys.exit(1 if bad else 0)
