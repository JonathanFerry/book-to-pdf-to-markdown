"""What the last build changed, compared with Drive (read through Google Drive for desktop). Read-only.

  python3 changed.py            # list NEW and CHANGED files (same ones are counted only)
  python3 changed.py --stage <dir>   # also copy them to <dir> under colon-free names, plus stage.json for uploads
  python3 changed.py --remote <dir>  # compare against direct Drive downloads in <dir> where present

Drive for desktop can lag behind Drive (it has shown a days-old copy after an upload), so its copy
can make a file look CHANGED when Drive already has the new version, or NEW when a just-uploaded
file hasn't reached it yet (uploading that NEW file again makes a second Drive file of the same name).
Before uploading an unexpected NEW or CHANGED file, download it straight from Drive (the Drive
connector download_file_content) into a fresh folder, saved under its Drive name (or "Book
Summaries.md" for the master), and re-run with --remote <dir>. Files found there are compared
against that download instead of the Drive for desktop copy. Use a new folder each time: an old
download is trusted as-is.

NEW = no Drive file of that name yet (upload with the Drive connector create_file).
CHANGED = a Drive file exists but differs (upload a new version of that same file: Manage versions in Chrome).
"""

import argparse
import datetime
import hashlib
import json
import pathlib
import re
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "library"))
import settings as S  # noqa: E402

OUT = S.CACHE / "build"
LIB = S.DRIVE_LIBRARY
FOLDER_ID = S.DRIVE_FOLDER_ID  # the Drive library folder
MASTER_ID = S.MASTER_ID  # its "Markdown: Book Summaries" file


def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage")
    ap.add_argument("--remote")
    a = ap.parse_args()
    rdir = pathlib.Path(a.remote) if a.remote else None
    if rdir and not rdir.is_dir():
        sys.exit(f"--remote folder not found: {rdir}")
    if not LIB.is_dir():
        sys.exit(f"Drive library folder not found: {LIB}")
    pairs = [(OUT / "Drive/Book Summaries.md", "Markdown: Book Summaries")]
    for b in json.load(open(OUT / "manifest.json")):
        for f in b["files"]:
            pairs.append((OUT / "Drive/Text" / f["file"], f["drive"]))
    new, changed, same, via, unconfirmed = [], [], 0, {}, []
    for local, name in pairs:
        remote = LIB / name.replace("/", " ")  # Drive for desktop shows "/" in a Drive name as a space
        if rdir:
            for cand in (rdir / name.replace("/", " "), rdir / local.name):
                if cand.is_file():
                    remote = cand
                    via[name] = "direct download"
                    break
        if not remote.exists():
            new.append((local, name))
            unconfirmed.append(("NEW", name, None))  # absent from both: a lagging mount can hide a just-uploaded file
        elif sha(remote) != sha(local):
            changed.append((local, name))
            if name not in via:
                unconfirmed.append(("CHANGED", name, remote))
        else:
            same += 1
    for tag, xs in (("NEW", new), ("CHANGED", changed)):
        for local, name in xs:
            print(f"{tag:8} {name}  ({local.stat().st_size:,} bytes; vs {via.get(name, 'Drive for desktop')})")
    print(f"same: {same}; new: {len(new)}; changed: {len(changed)}")
    if unconfirmed:
        print("\nCHECK: these results come from the Drive for desktop copy, which can be stale:")
        for _tag, name, remote in unconfirmed:
            if remote is None:
                print(
                    f"  NEW      {name}  (missing there; if you uploaded it recently, check Drive before"
                    " create_file, or you get a second file with the same name)"
                )
            else:
                when = datetime.datetime.fromtimestamp(remote.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                print(f"  CHANGED  {name}  (that copy is dated {when}; older than your last upload means it is stale)")
        print(
            "Download them straight from Drive into a fresh folder and re-run with --remote <folder> before uploading."
        )
    if a.stage and (new or changed):
        d = pathlib.Path(a.stage)
        d.mkdir(parents=True, exist_ok=True)
        stage = []
        for i, (local, name) in enumerate(new + changed):
            dst = d / f"{i:02d}-{re.sub(r'[^A-Za-z0-9._-]+', '_', local.stem)[:60]}.md"
            shutil.copy2(local, dst)
            stage.append(
                {
                    "kind": "new" if (local, name) in new else "changed",
                    "drive_name": name,
                    "path": str(dst),
                    "bytes": dst.stat().st_size,
                    "sha256": sha(dst),
                    "parent": FOLDER_ID,
                    "drive_id": MASTER_ID if name == "Markdown: Book Summaries" else None,
                }
            )
        json.dump(stage, open(d / "stage.json", "w"), indent=1, ensure_ascii=False)
        print(f"staged {len(stage)} files in {d} (stage.json)")


if __name__ == "__main__":
    main()
