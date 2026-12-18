"""Write Drive/Library Master.md and Drive/Library Index.md from manifest.json + meta/<id>.json.

Sized for ~300 books: master ~50 words per book, index ~10-15 one-line entries per book, merged across books.
Index pages are checked against each book's page range; bad entries are dropped and reported.
"""

import collections
import datetime
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "library"))
import settings as S  # noqa: E402
from pageref import printed_range  # noqa: E402

from bookcap.util import words as util_words  # noqa: E402  (settings put the repository on sys.path)

OUT = S.CACHE / "build"  # where build_library.py writes (throwaway)
if not (OUT / "manifest.json").is_file():
    sys.exit(f"no library build found: {OUT / 'manifest.json'} is missing; run build_library.py first")
M = json.load(open(OUT / "manifest.json"))
LOCAL = S.tilde(S.REPO / "contrib" / "library")  # the search tools; they read the Drive files, not local copies
MOUNT = S.tilde(S.DRIVE_LIBRARY)


def short(b):
    return re.split(r"[:–—]", b["title"])[0].strip()


def pages_of(b, first, last):
    """PDF pages first..last of a book as cited: in its printed numbers when it has them."""
    labels = {int(p): x for p, x in (b.get("labels") or {}).items()}
    return printed_range(first, last, labels, b.get("page_unit", "PDF"))


def key(s):
    return " ".join(util_words(s, fold_accents=True))  # letters and digits of any script, accents dropped


meta, missing, dropped = {}, [], []
for b in M:
    f = S.LIBRARY_META / f"{b['id']}.json"
    if f.exists():
        meta[b["id"]] = json.load(open(f))
    else:
        missing.append(b["id"])

nfiles = sum(len(b["files"]) for b in M)
s = S.text(
    "master_intro",
    books=len(M),
    files=nfiles,
    built=datetime.date.today(),
    folder=S.LIBRARY_FOLDER.replace("/", " › "),
    master_name=S.MASTER_NAME,
    prefix=S.BOOK_FILE_PREFIX,
    mount=MOUNT,
    tools=LOCAL,
)
for b in sorted(M, key=lambda b: b["title"].lower().removeprefix("the ")):
    files = "; ".join(f"*{f['drive']}* ({pages_of(b, *f['pages'])})" for f in b["files"])
    hl = (
        f"{b['highlights']} highlights"
        if b["highlights"]
        else (S.text("outline_label") if b.get("outline_notes") else "no highlights")
    )
    s += f"**{b['title']}** — {b['author']} · `{b['id']}` · read {b['read'] or '?'} · {b['category'] or '?'} · {hl}\n"
    s += f"File: {files}\n"
    th = meta.get(b["id"], {}).get("thesis", "")
    s += (th + "\n\n") if th else "\n"
(OUT / "Drive/Library Master.md").write_text(s)

# ---- index ----
bybook = {b["id"]: b for b in M}
terms = collections.defaultdict(lambda: {"label": None, "refs": []})
for bid, m in meta.items():
    b = bybook[bid]
    for e in m.get("entries", []):
        t, p = e.get("term", "").strip(), e.get("pages", "").strip()
        nums = [int(x) for x in re.findall(r"\d+", p)]
        if not t or not nums or not all(1 <= n <= b["pdf_pages"] for n in nums):
            dropped.append(f"{bid}: {t!r} {p!r}")
            continue
        k = key(t)
        terms[k]["label"] = terms[k]["label"] or t
        cited = re.sub(
            r"(?:pp?\.\s*)?(\d+)(?:\s*[-–]\s*(\d+))?",
            lambda m, b=b: pages_of(b, int(m[1]), int(m[2] or m[1])),
            p,
        )
        terms[k]["refs"].append(f"{short(b)} {cited}")
idx = [
    "# Library Index",
    "",
    "Concepts, people, studies, stories and named frameworks → books and pages, as cited. "
    "Part A (the master) names each book's file. Starting points only: for exact words, search the book files.",
    "",
]
letter = None
for k in sorted(terms, key=lambda k: k.lstrip("0123456789 ") or k):
    L = (k.lstrip("0123456789 ")[:1] or "#").upper()
    if letter != L:
        idx += ["", f"## {L}", ""]
        letter = L
    idx.append(f"- **{terms[k]['label']}** — " + "; ".join(sorted(set(terms[k]["refs"]))))
(OUT / "Drive/Library Index.md").write_text("\n".join(idx) + "\n")
print(f"master {len(s.split())} words; index {sum(len(ln.split()) for ln in idx)} words, {len(terms)} headwords")
if missing:
    print("NO META:", missing)
for d in dropped:
    print("DROPPED", d)

# The master file on Drive: master, index and the optional Part C in one file.
import subprocess

BN = S.NOTES
supp = OUT / "Drive/_supplemental.md"
if S.SUPPLEMENTAL:  # optional private script (library.toml supplemental_script) that writes Part C
    subprocess.run(
        [sys.executable, "-I", str(pathlib.Path(S.SUPPLEMENTAL).expanduser()), str(BN), str(supp)], check=True
    )
else:
    supp.write_text("")
master, index, reports = (
    (OUT / "Drive/Library Master.md").read_text(),
    (OUT / "Drive/Library Index.md").read_text(),
    supp.read_text(),
)
top = S.text("master_header", master_name=S.MASTER_NAME)
combined = (
    top
    + "<!-- Part A -->\n"
    + master.rstrip("\n")
    + "\n\n---\n\n<!-- Part B -->\n"
    + index.rstrip("\n")
    + "\n\n---\n\n<!-- Part C -->\n"
    + reports
)
(OUT / "Drive/Book Summaries.md").write_text(combined)
supp.unlink()
print(
    f"Drive/Book Summaries.md: {len(combined.encode()):,} bytes (master {len(master.encode()):,}, index {len(index.encode()):,}, reports {len(reports.encode()):,})"
)
