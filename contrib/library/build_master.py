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
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "library"))
import settings as S  # noqa: E402

OUT = S.CACHE / "build"  # where build_library.py writes (throwaway)
M = json.load(open(OUT / "manifest.json"))
LOCAL = S.tilde(S.REPO / "contrib" / "library")  # the search tools; they read the Drive files, not local copies
MOUNT = S.tilde(S.DRIVE_LIBRARY)


def short(b):
    return re.split(r"[:–—]", b["title"])[0].strip()


def key(s):
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", s).lower()).strip()


meta, missing, dropped = {}, [], []
for b in M:
    f = S.LIBRARY_META / f"{b['id']}.json"
    if f.exists():
        meta[b["id"]] = json.load(open(f))
    else:
        missing.append(b["id"])

nfiles = sum(len(b["files"]) for b in M)
s = f"""# Library Master

{S.OWNER}'s personal library: the full text of every book he has read and captured, with his highlights. {len(M)} books, {nfiles} book files. Built {datetime.date.today()}.

Two kinds of file, all in My Drive › Writings › Context › Book Summaries:
- **Markdown: Book Summaries** (this file): Part A is this master (start here), Part B the Library Index (concepts, people and studies → books and pages), Part C the book-notes rules, project record and reports.
- One file per book, named "Markdown: <title> by <author>": the book's full text, every page marked, his highlights listed together at the top and marked ★ on their pages.

## How to answer a question from this library

**Ground rules**
- Answer from the books, not from memory. If the library doesn't cover something, say so. Keep the author's claims apart from your own knowledge or later research.
- Cite every claim as (Short title, p. N), where N is the PDF page shown as `[p. N · printed X]` in the book files. Quote only words that appear on that page.
- Lines starting with ★ are {S.OWNER}'s own highlights; "★ Picture" lines describe a picture or table he highlighted. For "what did I highlight / what struck me" questions, read the "{S.OWNER}'s highlights" section at the top of the book's file, and say when an answer rests on something he highlighted. A few books instead carry "{S.OWNER}'s own notes on this book" near the top of their file.
- For a cross-book question, look in every book the index or search points to, not just the first one that fits. The index is a starting point, not complete: always search too.

**How to read the library: Claude Code on {S.OWNER}'s Mac only.** The files are too large for the Drive connector, claude.ai or the phone. Google Drive for desktop mounts the folder read-only at `{MOUNT}` (Claude Code can't write there; never try). This file is long: read Part A, then grep for the rest.
- Search pages: `python3 {LOCAL}/search.py "terms" [--book ID] [-k N]` (stemmed; supports "exact phrase", OR, NEAR(a b, 10), prefix*). Add `--highlights` to search only his ★ highlights.
- Read whole pages: `python3 {LOCAL}/page.py ID N [N …]`
- Before answering, check every quote: `python3 {LOCAL}/check.py ID N "quote" [ID N "quote" …]` and fix anything not OK.
- The index is Part B of this file (grep it; no need to read it whole). Book files can also be grepped directly on the mount; take every page from the `[p. N]` marker above the words you quote.

## Books

Each entry: title — author · `book id` · date read · category · highlight count · book file · one-line thesis.

"""
for b in sorted(M, key=lambda b: b["title"].lower().removeprefix("the ")):
    files = "; ".join(f"*{f['drive']}* (pp. {f['pages'][0]}–{f['pages'][1]})" for f in b["files"])
    hl = (
        f"{b['highlights']} highlights"
        if b["highlights"]
        else ("his notes" if b.get("outline_notes") else "no highlights")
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
        terms[k]["refs"].append(f"{short(b)} {p}")
idx = [
    "# Library Index",
    "",
    "Concepts, people, studies, stories and named frameworks → books and PDF pages (cite as p. N). "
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

# Combined Drive file (2026-12-10: master + index merged into "Markdown: Book Summaries", Claude Code only).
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
top = (
    "# Markdown: Book Summaries\n\n"
    f"Everything about {S.OWNER}'s library except the books themselves, in three parts. Part A, the Library Master, comes first: "
    "read it before anything else (it says how to answer from the library). Then grep for what you need.\n\n"
    "- **Part A: Library Master** (the books, how to read them)\n- **Part B: Library Index** (concepts, people, studies → books and pages)\n"
    "- **Part C: Book Summaries: rules, project record and reports** (how the highlights and summaries were made)\n\n"
    "Built by `contrib/library/build_master.py` (book-to-pdf-to-markdown); edit the sources, not this file.\n\n---\n\n"
)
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
