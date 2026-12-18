"""Shared code for the library tools. The Drive files are the only source (no reliance on local
copies). Reads the book files through Google Drive for desktop, read-only. The search index is a throwaway cache in
<cache>/index.sqlite (library.toml cache, default <workspace>/library-cache), rebuilt automatically whenever any book file on Drive changes; deleting it is safe."""

import os
import pathlib
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings as S  # noqa: E402
from pageref import PAGE_RE, marker_page, ref  # noqa: E402

from bookcap.util import words as util_words  # noqa: E402  (settings put the repository on sys.path)

LIB = pathlib.Path(
    os.environ.get("BOOK_LIBRARY_DIR", S.DRIVE_LIBRARY)
)  # the library folder, via Google Drive for desktop
CACHE = S.CACHE / "index.sqlite"
NOT_BOOKS = {S.MASTER_NAME}
ID_RE = re.compile(r"\*\*Book id:\*\* `([^`]+)`")


def norm(s):
    """Letters and digits of any script, lower-cased, accents dropped ("Мельница", "磨坊", "André" -> "andre")."""
    return "".join(util_words(s, fold_accents=True))


def book_files():
    if not LIB.is_dir():
        sys.exit(f"Library folder not found: {LIB}\nIs Google Drive for desktop running and signed in?")
    return sorted(p for p in LIB.iterdir() if p.name.startswith(S.BOOK_FILE_PREFIX) and p.name not in NOT_BOOKS)


def parse(path):
    """Yield ('page', book, page, label, chapter, text, block) and ('hl', book, page, kind, text) from one book file."""
    md = path.read_text()
    m = ID_RE.search(md)
    if not m:
        return
    book = m.group(1)
    head, sep, full = md.partition("\n# Full text\n")
    if (
        not sep
    ):  # books without highlights have no "# Full text" heading: the text starts after the last --- before page 1
        first = PAGE_RE.search(md)
        if not first:
            return
        cut = md.rfind("\n---\n", 0, first.start())
        head, full = md[:cut], md[cut + 5 :]
    notes = re.search(r"^## .+'s own notes on this book\n(.*?)(?=^---$|\Z)", head, re.S | re.M)
    if notes:
        yield ("hl", book, 0, "notes", notes.group(1).strip())
    chapter, pos = "", 0
    marks = list(PAGE_RE.finditer(full))
    for i, mk in enumerate(marks):
        for h in re.findall(r"^## (.+)$", full[pos : mk.start()], re.M):
            chapter = h
        end = marks[i + 1].start() if i + 1 < len(marks) else len(full)
        raw = full[mk.end() : end]
        cut = re.search(r"^## ", raw, re.M)  # a chapter heading before the next page belongs to the next page
        body = raw[: cut.start()] if cut else raw
        pos = mk.end() + (cut.start() if cut else len(raw))
        lines = body.rstrip("\n").split("\n")
        text = "\n".join(ln for ln in lines if not ln.startswith("★ ")).strip()
        page, label = marker_page(mk)
        if mk["old"] is not None:  # a file built before 1.4.0 says to cite its PDF page
            label = ""
        yield ("page", book, page, label, chapter, text, (mk.group(0) + body).strip())
        for ln in lines:
            if ln.startswith("★ "):
                t = ln[2:].removeprefix("(page approximate) ")
                kind = "picture" if t.startswith("Picture") else "text"
                yield ("hl", book, page, kind, t)


def _signature(files):  # "2": the index's own format, so an index built by older code is rebuilt
    return "2|" + "|".join(f"{p.name}:{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in files)


def db():
    """Open the search index, rebuilding it from Drive if any book file changed since it was built."""
    files = book_files()
    sig = _signature(files)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    if CACHE.exists():
        c = sqlite3.connect(CACHE)
        try:
            if c.execute("select v from meta where k='sig'").fetchone()[0] == sig:
                return c
        except Exception:
            pass
        c.close()
    print(
        f"(building the search index from {len(files)} book files on Drive; first run after a change takes a while)",
        file=sys.stderr,
    )
    tmp = CACHE.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    c = sqlite3.connect(tmp)
    c.executescript("""create virtual table p using fts5(book unindexed, file unindexed, page unindexed, label unindexed, chapter unindexed, text, tokenize='porter unicode61');
        create virtual table hf using fts5(book unindexed, page unindexed, kind unindexed, text, tokenize='porter unicode61');
        create table meta(k primary key, v);""")
    for f in files:
        for r in parse(f):
            if r[0] == "page":
                c.execute("insert into p values (?,?,?,?,?,?)", (r[1], f.name, r[2], r[3], r[4], r[5]))
            else:
                c.execute("insert into hf values (?,?,?,?)", r[1:])
    c.execute("insert into meta values ('sig', ?)", (sig,))
    c.commit()
    c.close()
    tmp.replace(CACHE)
    return sqlite3.connect(CACHE)


def page_labels(c, book):
    """{PDF page: printed label or ""} of a book, as resolve() wants it; empty when the library has no such book."""
    return dict(c.execute("select page, label from p where book=?", (book,)))


def cite(page, labels):
    """A page as the tools print it: its citation, with the PDF page beside a printed number."""
    label, numbered = labels.get(page, ""), any(labels.values())
    return ref(page, label, numbered) + (f" (PDF {page})" if label else "")


def page_block(book, page):
    """Whole page (text + ★ lines), read fresh from the book's file on Drive."""
    r = db().execute("select file from p where book=? and page=?", (book, page)).fetchone()
    if not r:
        return None
    for kind, _b, p, *rest in parse(LIB / r[0]):
        if kind == "page" and p == page:
            return r[0], rest[-1]
    return None
