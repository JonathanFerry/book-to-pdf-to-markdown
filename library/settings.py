"""Local settings shared by library/ and highlights/: where your notes, data and Drive folders are.

Read from <workspace>/library.toml, which stays outside Git (it holds your paths, Drive ids and
per-book lists). <workspace> is $BOOKCAP_HOME, else the folder next to this repository named
"workspace" (the same one bookcap uses). Every key is optional; see docs/LIBRARY.md.
"""
from __future__ import annotations

import os
import pathlib
import tomllib

import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from bookcap.config import workspace_root  # noqa: E402  (one definition of the workspace)

WORKSPACE = workspace_root()
FILE = WORKSPACE / "library.toml"
_c = tomllib.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}


def _path(key: str, default) -> pathlib.Path:
    return pathlib.Path(os.path.expanduser(str(_c.get(key, default))))


def tilde(p: pathlib.Path) -> str:
    """p with the home folder written as ~ (for paths printed into generated files)."""
    home = str(pathlib.Path.home())
    s = str(p)
    return "~" + s[len(home):] if s.startswith(home) else s


NOTES = _path("notes_root", WORKSPACE / "notes")                 # source/ (Book List export), highlight notes, reports/
HIGHLIGHT_NOTES = _path("highlight_notes", NOTES / "highlight-notes")   # the installed highlight notes
INVENTORY_CSV = _path("inventory_csv", NOTES.parent / "inventory.csv")   # Apple Books inventory export
HIGHLIGHTS_DATA = _path("highlights_data", NOTES / "highlights-data")   # hand-approved fixes and lists (*.json, *.tsv)
LIBRARY_META = _path("library_meta", NOTES / "library-meta")      # hand-made per-book theses and index entries
BOOKS = pathlib.Path(os.environ.get("LIBRARY_WORKSPACE", _path("books", WORKSPACE / "books")))  # bookcap records
DRIVE_LIBRARY = _path("drive_library", WORKSPACE / "drive" / "library")  # the library folder, via Google Drive for desktop
DRIVE_PDFS = _path("drive_pdfs", WORKSPACE / "drive" / "pdfs")          # the book PDFs on Drive
CACHE = _path("cache", pathlib.Path.home() / "Library/Caches/book-library")
DRIVE_FOLDER_ID = _c.get("drive_folder_id", "")
MASTER_ID = _c.get("master_id", "")
OWNER = _c.get("owner", "the reader")
EXCLUDE: dict[str, str] = _c.get("exclude", {})                  # bookcap record -> why it is left out of the library
SHEET_TITLE: dict[str, str] = _c.get("sheet_title", {})          # bookcap record -> its Book List title, where they differ
STRUCTURE_OK: dict[str, str] = _c.get("structure_ok", {})        # exact CHECK line -> why it was checked and is fine
SUPPLEMENTAL = _c.get("supplemental_script", "")                # optional: script that builds Part C of the master file
GDOC_BOOK: dict = _c.get("gdoc_book", {})                        # optional: one book whose highlights come from a Google Doc export
OUTSIDE_EXTRACTOR: set[str] = set(_c.get("outside_extractor", []))  # highlight notes made by hand, not extract_books.py
