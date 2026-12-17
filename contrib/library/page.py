"""page.py BOOK_ID PAGE [PAGE...]   print whole pages (with ★ highlight lines) from the book files on Drive."""

import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
from _lib import page_block

if len(sys.argv) < 3 or not all(p.isdigit() for p in sys.argv[2:]):
    sys.exit("usage: page.py BOOK_ID PAGE [PAGE...]   (pages are the [p. N] numbers in the book's library file)")
b = sys.argv[1]
for p in sys.argv[2:]:
    r = page_block(b, int(p))
    print(f"--- {b} p.{p} [{r[0]}]\n{r[1]}\n" if r else f"--- {b} p.{p}: no such page in the library\n")
