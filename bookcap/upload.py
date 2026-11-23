"""Google Drive upload planning and ledger (uploads are OFF during development).

Nothing in this module talks to Google. It decides *what* would be uploaded
*where*, and keeps a resumable, verifiable ledger, so that once Jonathan
authorizes uploads a transport (the Google Drive connector driven from a
Claude session, or another tool he chooses) can be plugged in without
redesign:

* destinations: the searchable book → My Drive › Writings › Book Summaries ›
  Read Books; the approved summary → My Drive › Writings › Book Summaries;
* de-duplication: before creating, search the folder for a file whose
  `appProperties.bookcap_sha256` (or md5Checksum) equals the local file; skip if
  found;
* never overwrite: always create a new file; a name clash gets " (2)";
  existing highlight notes ("Markdown: …") and summaries are never touched;
* verify: after upload, compare Drive's md5Checksum and size with the local
  file; record the Drive id and result in the ledger;
* resume / retry: ledger states planned → uploading → verified | failed;
  `failed` and stale `uploading` entries are retried with backoff.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from .util import BookcapError, append_jsonl, md5_file, now_iso, read_jsonl, sha256_file

READ_BOOKS_PATH = "My Drive/Writings/Book Summaries/Read Books"
SUMMARIES_PATH = "My Drive/Writings/Book Summaries"
PROTECTED_NAME_PREFIXES = ("Markdown:",)   # highlight notes: never written or replaced


class Transport(Protocol):
    def find(self, folder_id: str, sha256: str, md5: str) -> dict | None: ...
    def create(self, folder_id: str, path: Path, name: str, app_properties: dict) -> dict: ...
    def metadata(self, file_id: str) -> dict: ...


def folders(cfg) -> tuple[dict, dict]:
    """Folder ids live in <workspace>/config.toml ([drive] read_books_folder_id, summaries_folder_id),
    never in the repository."""
    return ({"path": READ_BOOKS_PATH, "id": cfg.drive.get("read_books_folder_id", "")},
            {"path": SUMMARIES_PATH, "id": cfg.drive.get("summaries_folder_id", "")})


def plan(book, cfg=None) -> list[dict]:
    from .config import load_config
    READ_BOOKS_FOLDER, SUMMARIES_FOLDER = folders(cfg or load_config())
    arts = book.m.get("artifacts", {})
    items = []
    src = arts.get("searchable_pdf") or arts.get("permanent_source")
    if src and book.state in ("PDF_READY", "SUMMARY_PENDING", "COMPLETE"):
        p = Path(src["path"])
        items.append({"kind": "book", "path": str(p), "name": p.name, "folder": READ_BOOKS_FOLDER,
                      "sha256": src["sha256"], "md5": md5_file(p), "bytes": p.stat().st_size})
    s = book.m.get("summary")
    if s and s.get("status") == "production":
        p = Path(s["path"])
        items.append({"kind": "summary", "path": str(p), "name": p.name, "folder": SUMMARIES_FOLDER,
                      "sha256": sha256_file(p), "md5": md5_file(p), "bytes": p.stat().st_size})
    for it in items:
        if it["name"].startswith(PROTECTED_NAME_PREFIXES):
            raise BookcapError(f"refusing to plan an upload named like a highlight note: {it['name']}")
    return items


def ledger_path(book) -> Path:
    return book.root / "uploads.jsonl"


def ledger_state(book) -> dict[str, dict]:
    st: dict[str, dict] = {}
    for r in read_jsonl(ledger_path(book)):
        st[r["sha256"]] = r
    return st


def execute(book, transport: Transport, cfg, authorized: bool) -> list[dict]:
    """Run planned uploads through `transport`. Refuses unless uploads are enabled
    in config.toml AND the caller passes authorized=True for this run."""
    if not cfg.uploads_enabled or not authorized:
        raise BookcapError("uploads are disabled: set uploads_enabled = true in config.toml and pass --i-authorize-upload")
    done = ledger_state(book)
    out = []
    for it in plan(book, cfg):
        prev = done.get(it["sha256"])
        if prev and prev["status"] == "verified":
            out.append(prev)
            continue
        found = transport.find(it["folder"]["id"], it["sha256"], it["md5"])
        if found:
            rec = {**it, "status": "verified", "drive_id": found["id"], "note": "already present", "at": now_iso()}
            append_jsonl(ledger_path(book), rec)
            out.append(rec)
            continue
        append_jsonl(ledger_path(book), {**it, "status": "uploading", "at": now_iso()})
        created = transport.create(it["folder"]["id"], Path(it["path"]), it["name"],
                                   {"bookcap_sha256": it["sha256"], "bookcap_book_id": book.book_id})
        meta = transport.metadata(created["id"])
        ok = meta.get("md5Checksum") == it["md5"] and int(meta.get("size", -1)) == it["bytes"]
        rec = {**it, "status": "verified" if ok else "failed", "drive_id": created["id"], "at": now_iso(),
               "remote_md5": meta.get("md5Checksum"), "remote_size": meta.get("size")}
        append_jsonl(ledger_path(book), rec)
        out.append(rec)
    return out
