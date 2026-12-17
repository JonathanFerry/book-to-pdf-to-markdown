"""Book registry: ids, source fingerprints, duplicate-job detection."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

from .config import Config
from .manifest import Book
from .util import BookcapError, file_lock, sha256_file, slugify

PHOTO_EXT = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}


def fingerprint(source: dict) -> str:
    t = source["type"]
    if t == "pdf":
        return "pdf:" + sha256_file(source["path"])
    if t == "epub":
        ep = Path(source["path"])
        if ep.is_dir():
            h = hashlib.sha256()
            for f in sorted(x for x in ep.rglob("*") if x.is_file()):
                h.update(str(f.relative_to(ep)).encode())
                h.update(sha256_file(f).encode())
            return "epub:" + h.hexdigest()
        return "epub:" + sha256_file(ep)
    if t == "photos":
        h = hashlib.sha256()
        for p in sorted(Path(source["path"]).iterdir()):
            if p.suffix.lower() in PHOTO_EXT and p.is_file():
                h.update(p.name.encode())
                h.update(sha256_file(p).encode())
        return "photos:" + h.hexdigest()
    if t == "apple_books":
        key = f"{source.get('title', '').strip().lower()}|{source.get('author', '').strip().lower()}"
        return "apple_books:" + hashlib.sha256(key.encode()).hexdigest()
    if t == "sim":
        return "sim:" + hashlib.sha256(repr(sorted(source.items())).encode()).hexdigest()
    raise BookcapError(f"unknown source type {t}")


_REPORTED_DAMAGED: set[Path] = set()  # each unreadable manifest is reported once per process


def all_books(cfg: Config) -> list[Book]:
    """Every book in the workspace. A book whose manifest.json can't be read (damaged outside bookcap: a sync
    tool, a disk error) is left out with a warning naming it, so the other books still work."""
    out: list[Book] = []
    if not cfg.books_dir.exists():
        return out
    for d in sorted(cfg.books_dir.iterdir()):
        if (d / "manifest.json").exists():
            try:
                out.append(Book.open(d))
            except BookcapError:
                continue
            except (OSError, ValueError) as e:
                if d not in _REPORTED_DAMAGED:
                    _REPORTED_DAMAGED.add(d)
                    print(
                        f"warning: skipping {d.name}: its manifest.json can't be read ({type(e).__name__}: {e}). "
                        f"Restore {d / 'manifest.json'} from a backup, or move the folder out of {cfg.books_dir}.",
                        file=sys.stderr,
                    )
                continue
    return out


def find_by_fingerprint(cfg: Config, fp: str) -> Book | None:
    for b in all_books(cfg):
        if b.m["source"].get("fingerprint") == fp:
            return b
    return None


def resolve(cfg: Config, ref: str) -> Book:
    """Book by id, id prefix, or exact title."""
    books = all_books(cfg)
    exact = [b for b in books if b.book_id == ref]
    if exact:
        return exact[0]
    pref = [b for b in books if b.book_id.startswith(ref)]
    if len(pref) == 1:
        return pref[0]
    titled = [b for b in books if (b.m["source"].get("title") or "").lower() == ref.lower()]
    if len(titled) == 1:
        return titled[0]
    if len(pref) > 1 or len(titled) > 1:
        raise BookcapError(f"'{ref}' is ambiguous: {[b.book_id for b in pref or titled]}")
    raise BookcapError(f"no book matches '{ref}'")


# Options that change what a job makes. Registering the same source again with a different value is
# refused (it would otherwise be dropped silently); _CHANGE_WITH says how to change an existing book.
_INTENT_OPTIONS = ("clean_scan", "expected_printed_range", "order_file", "rtl", "capture_dpi")
_CHANGE_WITH = {
    "clean_scan": "`bookcap redo {id} --stage acquire --clean-scan`",
    "expected_printed_range": "`bookcap redo {id} --stage acquire --expected-range FIRST LAST`",
    "order_file": "`bookcap redo {id} --stage acquire --order-file FILE`",
}


def _intent_conflicts(existing: Book, options: dict) -> list[str]:
    stored = existing.m.get("options") or {}
    out = []
    for k in _INTENT_OPTIONS:
        if k in options and options[k] not in (None, False) and stored.get(k) != options[k]:
            out.append(k)
    return out


def register(
    cfg: Config, source: dict, options: dict | None = None, authorization: dict | None = None
) -> tuple[Book, bool]:
    """Create the book, or return the existing one for the same source and mode. Returns (book, created).

    A rescan of a PDF is its own job beside the preserved copy of the same file, in either order.
    Existing ids and folders are never renamed: an id is allocated only for a new job, under a lock, and
    a folder name already taken (a rescan, or another file whose digest starts the same) gets a suffix."""
    src = dict(source)
    options = options or {}
    for k in ("title", "author", "window_title"):
        v = src.get(k)
        if isinstance(v, str) and ("`" in v or any(ord(c) < 32 or ord(c) == 127 for c in v)):
            raise BookcapError(f"the {k.replace('_', ' ')} contains a backtick or a control character: {v!r}")
    if src["type"] in ("pdf", "epub", "photos"):
        src["path"] = str(Path(os.path.expanduser(src["path"])).resolve())
        if not Path(src["path"]).exists():
            raise BookcapError(f"source not found: {src['path']}")
    fp = fingerprint(src)
    src["fingerprint"] = fp
    rescan = bool(options.get("rescan"))
    with file_lock(cfg.home / "locks" / "register.lock", blocking=True):
        existing = next(
            (
                b
                for b in all_books(cfg)
                if b.m["source"].get("fingerprint") == fp and bool((b.m.get("options") or {}).get("rescan")) == rescan
            ),
            None,
        )
        if existing:
            clash = _intent_conflicts(existing, options)
            if clash:
                how = [_CHANGE_WITH[k].format(id=existing.book_id) for k in clash if k in _CHANGE_WITH]
                fixed = [k for k in clash if k not in _CHANGE_WITH]
                raise BookcapError(
                    f"{existing.book_id} is already registered for this source with different "
                    f"{', '.join(clash)}; "
                    + (f"change it with {' and '.join(how)} instead of registering again" if how else "")
                    + ("; " if how and fixed else "")
                    + (
                        f"{', '.join(fixed)} can't be changed on a registered book: move its folder "
                        f"{existing.root} out of the workspace, then register it again"
                        if fixed
                        else ""
                    )
                )
            return existing, False
        if src["type"] == "apple_books" and not (authorization and str(authorization.get("note") or "").strip()):
            raise BookcapError(
                'Apple Books capture needs an authorization note (--authorized "..."): '
                "say why capturing this title is permitted for your personal use"
            )
        title = src.get("title") or Path(src.get("path", "book")).stem
        base = f"{slugify(title)}-{fp.split(':', 1)[1][:8]}" + ("-rescan" if rescan else "")
        book_id, n = base, 1
        while (cfg.books_dir / book_id / "manifest.json").exists():
            n += 1
            book_id = f"{base}-{n}"
        b = Book.create(cfg.books_dir / book_id, book_id, src, options, authorization)
    return b, True
