"""Local settings shared by contrib/library/ and contrib/highlights/: where your notes, data and Drive folders are.

Read from <workspace>/library.toml, which stays outside Git (it holds your paths, Drive ids and
per-book lists). <workspace> is $BOOKCAP_HOME, else the folder next to this repository named
"workspace" (the same one bookcap uses). Every key is optional; see docs/LIBRARY.md.

The wording of the generated library files comes from a text template: <workspace>/library-text.toml if it
exists (or the file library.toml's text_template names), else library-text.example.toml next to this file.
"""

from __future__ import annotations

import os
import pathlib
import string
import sys
import tomllib

REPO = pathlib.Path(__file__).resolve().parents[2]  # contrib/library/ -> the repository
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from bookcap.config import load_config, workspace_root  # noqa: E402  (one definition of the workspace)

WORKSPACE = workspace_root()
FILE = WORKSPACE / "library.toml"
_c = tomllib.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}


def _path(key: str, default) -> pathlib.Path:
    return pathlib.Path(os.path.expanduser(str(_c.get(key, default))))


def _optional_path(key: str) -> pathlib.Path | None:
    """A path setting with no default: None when library.toml doesn't set it (or sets it to "")."""
    v = str(_c.get(key, "") or "")
    return pathlib.Path(os.path.expanduser(v)) if v else None


def tilde(p: pathlib.Path) -> str:
    """p with the home folder written as ~ (for paths printed into generated files)."""
    home = str(pathlib.Path.home())
    s = str(p)
    return "~" + s[len(home) :] if s.startswith(home) else s


NOTES = _path("notes_root", WORKSPACE / "notes")  # source/ (Book List export), highlight notes, reports/
HIGHLIGHT_NOTES = _path("highlight_notes", NOTES / "highlight-notes")  # the installed highlight notes
INVENTORY_CSV = _path("inventory_csv", NOTES.parent / "inventory.csv")  # Apple Books inventory export
HIGHLIGHTS_DATA = _path("highlights_data", NOTES / "highlights-data")  # hand-approved fixes and lists (*.json, *.tsv)
LIBRARY_META = _path("library_meta", NOTES / "library-meta")  # hand-made per-book theses and index entries
BOOKS = pathlib.Path(os.environ.get("LIBRARY_WORKSPACE", _path("books", WORKSPACE / "books")))  # bookcap records
DRIVE_LIBRARY = _path(
    "drive_library", WORKSPACE / "drive" / "library"
)  # the library folder, via Google Drive for desktop
DRIVE_PDFS = _path("drive_pdfs", WORKSPACE / "drive" / "pdfs")  # the book PDFs on Drive
CACHE = _path("cache", WORKSPACE / "library-cache")  # build output and search index: throwaway, rebuilt as needed
# Optional inputs of the new-book checks (contrib/highlights/new_book_checks.py); the checks that need one are
# skipped, and say so, when it is not set.
SIDELOADED_BOOKS = _optional_path("sideloaded_books")  # copies of side-loaded books (<asset id>/ folders)
IMAGE_HIGHLIGHT_ROWS = _optional_path("image_highlight_rows")  # TSV of picture highlights already written up
TOC_BASELINE = _optional_path("toc_baseline")  # JSON of chapter headings already checked against contents
DRIVE_FOLDER_ID = _c.get("drive_folder_id", "")
MASTER_ID = _c.get("master_id", "")
OWNER = _c.get("owner", "the reader")
EXCLUDE: dict[str, str] = _c.get("exclude", {})  # bookcap record -> why it is left out of the library
SHEET_TITLE: dict[str, str] = _c.get("sheet_title", {})  # bookcap record -> its Book List title, where they differ
STRUCTURE_OK: dict[str, str] = _c.get("structure_ok", {})  # exact CHECK line -> why it was checked and is fine
REVIEW_OK: dict[str, str] = _c.get("review_ok", {})  # bookcap record stopped at NEEDS_REVIEW -> why it is fine
# bookcap record -> PDF pages before its first section to keep in the library anyway (build_library.py flags them)
KEEP_FRONT: dict[str, list[int]] = _c.get("keep_front", {})
SUPPLEMENTAL = _c.get("supplemental_script", "")  # optional: script that builds Part C of the master file
GDOC_BOOK: dict = _c.get("gdoc_book", {})  # optional: one book whose highlights come from a Google Doc export
OUTSIDE_EXTRACTOR: set[str] = set(_c.get("outside_extractor", []))  # highlight notes made by hand, not extract_books.py


def _drive_folder(path: pathlib.Path) -> str:
    """A Drive for desktop path as its Drive folder ("My Drive/A/B"), else just the folder's name."""
    parts = path.parts
    return "/".join(parts[parts.index("My Drive") :]) if "My Drive" in parts else path.name


BOOK_FILE_PREFIX = _c.get("book_file_prefix", "Markdown: ")  # Drive names of the book files start with this
MASTER_NAME = _c.get("master_name", f"{BOOK_FILE_PREFIX}Book Summaries")  # Drive name of the master file
NOTES_SKIP_DIRS: list[str] = list(_c.get("notes_skip_dirs", []))  # folders under notes_root not searched for notes
# Drive folder of the library: config.toml [drive] summaries_folder_path, else the mount's folder
LIBRARY_FOLDER = load_config(WORKSPACE).drive.get("summaries_folder_path") or _drive_folder(DRIVE_LIBRARY)
SUMMARIES_DOC = _path("summaries_doc", NOTES / "archive/source/Book Summaries.md")  # older notes, read by the extractor
DRIVE_PDFS_FOLDER = _c.get("drive_pdfs_folder") or _drive_folder(DRIVE_PDFS)  # recorded in drive_pdf.json

_TEXT_FILE = _path("text_template", WORKSPACE / "library-text.toml")
TEXT_FILE = _TEXT_FILE if _TEXT_FILE.exists() else pathlib.Path(__file__).with_name("library-text.example.toml")
TEXT: dict[str, str] = tomllib.loads(TEXT_FILE.read_text(encoding="utf-8"))


def text(key: str, **values) -> str:
    """One passage of the text template, with its $placeholders filled in (owner is always available)."""
    if key not in TEXT:
        sys.exit(f"{TEXT_FILE}: missing '{key}' (see library-text.example.toml)")
    return string.Template(TEXT[key]).substitute({"owner": OWNER, **values})
