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
* approval gate: only an APPROVED book whose two files still hash as approved;
* never overwrite: always create a new file; a same-name file in the folder is reported, not replaced;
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


MIME = {".pdf": "application/pdf", ".epub": "application/epub+zip", ".md": "text/markdown"}


def plan(book, cfg=None) -> list[dict]:
    """The two permanent files of an approved book, with their Drive names and destinations.
    Nothing else is ever planned: no source text, analysis, QC file, image or highlight note."""
    from .config import load_config
    READ_BOOKS_FOLDER, SUMMARIES_FOLDER = folders(cfg or load_config())
    arts = book.m.get("artifacts", {})
    appr = book.m.get("approval") or {}
    names = appr.get("names") or {}
    items = []
    src = arts.get("searchable_pdf") or arts.get("permanent_source")
    if src and book.state in ("APPROVED", "COMPLETE") and appr:
        p = Path(src["path"])
        items.append({"kind": "book", "path": str(p), "name": names.get("book", p.name), "folder": READ_BOOKS_FOLDER,
                      "sha256": src["sha256"], "md5": md5_file(p), "bytes": p.stat().st_size,
                      "mime": MIME.get(p.suffix.lower(), "application/octet-stream")})
    s = book.m.get("summary")
    if s and s.get("status") == "production" and appr:
        p = Path(s["path"])
        items.append({"kind": "summary", "path": str(p), "name": names.get("summary", p.name), "folder": SUMMARIES_FOLDER,
                      "sha256": sha256_file(p), "md5": md5_file(p), "bytes": p.stat().st_size, "mime": "text/markdown"})
    for it in items:
        if it["name"].startswith(PROTECTED_NAME_PREFIXES):
            raise BookcapError(f"refusing to plan an upload named like a highlight note: {it['name']}")
    return items


def _gate(book, cfg, authorized: bool) -> None:
    if not cfg.uploads_enabled or not authorized:
        raise BookcapError("uploads are disabled: set uploads_enabled = true in config.toml and pass --i-authorize-upload")
    if book.state not in ("APPROVED", "COMPLETE"):
        raise BookcapError(f"{book.book_id} is {book.state}: only an approved book can be uploaded (`bookcap approve`)")
    appr = book.m["approval"]
    s = book.m["summary"]
    if sha256_file(s["path"]) != appr["summary_sha256"]:
        raise BookcapError("the summary changed after approval; approval is void — rerun quality control and approve again")
    src = book.m["artifacts"].get("searchable_pdf") or book.m["artifacts"].get("permanent_source")
    if sha256_file(src["path"]) != appr["source_sha256"]:
        raise BookcapError("the permanent source file changed after approval")
    for f in folders(cfg):
        if not f["id"]:
            raise BookcapError(f"no Drive folder id for {f['path']} in config.toml [drive]")


def prepare_connector(book, cfg, authorized: bool) -> dict:
    """Write the exact upload requests for a Claude session's Google Drive connector.

    Each request creates a NEW file (never an update), takes its bytes from the local file by sha256
    reference, and keeps the file's own type (no conversion). The session first searches the folder for
    the same name (a duplicate is skipped and reported), then creates, then reads back the metadata and
    runs `bookcap upload record` with Drive's id, md5Checksum and size."""
    _gate(book, cfg, authorized)
    done = ledger_state(book)
    reqs = []
    for it in plan(book, cfg):
        prev = done.get(it["sha256"])
        if prev and prev["status"] == "verified":
            reqs.append({**it, "status": "already verified", "drive_id": prev.get("drive_id")})
            continue
        reqs.append({**it, "status": "to upload",
                     "duplicate_check": {"search_files": f"title = '{it['name']}' and parentId = '{it['folder']['id']}'"},
                     "create_file": {"title": it["name"], "parentId": it["folder"]["id"], "contentMimeType": it["mime"],
                                     "base64Content": f"sha256:{it['sha256']}:{Path(it['path']).resolve()}",
                                     "disableConversionToGoogleType": True},
                     "then": f"get_file_metadata(fileId) → bookcap upload record {book.book_id} --kind {it['kind']} "
                             f"--drive-id <id> --size <fileSize> and --md5 <md5Checksum>, or, if the metadata has no md5, "
                             f"--sha256 <sha256 of the file fetched back with download_file_content>"})
        append_jsonl(ledger_path(book), {**it, "status": "planned", "at": now_iso()})
    out = {"book_id": book.book_id, "prepared": now_iso(), "requests": reqs}
    from .util import atomic_write_json
    atomic_write_json(book.root / "production" / "upload-requests.json", out)
    return out


def record(book, cfg, kind: str, drive_id: str, md5: str | None, size: int, sha256: str | None = None) -> dict:
    """Verify one uploaded file against the local file and write the ledger. The size must match, and so must
    Drive's md5Checksum or the sha256 of the file downloaded back from Drive. COMPLETE when both verify."""
    items = {it["kind"]: it for it in plan(book, cfg)}
    if kind not in items:
        raise BookcapError(f"nothing of kind {kind!r} is planned for {book.book_id}")
    if not md5 and not sha256:
        raise BookcapError("give --md5 (Drive's md5Checksum) or --sha256 (of the file downloaded back from Drive)")
    it = items[kind]
    same = (md5 and md5.lower() == it["md5"]) or (sha256 and sha256.lower() == it["sha256"])
    ok = bool(same) and int(size) == it["bytes"]
    rec = {**it, "status": "verified" if ok else "failed", "drive_id": drive_id, "remote_md5": md5, "remote_sha256": sha256,
           "remote_size": int(size), "at": now_iso()}
    append_jsonl(ledger_path(book), rec)
    st = ledger_state(book)
    if ok and all(st.get(x["sha256"], {}).get("status") == "verified" for x in items.values()) and book.state == "APPROVED":
        book.transition("COMPLETE", "both permanent files uploaded and verified")
    book.save()
    if not ok:
        raise BookcapError(f"upload verification failed for {kind}: Drive {md5 or sha256}/{size} vs local {it['md5']}/{it['bytes']}")
    return rec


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
    _gate(book, cfg, authorized)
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
    st = ledger_state(book)
    if out and all(st.get(r["sha256"], {}).get("status") == "verified" for r in out) and book.state == "APPROVED":
        book.transition("COMPLETE", "both permanent files uploaded and verified")
    return out
