"""What the last build changed, compared with Drive (read through Google Drive for desktop). Read-only.

  python3 changed.py            # list NEW and CHANGED files (same ones are counted only)
  python3 changed.py --stage <dir>   # also copy them to <dir> under colon-free names, plus stage.json for uploads

NEW = no Drive file of that name yet (upload with the Drive connector create_file).
CHANGED = a Drive file exists but differs (upload a new version of that same file: Manage versions in Chrome).
"""
import argparse, hashlib, json, pathlib, re, shutil, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "library")); import settings as S  # noqa: E402
OUT = S.CACHE/"build"
LIB = S.DRIVE_LIBRARY
FOLDER_ID = S.DRIVE_FOLDER_ID   # the Drive library folder
MASTER_ID = S.MASTER_ID         # its "Markdown: Book Summaries" file

def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--stage"); a = ap.parse_args()
    if not LIB.is_dir(): sys.exit(f"Drive library folder not found: {LIB}")
    pairs = [(OUT/"Drive/Book Summaries.md", "Markdown: Book Summaries")]
    for b in json.load(open(OUT/"manifest.json")):
        for f in b["files"]: pairs.append((OUT/"Drive/Text"/f["file"], f["drive"]))
    new, changed, same = [], [], 0
    for local, name in pairs:
        remote = LIB/name.replace("/", " ")   # Drive for desktop shows "/" in a Drive name as a space
        if not remote.exists(): new.append((local, name))
        elif sha(remote) != sha(local): changed.append((local, name))
        else: same += 1
    for tag, xs in (("NEW", new), ("CHANGED", changed)):
        for local, name in xs: print(f"{tag:8} {name}  ({local.stat().st_size:,} bytes)")
    print(f"same: {same}; new: {len(new)}; changed: {len(changed)}")
    if a.stage and (new or changed):
        d = pathlib.Path(a.stage); d.mkdir(parents=True, exist_ok=True); stage = []
        for i, (local, name) in enumerate(new + changed):
            dst = d/f"{i:02d}-{re.sub(r'[^A-Za-z0-9._-]+', '_', local.stem)[:60]}.md"; shutil.copy2(local, dst)
            stage.append({"kind": "new" if (local, name) in new else "changed", "drive_name": name, "path": str(dst),
                          "bytes": dst.stat().st_size, "sha256": sha(dst), "parent": FOLDER_ID,
                          "drive_id": MASTER_ID if name == "Markdown: Book Summaries" else None})
        json.dump(stage, open(d/"stage.json", "w"), indent=1, ensure_ascii=False)
        print(f"staged {len(stage)} files in {d} (stage.json)")

if __name__ == "__main__":
    main()
