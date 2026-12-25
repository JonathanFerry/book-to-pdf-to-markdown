"""One-command highlight refresh (added 2026-12-10). Runs the documented Refresh run (README steps 3, 4, 4b)
from one Apple Books backup and says what changed. Read-only on the backup; works on copies in a scratch folder.

  python3 -I refresh_highlights.py <backup dir> [--booklist "<Book List.xlsx>"] [--work <dir>] [--install new|all]
                                   [--sideloaded <dir>] [--image-rows <tsv>] [--toc-baseline <json>]

<backup dir> is a folder made by ibooks_backup.sh (e.g. <backups>/2026-12-10).
Book List: the newest <notes_root>/source/booklist-*/Book List.xlsx unless --booklist is given.
Also needed: library.toml inventory_csv (default <notes_root>/../inventory.csv), the Apple Books inventory export.
Optional inputs of the new-book checks, from library.toml (sideloaded_books, image_highlight_rows, toc_baseline)
or the flags above; a check whose input is not set is skipped and the report says so.

Result, printed and written to <work>/REFRESH.md:
  identical: notes that came out byte-identical to the current ones (books_sha.tsv)
  new:       notes for books that had none (a newly finished book)
  changed:   existing notes whose text changed (new highlights in an old book, or a rule change)
  missing:   current notes the run did not produce (notes made by hand, listed as outside_extractor
             in library.toml, are not counted)
With --install new (what add-book uses) the new notes are copied into <notes_root>/highlight-notes/ and recorded in
books_sha.tsv; --install all also takes changed notes, which needs the owner's OK first.
New-book checks (new_book_checks.py) and the verifier run on every refresh; read their reports before installing.
"""

import argparse
import datetime
import glob
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import settings as S  # noqa: E402

BN = S.NOTES
NOTES = S.HIGHLIGHT_NOTES
DATA = S.HIGHLIGHTS_DATA
OUTSIDE = S.OUTSIDE_EXTRACTOR  # notes not made by extract_books.py
PY = [sys.executable, "-I"]


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def run(args, log):
    r = subprocess.run(PY + [str(a) for a in args], cwd=HERE, capture_output=True, text=True)
    open(log, "w").write(r.stdout + r.stderr)
    if r.returncode:
        sys.exit(f"FAILED: {args[0]} (see {log})\n{r.stderr[-1500:]}")
    return r.stdout


