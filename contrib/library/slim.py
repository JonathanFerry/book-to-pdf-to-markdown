"""Slim finished books in the bookcap workspace down to what the library build needs.

A book is slimmed only when it is finished (PDF_READY or later) and its searchable PDF is in the Drive PDF folder
(library.toml drive_pdfs): one file there with the same byte size and the same SHA-256, read through the Drive mount.
--size-only skips the SHA-256 check (faster, but a different file of the same size would pass). Kept per book: every top-level *.json / *.jsonl
(manifest.json, pages.json, ...), output/*.json (structure.json, validation.json, ...), an EPUB book's
"Full Text draft - *.md" (the library build reads its text from it), production/ (trial summaries) and a new
drive_pdf.json naming the Drive PDF. Everything else (page images, OCR, review renders,
QA files, work files, source copies, local PDFs) goes to the Mac trash with /usr/bin/trash, never deleted.

  python3 slim.py                       # dry run: what would go, per book, and the total
  python3 slim.py --book <record> --apply   # one book (add-book uses this after its upload); a record name,
                                            # or a prefix that fits only one record
  python3 slim.py --all --apply         # every finished book
  also: books/.archive (old superseded records) with --archive --apply

Held books (manifest options.drive_hold) and records with no Drive PDF are never touched. bookcap treats a book
with drive_pdf.json as slimmed and leaves it as it is (`run` says so; `redo` and the like refuse).
"""

import argparse
import contextlib
import datetime
import hashlib
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "library"))
import settings as S  # noqa: E402

from bookcap.manifest import TERMINAL_OK, drive_file_kind  # noqa: E402  (TERMINAL_OK: a finished book's states)
from bookcap.util import BookcapError, atomic_write_text, file_lock  # noqa: E402

W = S.BOOKS
DRIVE_PDFS = S.DRIVE_PDFS
LOG = W.parent / "SLIMMED.md"
KEEP_DIRS = {"production"}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def size(p):
    p = pathlib.Path(p)
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def plain_pdf(rec):
    """The book's current PDF: the one manifest.json names (what was uploaded), else the un-numbered output PDF."""
    mp = (json.load(open(W / rec / "manifest.json")).get("pdf") or {}).get("path")
    if mp and pathlib.Path(mp).is_file():
        return pathlib.Path(mp)
    pdfs = [p for p in sorted((W / rec / "output").glob("*.pdf")) if not p.stem.rstrip(")").split("(r")[-1].isdigit()]
    return pdfs[0] if pdfs else None


def drive_by_size():
    if not DRIVE_PDFS.is_dir():
        sys.exit(f"Drive folder not found: {DRIVE_PDFS} (is Google Drive for desktop running?)")
    m = {}
    for f in DRIVE_PDFS.iterdir():
        if f.suffix.lower() in (".pdf", ".epub"):
            m.setdefault(f.stat().st_size, []).append(f.name)
    return m


def library_inputs(rec):
    """Files in output/ besides *.json that the library build reads: an EPUB book's page-marked Markdown
    (build_library.draft_markdown). A PDF, photo or Apple Books book needs only pages.json, output/*.json and
    its PDF, which after slimming is read from Drive (drive_pdf.json)."""
    man = json.load(open(W / rec / "manifest.json"))
    if (man.get("source") or {}).get("type") != "epub":
        return set()
    keep = set((W / rec / "output").glob("Full Text draft - *.md"))
    art = ((man.get("artifacts") or {}).get("full_text_draft") or {}).get("path")
    if art:
        keep.add(pathlib.Path(art))
    return keep


def victims(rec):
    """Paths to trash for one book (everything not needed by the library build)."""
    out = []
    needed = library_inputs(rec)
    for p in sorted((W / rec).iterdir()):
        if p.is_file():
            if p.suffix in (".json", ".jsonl") or p.name == "lock":
                continue
            out.append(p)
        elif p.name in KEEP_DIRS:
            continue
        elif p.name == "output":
            out += [q for q in sorted(p.iterdir()) if not (q.is_file() and (q.suffix == ".json" or q in needed))]
        else:
            out.append(p)
    return out


def select(recs, wanted):
    """The records --book names: each argument is a record name, or a prefix of exactly one record name. Any
    argument that fits no record, or several, stops the run before anything is touched."""
    out, problems = [], []
    for b in wanted:
        hit = [b] if b in recs else [r for r in recs if r.startswith(b)]
        if len(hit) == 1:
            out.append(hit[0])
        elif not hit:
            problems.append(f"no record matches {b}")
        else:
            problems.append(f"{b} fits {len(hit)} records ({', '.join(hit)}); give the full record name")
    if problems:
        sys.exit("\n".join(problems) + "\nnothing was trashed")
    return sorted(set(out))


