"""page.py BOOK_ID PAGE [PAGE...]   print whole pages (with ★ highlight lines) from the book files on Drive.
PAGE is the page as cited: the printed number where the book has them (105, xi), or PDF93 for PDF page 93."""

import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
from _lib import cite, db, page_block, page_labels
from pageref import is_page, resolve

USAGE = "usage: page.py BOOK_ID PAGE [PAGE...]   (PAGE: a page as cited, or PDF93 for PDF page 93)"
if len(sys.argv) < 3:
    sys.exit(USAGE)
b = sys.argv[1]
labels = page_labels(db(), b)
if not all(is_page(p) or resolve(p, labels) for p in sys.argv[2:]):
    sys.exit(USAGE)
for arg in sys.argv[2:]:
    pages = resolve(arg, labels)
    for p in pages:
        r = page_block(b, p)
        print(f"--- {b} {cite(p, labels)} [{r[0]}]\n{r[1]}\n")
    if not pages:
        print(f"--- {b} {arg}: no such page in the library\n")