def optional_input(flag, configured, key):
    """An optional input of the new-book checks: the flag, else library.toml; "" when neither sets it."""
    p = pathlib.Path(flag).expanduser() if flag else configured
    if p is None:
        return ""
    if not p.exists():
        sys.exit(f"{p} not found (set by {'--' + key.replace('_', '-') if flag else 'library.toml ' + key})")
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("backup")
    ap.add_argument("--booklist")
    ap.add_argument("--work")
    ap.add_argument("--install", choices=["none", "new", "all"], default="none")
    ap.add_argument("--sideloaded", help="folder of side-loaded book copies (default: library.toml sideloaded_books)")
    ap.add_argument(
        "--image-rows", help="picture highlights already written up, TSV (library.toml image_highlight_rows)"
    )
    ap.add_argument("--toc-baseline", help="chapter headings checked before, JSON (library.toml toc_baseline)")
    a = ap.parse_args()
    bk = pathlib.Path(a.backup).expanduser()
    if not (bk / "AEAnnotation").is_dir() or not (bk / "BKLibrary").is_dir():
        sys.exit(f"{bk} is not an Apple Books backup (it needs AEAnnotation/ and BKLibrary/; see ibooks_backup.sh)")
    if a.booklist:
        xlsx = pathlib.Path(a.booklist).expanduser()
    else:
        found = sorted(glob.glob(str(BN / "source/booklist-*/Book List.xlsx")))
        if not found:
            sys.exit(f"No Book List export in {BN / 'source'}/booklist-*/ (give one with --booklist)")
        xlsx = pathlib.Path(found[-1])
    inv_csv = S.INVENTORY_CSV
    if not inv_csv.is_file():
        sys.exit(f"Apple Books inventory export not found: {inv_csv} (set library.toml inventory_csv)")
    side = optional_input(a.sideloaded, S.SIDELOADED_BOOKS, "sideloaded_books")
    img_rows = optional_input(a.image_rows, S.IMAGE_HIGHLIGHT_ROWS, "image_highlight_rows")
    toc_base = optional_input(a.toc_baseline, S.TOC_BASELINE, "toc_baseline")
    # copies of the Books databases: a private (0700) folder unless --work names one
    work = pathlib.Path(
        a.work or tempfile.mkdtemp(prefix=f"highlight-refresh-{datetime.datetime.now():%Y%m%d-%H%M%S}-")
    )
    (work / "db").mkdir(parents=True, exist_ok=True)
    (work / "toc").mkdir(exist_ok=True)
    for sub in ("AEAnnotation", "BKLibrary"):  # work on copies only (opening can write -wal/-shm)
        for f in (bk / sub).glob("*.sqlite*"):
            shutil.copy2(f, work / "db" / f.name)
    ann = next((work / "db").glob("AEAnnotation*.sqlite"))
    lib = next((work / "db").glob("BKLibrary*.sqlite"))
    out = work / "notes"
    run(["inventory_ibooks.py", ann, lib, inv_csv, work / "inv.json"], work / "inventory.log")
    run(
        [
            "extract_books.py",
            ann,
            lib,
            work / "toc",
            xlsx,
            inv_csv,
            work / "inv.json",
            S.SUMMARIES_DOC,
            out,
            work / "report.json",
        ],
        work / "extract.log",
    )
    run(["print_pages.py", ann, work / "report.json", work / "print_pages.json"], work / "print_pages.log")
    run(["verify_books.py", ann, out, work / "report.json", xlsx, work / "verify.json"], work / "verify.log")
    run(
        [
            "new_book_checks.py",
            ann,
            out,
            work / "report.json",
            bk / "books",
            side,
            img_rows,
            toc_base,
            work / "new_book_checks.md",
            work / "new_book_checks.json",
        ],
        work / "checks.log",
    )

    tsv = [ln.rstrip("\n").split("\t") for ln in open(DATA / "books_sha.tsv")]
    cur = {r[1]: r[0] for r in tsv}
    built = sorted(f for f in os.listdir(out) if f.endswith(".md"))
    same = [f for f in built if cur.get(f) == sha(out / f)]
    changed = [f for f in built if f in cur and f not in same]
    new = [f for f in built if f not in cur]
    missing = [f for f in cur if f not in built and f not in OUTSIDE]
    lines = [
        f"# Highlight refresh {datetime.datetime.now():%Y-%m-%d %H:%M}",
        f"Backup: {bk}",
        f"Book List: {xlsx}",
        f"Work folder: {work}",
        "",
        f"- identical: {len(same)}",
        f"- new: {len(new)}" + "".join(f"\n  - {f}" for f in new),
        f"- changed: {len(changed)}" + "".join(f"\n  - {f}" for f in changed),
        f"- missing: {len(missing)}" + "".join(f"\n  - {f}" for f in missing),
        "",
        f"Reports: {work / 'new_book_checks.md'} (read before installing), {work / 'verify.json'}, {work / 'extract.log'}",
    ]
    take = new + (changed if a.install == "all" else []) if a.install != "none" else []
    if take:
        NOTES.mkdir(exist_ok=True)
        shutil.copy2(
            DATA / "books_sha.tsv", DATA / f"books_sha.pre-refresh-{datetime.datetime.now():%Y%m%d-%H%M%S}.tsv"
        )
        for f in take:
            shutil.copy2(out / f, NOTES / f)
            h = sha(out / f)
            row = next((r for r in tsv if r[1] == f), None)
            if row:
                row[0] = h
            else:
                tsv.append([h, f] + ([""] * (len(tsv[0]) - 2) if tsv else []))
        open(DATA / "books_sha.tsv", "w").write("".join("\t".join(r) + "\n" for r in tsv))
        shutil.copy2(work / "print_pages.json", DATA / "print_pages.json")  # for contrib/library/build_library.py
        lines += ["", f"Installed into {NOTES}: " + ", ".join(take)]
    (work / "REFRESH.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    if changed and a.install != "all":
        print("\nCHANGED notes need the owner's OK before --install all.")


if __name__ == "__main__":
    main()