def plan(rec, by_size, verify):
    man = json.load(open(W / rec / "manifest.json"))
    if (man.get("options") or {}).get("drive_hold"):
        return None, "held off Drive"
    if man.get("state") not in TERMINAL_OK:
        return None, f"not finished (state {man.get('state')})"
    if (W / rec / "drive_pdf.json").exists():
        return victims(rec), "already slimmed" if not victims(rec) else "slimmed before; leftovers"
    pdf = plain_pdf(rec)
    if not pdf:
        return None, "no local PDF and no drive_pdf.json"
    names = by_size.get(pdf.stat().st_size, [])
    if len(names) != 1:
        return None, f"Drive match by size: {len(names)} files"
    if verify and sha(DRIVE_PDFS / names[0]) != sha(pdf):
        return None, f"SHA-256 differs from Drive copy {names[0]}"
    return victims(rec), names[0]


def main():
    ap = argparse.ArgumentParser(description="Trim finished books whose PDF is on Drive (dry run unless --apply).")
    ap.add_argument(
        "--book", nargs="*", default=[], help="records to slim (a prefix is enough when it fits only one record)"
    )
    ap.add_argument("--all", action="store_true", help="every finished book")
    ap.add_argument("--archive", action="store_true", help="also books/.archive")
    ap.add_argument(
        "--size-only",
        action="store_true",
        help="match the Drive PDF by byte size alone, without comparing SHA-256 (faster, less safe)",
    )
    ap.add_argument("--verify", action="store_true", help=argparse.SUPPRESS)  # the default now; kept for old callers
    ap.add_argument("--apply", action="store_true", help="move what would go to the Mac trash")
    a = ap.parse_args()
    if a.apply and not (a.all or a.book or a.archive):
        ap.error("--apply needs --all, --book <record> or --archive: nothing was trashed")
    if not W.is_dir():
        sys.exit(f"bookcap books folder not found: {W} (library.toml books, or BOOKCAP_HOME)")
    recs = sorted(r for r in os.listdir(W) if (W / r / "manifest.json").exists())
    if a.book:
        recs = select(recs, a.book)
    by_size = drive_by_size()
    total, trashed, done, skipped, log = 0, 0, 0, [], []
    for rec in recs:
        with contextlib.ExitStack() as hold:
            if a.apply:  # bookcap's own lock on the book: no bookcap command changes it while it is slimmed
                try:
                    hold.enter_context(file_lock(W / rec / "lock"))
                except BookcapError:
                    skipped.append((rec, "a bookcap command is working on it; run slim.py again when it is done"))
                    continue
            try:
                vs, why = plan(rec, by_size, not a.size_only)
            except (OSError, ValueError) as e:  # a damaged manifest.json: leave the book alone
                vs, why = None, f"manifest.json could not be read ({type(e).__name__}: {e})"
            if vs is None:
                skipped.append((rec, why))
                continue
            n = sum(size(v) for v in vs)
            total += n
            print(f"{n / 1e9:6.2f} GB  {rec}  ->  {why}")
            if a.apply and (a.all or a.book):
                marker = W / rec / "drive_pdf.json"
                fresh = not marker.exists()
                if fresh:  # written whole or not at all: a half-written marker would read as "already slimmed"
                    pdf = plain_pdf(rec)
                    marker_data = {
                        "name": why,
                        "size": pdf.stat().st_size,
                        "sha256": sha(pdf),
                        "folder": S.DRIVE_PDFS_FOLDER,
                        "slimmed": datetime.date.today().isoformat(),
                    }
                    atomic_write_text(marker, json.dumps(marker_data, indent=1))
                if vs:
                    subprocess.run(["/usr/bin/trash", *map(str, vs)], check=True)
                trashed += n
                done += 1
                where = f"{drive_file_kind(why)} on Drive as {why}" if fresh else why
                log.append(f"- {rec}: {n / 1e9:.2f} GB ({len(vs)} items) → Mac trash; {where}")
    if a.archive:
        arc = W / ".archive"
        if arc.exists():
            n = size(arc)
            total += n
            print(f"{n / 1e9:6.2f} GB  books/.archive")
            if a.apply:
                subprocess.run(["/usr/bin/trash", str(arc)], check=True)
                trashed += n
                log.append(f"- books/.archive: {n / 1e9:.2f} GB → Mac trash")
    for rec, why in skipped:
        print(f"   skip   {rec}: {why}")
    if a.apply:
        print(f"total trashed: {trashed / 1e9:.2f} GB")
    else:
        print(f"total would go: {total / 1e9:.2f} GB  (dry run; add --apply)")
    if a.apply and log:
        with open(LOG, "a") as f:
            f.write(f"\n## {datetime.datetime.now():%Y-%m-%d %H:%M}\n" + "\n".join(log) + "\n")
    if a.book and skipped:  # a book named with --book was left as it was: say so in the exit status
        sys.exit(f"{len(skipped)} of the books named with --book were skipped (see above)")


if __name__ == "__main__":
    main()
