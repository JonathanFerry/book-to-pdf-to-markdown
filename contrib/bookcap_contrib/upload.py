"""Google Drive upload planning and ledger (uploads are OFF during development).

Nothing in this module talks to Google. It decides *what* would be uploaded
*where*, and keeps a resumable, verifiable ledger, so that once the operator
authorizes uploads a transport (the Google Drive connector driven from a
Claude session, or another tool you choose) can be plugged in without
redesign:

* destinations: two Drive folders set in <workspace>/config.toml [drive], one for the searchable
  book and one for the approved summary;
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

from bookcap.util import BookcapError, append_jsonl, md5_file, now_iso, read_jsonl, sha256_file

# Labels for the two folders in plans and messages; config.toml [drive] can name the real paths.
READ_BOOKS_PATH = "Read Books"
SUMMARIES_PATH = "Book Summaries"
PROTECTED_NAME_PREFIXES = ("Markdown:",)  # highlight notes: never written or replaced


class Transport(Protocol):
    def find(self, folder_id: str, sha256: str, md5: str) -> dict | None: ...
    def create(self, folder_id: str, path: Path, name: str, app_properties: dict) -> dict: ...
    def metadata(self, file_id: str) -> dict: ...


def folders(cfg) -> tuple[dict, dict]:
    """Folder ids (and, optionally, their paths for display) live in <workspace>/config.toml ([drive]
    read_books_folder_id, summaries_folder_id, read_books_folder_path, summaries_folder_path), never in
    the repository."""
    d = cfg.drive
    return (
        {"path": d.get("read_books_folder_path", READ_BOOKS_PATH), "id": d.get("read_books_folder_id", "")},
        {"path": d.get("summaries_folder_path", SUMMARIES_PATH), "id": d.get("summaries_folder_id", "")},
    )


MIME = {".pdf": "application/pdf", ".epub": "application/epub+zip", ".md": "text/markdown"}


def _approved_file(book, kind: str, p: Path) -> Path:
    """An approved file that is still on this Mac, or a clear error naming it."""
    if not p.is_file():
        slimmed = (
            " slim.py moves a book's files to the Mac Trash once its PDF is on Drive (drive_pdf.json names the "
            "Drive copy), so there is nothing left to upload from here."
            if (book.root / "drive_pdf.json").exists()
            else " Put the approved file back (unchanged) to plan its upload."
        )
        raise BookcapError(f"{book.book_id}: the approved {kind} file is no longer here: {p}.{slimmed}")
    return p


def plan(book, cfg=None) -> list[dict]:
    """The two permanent files of an approved book, with their Drive names and destinations.
    Nothing else is ever planned: no source text, analysis, QC file, image or highlight note."""
    from bookcap.config import load_config

    READ_BOOKS_FOLDER, SUMMARIES_FOLDER = folders(cfg or load_config())
    arts = book.m.get("artifacts", {})
    appr = book.m.get("approval") or {}
    names = appr.get("names") or {}
    items = []
    src = arts.get("searchable_pdf") or arts.get("permanent_source")
    if src and book.state in ("APPROVED", "COMPLETE") and appr:
        p = _approved_file(book, "book", Path(src["path"]))
        items.append(
            {
                "kind": "book",
                "path": str(p),
                "name": names.get("book", p.name),
                "folder": READ_BOOKS_FOLDER,
                "sha256": src["sha256"],
                "md5": md5_file(p),
                "bytes": p.stat().st_size,
                "mime": MIME.get(p.suffix.lower(), "application/octet-stream"),
            }
        )
    s = book.m.get("summary")
    if s and s.get("status") == "production" and appr:
        p = _approved_file(book, "summary", Path(s["path"]))
        items.append(
            {
                "kind": "summary",
                "path": str(p),
                "name": names.get("summary", p.name),
                "folder": SUMMARIES_FOLDER,
                "sha256": sha256_file(p),
                "md5": md5_file(p),
                "bytes": p.stat().st_size,
                "mime": "text/markdown",
            }
        )
    for it in items:
        if it["name"].startswith(PROTECTED_NAME_PREFIXES):
            raise BookcapError(f"refusing to plan an upload named like a highlight note: {it['name']}")
    return items


def plan_notes(book, cfg, items: list[dict]) -> list[str]:
    """Why `plan` left something out (or everything): printed with the plan so an empty plan is never silent."""
    bid, notes = book.book_id, []
    arts = book.m.get("artifacts", {})
    if book.state not in ("APPROVED", "COMPLETE") or not book.m.get("approval"):
        notes.append(
            f"only approved books are planned: {bid} is {book.state}; run `bin/bookcap produce {bid}`, "
            f'then `bin/bookcap approve {bid} --note "…"`'
        )
    elif not (arts.get("searchable_pdf") or arts.get("permanent_source")):
        notes.append(f"{bid} has no PDF or kept source to upload")
    elif not any(it["kind"] == "summary" for it in items):
        notes.append(f"{bid} has no production summary, so only the book file is planned")
    done = ledger_state(book)
    if items and all((done.get(it["sha256"]) or {}).get("status") == "verified" for it in items):
        notes.append("everything planned is already uploaded and verified (see the ledger)")
    for it in items:
        if not it["folder"]["id"]:
            notes.append(f"no Drive folder id for {it['folder']['path']!r}: set it under [drive] in config.toml")
    if not cfg.uploads_enabled:
        notes.append("uploads are off: uploads_enabled = false in config.toml")
    return list(dict.fromkeys(notes))


def _gate(book, cfg, authorized: bool) -> None:
    if not cfg.uploads_enabled or not authorized:
        raise BookcapError(
            "uploads are disabled: set uploads_enabled = true in config.toml and pass --i-authorize-upload"
        )
    if book.state not in ("APPROVED", "COMPLETE"):
        raise BookcapError(f"{book.book_id} is {book.state}: only an approved book can be uploaded (`bookcap approve`)")
    appr = book.m["approval"]
    s = book.m["summary"]
    if sha256_file(s["path"]) != appr["summary_sha256"]:
        raise BookcapError(
            "the summary changed after approval; approval is void — rerun quality control and approve again"
        )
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
        reqs.append(
            {
                **it,
                "status": "to upload",
                "duplicate_check": {"search_files": f"title = '{it['name']}' and parentId = '{it['folder']['id']}'"},
                "create_file": {
                    "title": it["name"],
                    "parentId": it["folder"]["id"],
                    "contentMimeType": it["mime"],
                    "base64Content": f"sha256:{it['sha256']}:{Path(it['path']).resolve()}",
                    "disableConversionToGoogleType": True,
                },
                "then": f"get_file_metadata(fileId) and confirm name/parent; download_file_content(fileId) to a "
                f"distinct local verification file; bookcap upload record {book.book_id} --kind {it['kind']} "
                f"--drive-id <id> --size <fileSize> --remote-parent {it['folder']['id']} "
                f"--remote-name <exact expected name> --downloaded-copy <downloaded file> "
                f"[--md5 <md5Checksum>] (never pass local source as downloaded copy)",
            }
        )
        append_jsonl(ledger_path(book), {**it, "status": "planned", "at": now_iso()})
    out = {"book_id": book.book_id, "prepared": now_iso(), "requests": reqs}
    from bookcap.util import atomic_write_json

    atomic_write_json(book.root / "production" / "upload-requests.json", out)
    return out


def record(
    book,
    cfg,
    kind: str,
    drive_id: str,
    md5: str | None,
    size: int,
    sha256: str | None = None,
    downloaded_copy: str | Path | None = None,
    remote_parent: str | None = None,
    remote_name: str | None = None,
) -> dict:
    """Record remote verification only after the operator fetches the actual bytes from Drive.

    The supplied checksum and size alone are not evidence. Independently hash the
    downloaded copy, and require its claimed parent/name to match the upload plan.
    The operator remains responsible for downloading exactly `drive_id`: the
    standalone pipeline cannot authenticate against the Drive connector itself.
    """
    items = {it["kind"]: it for it in plan(book, cfg)}
    if kind not in items:
        raise BookcapError(f"nothing of kind {kind!r} is planned for {book.book_id}")
    it = items[kind]
    if not drive_id or not downloaded_copy or not remote_parent or not remote_name:
        raise BookcapError(
            "remote verification requires --drive-id, --downloaded-copy (fetched from that ID), --remote-parent and --remote-name"
        )
    if remote_parent != it["folder"]["id"] or remote_name != it["name"]:
        raise BookcapError("remote parent/name do not match the approved upload destination")
    copy = Path(downloaded_copy).expanduser().resolve()
    original = Path(it["path"]).resolve()
    if not copy.is_file() or copy == original:
        raise BookcapError("verification requires a distinct file downloaded back from Drive")
    actual_sha, actual_size = sha256_file(copy), copy.stat().st_size
    if actual_sha != it["sha256"] or actual_size != it["bytes"]:
        raise BookcapError("downloaded Drive file bytes do not match the approved local file")
    if sha256 and sha256.lower() != actual_sha:
        raise BookcapError("supplied remote SHA-256 does not match the downloaded file")
    if md5 and md5.lower() != md5_file(copy):
        raise BookcapError("supplied remote MD5 does not match the downloaded file")
    ok = int(size) == actual_size and actual_sha == it["sha256"]
    rec = {
        **it,
        "status": "verified" if ok else "failed",
        "drive_id": drive_id,
        "remote_md5": md5,
        "remote_sha256": actual_sha,
        "remote_size": int(size),
        "remote_parent": remote_parent,
        "remote_name": remote_name,
        "verification": "downloaded-byte-sha256",
        "at": now_iso(),
    }
    append_jsonl(ledger_path(book), rec)
    st = ledger_state(book)
    if (
        ok
        and all(st.get(x["sha256"], {}).get("status") == "verified" for x in items.values())
        and book.state == "APPROVED"
    ):
        book.transition("COMPLETE", "both permanent files uploaded and verified")
    book.save()
    if not ok:
        raise BookcapError(
            f"upload verification failed for {kind}: Drive {md5 or sha256}/{size} vs local {it['md5']}/{it['bytes']}"
        )
    return rec


def ledger_path(book) -> Path:
    return book.root / "uploads.jsonl"


def ledger_state(book) -> dict[str, dict]:
    st: dict[str, dict] = {}
    for r in read_jsonl(ledger_path(book)):
        st[r["sha256"]] = r
    return st


def _remote_metadata_matches(meta: dict, it: dict, drive_id: str) -> bool:
    """Verify a Drive metadata response before trusting existing or new files."""
    if not isinstance(meta, dict):
        return False
    parents = meta.get("parents") or meta.get("parentId") or []  # Drive API | Drive connector field names
    if isinstance(parents, str):
        parents = [parents]
    name = meta.get("name", meta.get("title"))
    size = meta.get("size", meta.get("fileSize"))
    return (
        meta.get("id") == drive_id
        and it["folder"]["id"] in parents
        and name == it["name"]
        and meta.get("md5Checksum") == it["md5"]
        and int(size or -1) == it["bytes"]
    )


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
            meta = transport.metadata(found["id"])
            if not _remote_metadata_matches(meta, it, found["id"]):
                raise BookcapError(
                    "found a possible remote duplicate but its metadata did not verify; manual review required"
                )
            rec = {
                **it,
                "status": "verified",
                "drive_id": found["id"],
                "note": "already present; metadata verified",
                "at": now_iso(),
            }
            append_jsonl(ledger_path(book), rec)
            out.append(rec)
            continue
        append_jsonl(ledger_path(book), {**it, "status": "uploading", "at": now_iso()})
        created = transport.create(
            it["folder"]["id"],
            Path(it["path"]),
            it["name"],
            {"bookcap_sha256": it["sha256"], "bookcap_book_id": book.book_id},
        )
        meta = transport.metadata(created["id"])
        ok = _remote_metadata_matches(meta, it, created["id"])
        rec = {
            **it,
            "status": "verified" if ok else "failed",
            "drive_id": created["id"],
            "at": now_iso(),
            "remote_md5": meta.get("md5Checksum"),
            "remote_size": meta.get("size"),
        }
        append_jsonl(ledger_path(book), rec)
        out.append(rec)
    st = ledger_state(book)
    if out and all(st.get(r["sha256"], {}).get("status") == "verified" for r in out) and book.state == "APPROVED":
        book.transition("COMPLETE", "both permanent files uploaded and verified")
    return out
