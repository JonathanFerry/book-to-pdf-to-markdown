"""Build the Drive library from every captured book.

Output goes to <cache>/build/ (throwaway; library.toml cache, default <workspace>/library-cache).
Per book: one page-marked Markdown file in Drive/Text (MAX_CHARS can split a long book into parts),
with the owner's highlights pinned to their PDF pages as ★ lines. Also: manifest.json, and briefs/<id>.md (contents + chapter openings, the input for the per-book
thesis and index entries kept in meta/<id>.json). build_master.py turns manifest + meta into the master and index MDs.

Read-only inputs: bookcap workspace (pages.json, output/structure.json, manifest.json; for an EPUB book, the
converter's page-marked Markdown), Book List.xlsx ("Have Read"), and the current highlight notes (located by the
SHA-256s in <highlights_data>/books_sha.tsv).

Only finished books are built (state PDF_READY or later, or NEEDS_REVIEW and listed in library.toml
[review_ok]); any other record is reported as SKIPPED and left out. The new Text/ files are written to a staging folder and replace the old ones only once every book is
done, so a build that stops part way leaves the previous build in place.

Apple Books can leave a line out of a page's text. The build compares each page with the book's PDF and puts such
lines back (reader_gaps.py): it prints one RESTORED line for each, to be read against the page, and an IN DOUBT line for a
book with printed lines it could not place (page_coverage.py lists them). It also leaves out the last character of many a
page's first paragraph; those the build only counts, one RESTORED line for a book.
"""

import bisect
import collections
import concurrent.futures
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys

if __name__ == "__main__":  # --help before anything is read (the workspace's library.toml, the spreadsheet)
    import argparse

    argparse.ArgumentParser(
        prog="build_library.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    ).parse_args()

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "library"))
import reader_gaps  # noqa: E402
import settings as S  # noqa: E402
from pageref import continued_labels, holds, marker, ref  # noqa: E402

from bookcap.manifest import TERMINAL_OK  # noqa: E402  (the states a finished book can be in)
from bookcap.util import is_cjk, normalize_text, read_jsonl, words as util_words  # noqa: E402  (settings put the repository on sys.path)

BN = S.NOTES  # notes: source/ (Book List export), highlight notes
W = S.BOOKS  # bookcap records (LIBRARY_WORKSPACE overrides, for dry runs)
DRIVE_PDFS = S.DRIVE_PDFS  # the book PDFs on Drive
OUT = S.CACHE / "build"  # generated output (Drive/, briefs/, manifest.json): throwaway, rebuilt each run
META = S.LIBRARY_META  # hand-made per-book theses and index entries
DRIVE = OUT / "Drive"
TEXT = DRIVE / "Text"
TEXT_NEW = OUT / ".Text.partial"  # this run's Text/ files; moved onto TEXT when the build completes
BRIEFS = OUT / "briefs"
MAX_CHARS = 10**9  # effectively one file per book
EXCLUDE = S.EXCLUDE  # record: reason (library.toml [exclude])

SHEET_TITLE = S.SHEET_TITLE  # record -> its "Have Read" title where the Apple Books title differs (library.toml)


def finished(rec, man):
    """Whether a record goes into the library: finished, or stopped for a review its owner has settled in
    library.toml [review_ok] (a slimmed book can't be accepted with `bookcap accept`)."""
    return man.get("state") in TERMINAL_OK or (man.get("state") == "NEEDS_REVIEW" and rec in S.REVIEW_OK)


def _long_words(s):
    """The words of four letters or more (any script; Chinese and Japanese as pairs of characters), for
    finding a highlight's page by the words it shares with it."""
    out = set()
    for run in re.findall(r"[^\W\d_]+", normalize_text(s).lower()):
        out.update(w for w in util_words(run, cjk_pairs=True) if len(w) >= 4 or is_cjk(w[0]))
    return out


def norm(s):
    return "".join(util_words(s, fold_accents=True))  # letters and digits of any script, accents dropped


def slug_id(rec):
    return re.sub(r"-[0-9a-f]{8}$", "", rec)


def book_ids(recs, mans, prev):
    """Each record's library Book id: slug_id(rec), the record name without its source digest. Records that
    would share one (two editions, or a PDF and an EPUB, of one title) are told apart the way their file names
    are: an id, once given, stays (the book that had the short id in the last build keeps it, even while it is
    being converted again); otherwise, of the finished books, the one registered first gets the short id and
    the others use their full record name. A book whose manifest can't be read keeps the id it had in the last
    build. `mans` maps each record to its manifest (a dict) or the error reading it; `prev` is the last build."""
    shared = collections.Counter(slug_id(r) for r in recs)
    ids = {r: slug_id(r) for r in recs if shared[slug_id(r)] == 1}  # as before 1.2.0
    groups, reserved = {}, set()
    for rec in recs:
        m = mans[rec]
        if rec in ids:
            continue
        if isinstance(m, dict) and finished(rec, m):
            groups.setdefault(slug_id(rec), []).append((m.get("created") or "", rec))
        elif not isinstance(m, dict) and (prev.get(rec) or {}).get("id"):
            ids[rec] = prev[rec]["id"]
            reserved.add(ids[rec])
        else:  # unfinished: only named in SKIPPED lines
            ids[rec] = rec
    for sid, members in groups.items():
        # the record that had the short id in the last build keeps it, finished now or not
        prior = [r for r in recs if slug_id(r) == sid and (prev.get(r) or {}).get("id") == sid]
        holder = None if sid in reserved else prior[0] if prior else min(members)[1]
        for _, rec in members:
            ids[rec] = sid if rec == holder else rec
    return ids


def read_manifest(path):
    """A record's manifest as a dict, or the error reading it."""
    try:
        m = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError) as e:
        return e
    return m if isinstance(m, dict) else ValueError(f"{path} is not a JSON object")


def record_tag(rec):
    """A short, stable label for a record, to tell apart two books whose library files would have the same
    name: the source digest bookcap put in its record name (with -rescan or -N), else a digest of the name."""
    m = re.search(r"-([0-9a-f]{8}(?:-rescan)?(?:-\d+)?)$", rec)
    return m.group(1) if m else hashlib.sha256(rec.encode()).hexdigest()[:8]


def name_key(fname):
    """What two library files must not share: the name without its part suffix, ignoring case (the Mac's and
    Drive's file names don't tell case apart)."""
    return re.sub(r"( \(Part \d+ of \d+\))?\.md$", "", fname).lower()


# ---------- inputs ----------
def book_list_xlsx():
    """The newest Book List export: source/booklist-YYYY-MM-DD/Book List.xlsx (add-book saves a fresh one per run)."""
    found = sorted((BN / "source").glob("booklist-*/Book List.xlsx"))
    if not found:
        sys.exit(f"No Book List export found: expected {BN / 'source'}/booklist-YYYY-MM-DD/Book List.xlsx")
    return found[-1]


def have_read():
    try:
        import openpyxl
    except ImportError:  # one line, not a traceback
        sys.exit(
            "build_library.py reads the Book List spreadsheet with openpyxl, which is not installed: "
            ".venv/bin/pip install -r requirements-optional.txt"
        )

    ws = openpyxl.load_workbook(book_list_xlsx())["Have Read"]  # by header name: the Sheet gained columns on 2026-12-09
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h or "").strip() for h in rows[0]]
    R, C, T = head.index("Read"), head.index("Category"), head.index("Title & Author")
    out = []
    for r in rows[1:]:
        if r and len(r) > T and r[T]:
            out.append(
                {
                    "read": r[R].date().isoformat() if hasattr(r[R], "date") else (str(r[R]) if r[R] else ""),
                    "category": r[C] if r[C] and r[C] != "-" else "",
                    "full": r[T].strip(),
                }
            )
    return out


def notes_by_file():
    tsv = S.HIGHLIGHTS_DATA / "books_sha.tsv"
    if not tsv.is_file():
        sys.exit(f"highlight notes list not found: {tsv} (library.toml highlights_data)")
    want = dict(ln.rstrip("\n").split("\t") for ln in open(tsv))
    found = {}
    for root, _, fs in os.walk(BN):
        if any(d in root for d in S.NOTES_SKIP_DIRS):
            continue
        for f in fs:
            if f.endswith(".md"):
                p = os.path.join(root, f)
                h = hashlib.sha256(open(p, "rb").read()).hexdigest()
                if h in want and want[h] not in found:
                    found[want[h]] = pathlib.Path(p)
    missing = set(want.values()) - set(found)
    if missing:
        sys.exit(f"highlight notes not found locally: {sorted(missing)}")
    return found


def front_matter(md):
    m = re.match(r"---\n(.*?)\n---\n", md, re.S)
    d = {}
    for line in m.group(1).splitlines() if m else []:
        k, _, v = line.partition(":")
        d[k.strip()] = v.strip().strip('"')
    return d, md[m.end() :] if m else md


def match_title(short, author, candidates, key):
    """Pick the candidate whose title starts with the record's short title (normalized), preferring author match."""
    ns, na = norm(short), norm(author.split(",")[0].split("&")[0])[:8]
    hits = [c for c in candidates if norm(key(c)).startswith(ns)]
    if len(hits) > 1:
        hits = [c for c in hits if na and na in norm(key(c))] or hits
    if len({key(c) for c in hits}) == 1:
        hits = sorted(hits, key=lambda c: str(c.get("read", "")) if isinstance(c, dict) else "")[-1:]
    return hits[0] if len(hits) == 1 else None


# ---------- highlights ----------
def parse_highlights(body):
    out, chap = [], ""
    for para in re.split(r"\n\s*\n", body):
        p = para.strip()
        if not p or p.startswith("# ") or p == "*Skipped*" or p.startswith("*Summarize only"):
            continue
        if p.startswith("## "):
            chap = p[3:].strip()
            continue
        if p.startswith("{Highlighted image") or p.startswith("{Highlighted table"):
            out.append({"kind": "picture", "chapter": chap, "text": p})
            continue
        if (p.startswith("|") or p.startswith("{")) and out and out[-1]["kind"] == "picture":
            out[-1]["text"] += "\n\n" + p
            continue
        out.append({"kind": "text", "chapter": chap, "text": re.sub(r" {2,}\n", "\n", p)})
    return out


def page_fixes(rec):
    """The hand-checked highlight pages of one book (<highlights_data>/highlight_pages.json); empty when there is no file."""
    f = S.HIGHLIGHTS_DATA / "highlight_pages.json"
    if not f.is_file():
        return []
    return [x for x in json.loads(f.read_text(encoding="utf-8"))["pages"] if x["book"] == rec]


def fix_pages(highlights, pages, fixes):
    """Put each highlight a fix names on the fix's PDF page, before `pin` places the rest. A fix gives the highlight's
    whole text, or at least its first 15 letters; where several have that text, `occurrence` says which (1 is the
    first). Returns a problem line for each fix that doesn't fit exactly one."""
    have, problems = {p["page"] for p in pages}, []
    for x in fixes:
        n = norm(x["text"])
        hits = [
            h for h in highlights if n and (norm(h["text"]) == n or (len(n) >= 15 and norm(h["text"]).startswith(n)))
        ]
        if x.get("occurrence"):
            hits = hits[x["occurrence"] - 1 : x["occurrence"]]
        if len(hits) != 1 or x["pdf_page"] not in have:
            why = (
                f"fits {len(hits)} highlights"
                if len(hits) != 1
                else f"PDF p. {x['pdf_page']} is not in the library file"
            )
            problems.append(f"highlight_pages.json, {x['text'][:40]!r}: {why}; not used")
            continue
        hits[0].update(page=x["pdf_page"], approx=bool(x.get("approximate")), fixed=True)
    return problems


def printed_pages(note):
    """The printed page Apple Books saved with each highlight of a note: [{"text", "page"}], from print_pages.json
    (contrib/highlights/print_pages.py); empty when there is none."""
    f = S.HIGHLIGHTS_DATA / "print_pages.json"
    return json.loads(f.read_text(encoding="utf-8"))["notes"].get(note, []) if note and f.is_file() else []


def set_printed(highlights, saved, labels):
    """Give each pinned highlight the one printed page Apple saved with it ("printed"), where it is among the pages
    its PDF page holds. A book in which fewer than nine in ten agree was highlighted in another edition, so none of
    its numbers are used. Returns how many got one."""
    by_text = {}
    for x in saved:
        by_text.setdefault(norm(x["text"])[:150], set()).add(x["page"])
    found = []
    for h in highlights:
        if h["kind"] == "text" and "page" in h and labels.get(h["page"]):
            pages = by_text.get(norm(h["text"])[:150])
            if pages:
                found.append((h, [p for p in pages if holds(labels[h["page"]], p)]))
    if sum(1 for _, fit in found if fit) < 0.9 * len(found):
        return 0
    for h, fit in found:
        if len(fit) == 1:
            h["printed"] = fit[0]
    return sum(1 for h in highlights if "printed" in h)


def page_doubts(highlights):
    """A line for each pinned highlight whose page needs a look: one out of order with the others (highlights are in
    book order, so their pages never go back), or one whose page is a guess, its words not found in the text. A
    hand-checked page is no guess. What this can't see: words found on a wrong page that still falls in order."""
    placed = [h for h in highlights if "page" in h]
    # The longest run of pages that never goes back; what it leaves out is out of order.
    ends, tails, back, kept = [], [], [], []
    for i, h in enumerate(placed):
        at = bisect.bisect_right(ends, h["page"])
        back.append(tails[at - 1] if at else None)
        ends[at : at + 1] = [h["page"]]
        tails[at : at + 1] = [i]
    i = tails[-1] if tails else None
    while i is not None:
        kept.append(i)
        i = back[i]
    in_order, doubts = set(kept), []
    for i, h in enumerate(placed):
        if i not in in_order:
            why = "out of order with the highlights around it"
        elif h.get("guess"):
            why = "a guess, its words are not in the page text"
        else:
            continue
        doubts.append(f"highlight {' '.join(h['text'].split())[:50]!r} on PDF p. {h['page']}: {why}")
    return doubts


def pin(highlights, pages):
    if not pages:  # no text to pin to: every highlight stays without a page
        return {
            "exact": 0,
            "partial": 0,
            "short": 0,
            "picture": 0,
            "approx": 0,
            "fuzzy": 0,
            "unplaced": len(highlights),
        }
    starts, stream, pos = [], [], 0
    for pg in pages:
        starts.append(pos)
        n = norm(pg["text"])
        stream.append(n)
        pos += len(n)
    S = "".join(stream)

    def page_at(off):
        return pages[bisect.bisect_right(starts, off) - 1]["page"]

    cursor, stats = 0, {"exact": 0, "partial": 0, "short": 0, "picture": 0, "approx": 0}
    first_at = {pg["page"]: at for pg, at in zip(pages, starts, strict=True)}
    for h in highlights:
        if h.get("fixed"):
            cursor = first_at[h["page"]]
            continue
        if h["kind"] == "picture":
            continue
        n = norm(h["text"])
        off = -1
        kind = "exact"
        probes = [(n, "exact")] if len(n) >= 15 else []
        if len(n) >= 60:
            probes += [(n[i : i + 40], "partial") for i in range(0, len(n) - 40, max(20, (len(n) - 40) // 6))]
        for probe, _kind in probes:
            off = S.find(probe, cursor)
            if off < 0:
                off = S.find(probe)
            if off >= 0:
                break
        if off < 0 and 4 <= len(n) < 15:
            off = S.find(n, cursor, cursor + 30000)
            kind = "short"
        if off >= 0:
            h["page"] = page_at(off)
            stats[kind] += 1
            cursor = off
    stats["fuzzy"] = 0
    for i, h in enumerate(highlights):
        if h["kind"] == "text" and "page" not in h:
            prev = next((x["page"] for x in reversed(highlights[:i]) if "page" in x and not x.get("approx")), None)
            nxt = next((x["page"] for x in highlights[i + 1 :] if "page" in x), None)
            lo, hi = (prev or nxt or 1) - 2, (nxt or prev or pages[-1]["page"]) + 2
            hw = _long_words(h["text"])
            best, bs = None, 0.0
            for pg in pages:
                if lo <= pg["page"] <= hi and hw:
                    sc = len(hw & _long_words(pg["text"])) / len(hw)
                    if sc > bs:
                        best, bs = pg["page"], sc
            h["guess"] = True
            if best and bs >= 0.6 and len(hw) >= 4:
                h["page"] = best
                stats["fuzzy"] += 1
            elif prev or nxt:
                h["page"] = prev or nxt
                h["approx"] = True
                stats["approx"] += 1
    for i, h in enumerate(highlights):
        if h["kind"] != "picture" or h.get("fixed"):
            continue
        prev = next((x["page"] for x in reversed(highlights[:i]) if "page" in x), pages[0]["page"])
        nxt = next((x["page"] for x in highlights[i + 1 :] if "page" in x), pages[-1]["page"])
        lo, hi = min(prev, nxt), max(prev, nxt)
        quoted = (
            " ".join(re.findall(r'"([^"]+)"', h["text"]))
            + " "
            + " ".join(ln for ln in h["text"].splitlines() if ln.startswith("|"))
        )
        hw = _long_words(quoted)
        best, bs = None, 0
        for pg in pages:
            if lo - 1 <= pg["page"] <= hi + 1:
                sc = len(hw & _long_words(pg["text"]))
                if sc > bs:
                    best, bs = pg["page"], sc
        h["page"] = best if best and bs >= 3 else prev
        h["approx"] = not (best and bs >= 3)
        h["guess"] = True
        stats["picture"] += 1
    stats["unplaced"] = sum(1 for h in highlights if "page" not in h)
    return stats


def highlights_section(hl, labels, unit="PDF"):
    """All of a book's highlights in note order, grouped by the note's chapter headings, each with its page.
    labels: the book's printed page numbers, {PDF page: label}; empty when it has none."""
    if not hl:
        return ""
    out, chap = (
        [S.text("highlights_intro_printed" if labels else "highlights_intro", count=len(hl))],
        None,
    )
    for h in hl:
        if h["chapter"] != chap:
            chap = h["chapter"]
            if chap:
                out.append(f"\n### {chap}\n")
        pg = "page unknown"
        if "page" in h:
            pg = ref(h["page"], h.get("printed") or labels.get(h["page"], ""), bool(labels), unit)
            pg += ", approximate" if h.get("approx") else ""
        if h["kind"] == "text":
            out.append(f"\n- ({pg}) " + h["text"].replace("\n", " / "))
        else:
            out.append(f"\n- ({pg}) Picture:\n\n" + h["text"] + "\n")
    out.append("\n\n---\n\n# Full text\n")
    return "\n".join(x.rstrip("\n") for x in out) + "\n"


def split_parts(blocks, first_extra, total, nparts, slack=0.1):
    target = total / nparts
    parts, curp, acc = [], [], first_extra
    for b in blocks:
        boundary = acc >= target * (len(parts) + 1) and len(parts) < nparts - 1 and curp
        if boundary and (b[0] == "div" or acc >= target * (len(parts) + 1) + slack * target):
            parts.append(curp)
            curp = []  # prefer a chapter start; else split at a page within slack
        curp.append(b)
        acc += len(b[2])
    parts.append(curp)
    return parts


# ---------- book text ----------
def final_pdf(rec):
    """The book's reviewed PDF, the one uploaded to Drive (2026-12-10: was the oldest un-numbered output PDF)."""
    mp = pathlib.Path((json.load(open(W / rec / "manifest.json")).get("pdf") or {}).get("path") or "/nonexistent")
    if mp.is_file():
        return mp
    if (W / rec / "drive_pdf.json").exists():  # slimmed book: the PDF lives only on Drive, read through the mount
        return DRIVE_PDFS / json.load(open(W / rec / "drive_pdf.json"))["name"]
    pdfs = sorted((W / rec / "output").glob("*.pdf"))
    plain = [p for p in pdfs if not re.search(r"\(r\d+\)\.pdf$", p.name)]
    return plain[0] if plain else mp


def pdf_paras(text):
    """pdftotext (default mode) page -> paragraphs: blank lines split paragraphs, line-break hyphens joined."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return [re.sub(r"\s+", " ", b).strip() for b in re.split(r"\n\s*\n", text) if b.strip()]


def pdf_text(rec):
    """The text layer of the book's PDF, one string per page; OSError if the PDF can't be read."""
    import subprocess

    pdf = final_pdf(rec)
    if pdf == pathlib.Path("/nonexistent"):
        raise OSError(f"it has no PDF: none named in manifest.json, in {W / rec / 'output'} or in drive_pdf.json")
    r = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True)
    if r.returncode != 0:
        why = (
            "no such file"
            if not pdf.is_file()
            else (r.stderr.strip().splitlines() or [f"pdftotext exited {r.returncode}"])[-1]
        )
        drive = (
            "; the book was slimmed, so its PDF is read through the Drive folder: is Google Drive for desktop running?"
            if (W / rec / "drive_pdf.json").exists()
            else ""
        )
        raise OSError(f"its PDF can't be read: {pdf} ({why}){drive}")
    return r.stdout.split("\f")


PDF_WORD = re.compile(r'<word xMin="([\d.-]+)" yMin="([\d.-]+)" xMax="([\d.-]+)" yMax="([\d.-]+)">(.*?)</word>')


def column_text(words):
    """Words (x0, y0, x1, y1, text) in reading order -> text with a blank line between paragraphs."""
    lines = []  # [x0, centre, height, words]
    for x0, y0, x1, y1, t in words:
        mid, h = (y0 + y1) / 2, y1 - y0
        if lines and abs(mid - lines[-1][1]) < 0.5 * min(h, lines[-1][2]) and x0 > lines[-1][4] - h:
            lines[-1][3].append(t)
            lines[-1][4] = x1
        else:
            lines.append([x0, mid, h, [t], x1])
    steps = sorted(b[1] - a[1] for a, b in zip(lines, lines[1:], strict=False) if 0 < b[1] - a[1] < 3 * a[2])
    step = steps[len(steps) // 2] if steps else 0
    out = []
    for k, ln in enumerate(lines):
        text = " ".join(ln[3])
        if k:
            before = lines[k - 1]
            down = ln[1] - before[1]
            if down > 0:  # the next line: a paragraph ends at a wider gap or a change of type size
                new = down > 1.3 * step or not 0.8 < ln[2] / before[2] < 1.25
            else:  # the top of the next column: the paragraph goes on unless its sentence ended
                new = before[3][-1][-1:] in ".!?:" or text[:1].isupper()
            out.append("\n\n" if new else "\n")
        out.append(text)
    return "".join(out)


def column_pages(rec):
    """{PDF page: text} of the pages the converter found in columns, in the order it wrote them in the PDF.
    pdftotext otherwise works the order out again from the layout, and can read across two columns."""
    import html
    import subprocess

    f = W / rec / "output" / "analysis.json"
    man = json.loads((W / rec / "manifest.json").read_text())
    if not f.is_file() or ((man.get("stages") or {}).get("pdf") or {}).get("mode") != "searchable-from-images":
        return {}  # (only the PDFs whose text layer the converter wrote are known to be in reading order)
    wanted = {p["page"] for p in json.loads(f.read_text())["pages"] if p.get("columns", 1) > 1}
    if not wanted:
        return {}
    r = subprocess.run(["pdftotext", "-raw", "-bbox", str(final_pdf(rec)), "-"], capture_output=True, text=True)
    if r.returncode != 0:
        raise OSError(f"its PDF's words can't be read: {r.stderr.strip() or r.returncode}")
    pages = r.stdout.split("<page ")[1:]
    out = {}
    for n in sorted(wanted):
        if n <= len(pages):
            out[n] = column_text([(*map(float, w[:4]), html.unescape(w[4])) for w in PDF_WORD.findall(pages[n - 1])])
    return out


def reader_numbers_only(rec):
    """Whether a captured book's page numbers are the reader app's own (they follow its window and font size), not
    a print edition's. Its capture journal says which kind each screen showed (`label_kind`); a book with no
    journal or no kinds in it (a PDF, photos, an old record) keeps its numbers."""
    journal = W / rec / "captures.jsonl"
    if not journal.is_file():
        return False
    kinds = {r.get("label_kind") for r in read_jsonl(journal)}
    return "reader" in kinds and "print" not in kinds


PDF_MARK = re.compile(r"⟦PDF (\d+)(?: · p\. ([^⟧]+))?⟧")


def captured(rec):
    """Whether the book was captured from a reader app, whose screens don't end where the printed pages do."""
    return json.loads((W / rec / "pages.json").read_text()).get("route") == "capture"


def printed_numbers(rec, man):
    """{PDF page: printed number} of a PDF or a photographed book, as the converter found them: from the markers
    of its Markdown, or from its page analysis where slim.py removed that."""
    if (man.get("source") or {}).get("type") not in ("pdf", "photos"):
        return {}
    try:
        return {int(n): x for n, x in PDF_MARK.findall(draft_markdown(rec, man).read_text()) if x}
    except FileNotFoundError:
        f = W / rec / "output" / "analysis.json"
        pages = json.loads(f.read_text())["pages"] if f.is_file() else []
        return {p["page"]: str(p["printed"]) for p in pages if p.get("printed")}


def load_pages(rec, man=None):
    out, pdft, columns, fallback = [], None, {}, 0
    printed = not reader_numbers_only(rec)
    index = json.load(open(W / rec / "pages.json"))["pages"]
    found = {} if any(pg.get("print_label") for pg in index) else printed_numbers(rec, man or {})
    for pg in index:
        rt = pg.get("page_text")
        paras = rt if isinstance(rt, list) else ([rt] if rt else [])
        given = [x for x in paras if x and x.strip()]  # with its line breaks, for restore_lines
        paras = [re.sub(r"\s+", " ", x).strip() for x in given]
        reader = len(" ".join(paras).split()) >= 5
        if not reader:  # no reader text (print scans, some figure pages): PDF text layer
            if pdft is None:
                pdft, columns = pdf_text(rec), column_pages(rec)
            alt = pdf_paras(pdft[pg["index"] - 1]) if pg["index"] - 1 < len(pdft) else []
            if pg["index"] in columns:
                alt = pdf_paras(columns[pg["index"]])
            if len(" ".join(alt).split()) > len(" ".join(paras).split()):
                paras = alt
                fallback += 1
        label = (pg.get("print_label") or found.get(pg["index"], "")) if printed else ""
        out.append({"page": pg["index"], "label": label, "paras": paras, "text": " ".join(paras), "reader": reader})
        if reader:
            out[-1]["given"] = given
    return out, fallback


def pdf_layout(rec):
    """The printed lines of each page of the book's PDF; OSError if it can't be read."""
    pdf = final_pdf(rec)
    if pdf == pathlib.Path("/nonexistent"):
        raise NoPdfError("the record names no PDF")
    return reader_gaps.read_layout(pdf)


class NoPdfError(OSError):
    """A record with no PDF, so nothing to compare the reader's text with."""


def restore_lines(rec, pages, divs, layout=None):
    """Put the lines the reader's text leaves out back in `pages` (load_pages), from the book's PDF; returns the
    changes made and the lines in doubt (reader_gaps.Change). OSError if the PDF can't be read."""
    reader = {p["page"]: p["given"] for p in pages if p["reader"]}
    if not reader:
        return []
    layout = layout or pdf_layout(rec)
    index = json.loads((W / rec / "pages.json").read_text())["pages"]
    dpi = {pg["index"]: pg.get("dpi") or 144 for pg in index}
    f = W / rec / "output" / "analysis.json"
    figures = {
        p["page"]: [tuple(v * 72 / dpi.get(p["page"], 144) for v in x["bbox"]) for x in p["figures"]]
        for p in (json.loads(f.read_text())["pages"] if f.is_file() else [])
        if p.get("figures")
    }
    heads = {}
    for d in divs:
        heads.setdefault(d["pdf_page"], []).append(d["title"])
    links = {pg["index"]: [x["text"] for x in pg.get("links") or [] if (x.get("text") or "").strip()] for pg in index}
    checked = {pg["index"] for pg in index if pg.get("page_text_checked")}
    fixed, changes = reader_gaps.repair(reader, layout, figures, heads, links, checked)
    for p in pages:
        if p["reader"]:
            p["paras"] = fixed[p["page"]]
            p["text"] = " ".join(p["paras"])
    return changes


EPUB_MARK = re.compile(r"⟦(?:p\. ([^⟧]+)|¶ (\d+)\.\d+)⟧")


def draft_markdown(rec, man):
    """The converter's page-marked Markdown of a book (its full_text_draft artifact)."""
    p = pathlib.Path(((man.get("artifacts") or {}).get("full_text_draft") or {}).get("path") or "/nonexistent")
    if p.is_file():
        return p
    found = sorted((W / rec / "output").glob("Full Text draft - *.md"))
    if not found:
        slimmed = (
            " (slim.py trashed it before it kept this file: put it back from the Mac Trash)"
            if (W / rec / "drive_pdf.json").exists()
            else ""
        )
        raise FileNotFoundError(f"no Full Text draft Markdown in {W / rec / 'output'}{slimmed}")
    return found[0]


def load_epub(md):
    """An EPUB book's converter Markdown -> (pages, divisions), in the shape load_pages and divisions give.

    With a print page map (`⟦p. X⟧` markers) each printed page is one library page: N counts them from 1 and
    the label is the printed number. Without one (`⟦¶ c.n⟧` paragraph markers) each spine item c is one page. The
    book's `##` headings become its divisions; a heading belongs to the page that follows it."""
    body = md.split("\n---\n", 1)[1] if md.startswith("---\n") else md  # past the YAML front matter
    body = body.split("\n## Transcription notes\n", 1)[0]
    pages, divs, heads = [], [], []

    def start(label, key):
        pages.append({"page": len(pages) + 1 if key is None else key, "label": label, "paras": [], "key": key})
        divs.extend({"title": h, "kind": kind_of(h), "pdf_page": pages[-1]["page"]} for h in heads)
        heads.clear()

    def add(text):
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return
        if not pages or heads:  # text before any marker, or right after a heading inside a page
            if not pages:
                start("", None)
            else:
                divs.extend({"title": h, "kind": kind_of(h), "pdf_page": pages[-1]["page"]} for h in heads)
                heads.clear()
        pages[-1]["paras"].append(text)

    for block in body.split("\n\n"):
        block = block.strip()
        if not block or block.startswith("# ") or block.startswith("*Conventions of this machine draft"):
            continue
        if block.startswith("## "):
            heads.append(block[3:].strip())
            continue
        pos = 0
        for m in EPUB_MARK.finditer(block):
            add(block[pos : m.start()])
            if m.group(1) is not None:
                start(m.group(1), None)
            elif not pages or pages[-1]["key"] != int(m.group(2)):
                start("", int(m.group(2)))
            pos = m.end()
        add(block[pos:])
    for p in pages:
        del p["key"]
        p["text"] = " ".join(p["paras"])
    return pages, divs


def kind_of(title):
    return "back" if title.strip().lower() in ("index", "general index", "subject index") else "chapter"


def divisions(rec, npages, found=None):
    """The book's divisions (structure.json, or `found` for an EPUB book), each with its last page."""
    # keep named front sections (preface, foreword, introduction); drop only title/copyright/contents-type pages
    divs = [
        d
        for d in (json.load(open(W / rec / "output/structure.json"))["divisions"] if found is None else found)
        if d["kind"] != "front_matter"
        or not re.match(
            r"(front matter|(table of )?contents|copyright|dedication|title page|also by|praise)\b",
            d["title"].strip().lower(),
        )
    ]
    divs.sort(key=lambda d: d["pdf_page"])
    for i, d in enumerate(divs):
        nxt = next((x["pdf_page"] for x in divs[i + 1 :] if x["pdf_page"] > d["pdf_page"]), npages + 1)
        d["pdf_end"] = nxt - 1
    return divs


# A page before a book's first section is left out of the library. When it is one of these kinds it is not the
# book's own text and is left out without a word; anything else with FRONT_WORDS words or more is flagged (CHECK),
# to be kept with library.toml [keep_front] or accepted with [structure_ok].
FRONT_WORDS = 30
_SENTENCE = re.compile(r"[a-z)][.?!][\"”’]?(\s|$)")
_FRONT = (  # kind, pattern (searched in the lower-cased page)
    ("contents", r"^\W*(table of )?contents\b|\bchapter \d+\b.*\bchapter \d+\b"),
    (
        "copyright",
        r"copyright|all rights reserved|\bisbn\b|library of congress|personal use only|printed in the united|"
        r"published by|e-?book edition|cover design|first (edition|published)",
    ),
    ("praise", r"praise for|acclaim for|advance praise|what (people|readers) are saying"),
    (
        "publisher",
        r"also by|also available|books available|other books by|related .{0,20}titles|^\W*by [a-z.]+ [a-z.]+|"
        r"sign up|newsletter|publishing ministry|visit (us|www)|buy the book|read an excerpt|about the publisher|"
        r"free ebook|editor-in-chief|advisory board",
    ),
    (
        "about the author",
        r"\b(is|was) the (author|bestselling author|co-?author) of\b|\b(his|her) (first|previous) book",
    ),
    ("dedication", r"^\W*(\d+\s+)?dedication\b|\bthis book is dedicated\b"),
    ("epigraph", r"^\W*(\d+\s+)?epigraphs?\b"),
)


def front_kind(text):
    """What a page before the first section is: "short", "contents", "copyright", "praise", "publisher",
    "about the author", "dedication" or "epigraph"; "" when it may be the book's own text."""
    words = text.split()
    n = len(words)
    if n < FRONT_WORDS:
        return "short"
    low = text.lower()
    for kind, rx in _FRONT:
        if re.search(rx, low):
            return kind
    sentences = len(_SENTENCE.findall(text))
    alpha = [w for w in words if w[:1].isalpha()]
    if alpha and sum(w[0].isupper() for w in alpha) > 0.5 * len(alpha) and sentences <= n / 40:
        return "contents"  # a list of titles (the contents continued, a series, credits), not sentences
    if re.search(r"[“\"‘][^”\"’]{20,}[”\"’]\s*[—–-]\s*[A-Z]", text) or (
        re.match(r"\W*[“\"‘]", text) and re.search(r"[—–]\s*[A-Z]|author of", text)
    ):
        return "praise"  # quoted endorsements: “...” —Name
    if re.search(r"\b[A-Z]{2,}(?: [A-Z]\.)?(?: [A-Z]{2,})+ (is|was) (an?|the)\b", text):
        return "about the author"  # "JANE DOE is a ..."
    if n < 60 and re.match(r"\W*(for|to|in memory of|dedicated to)\b", low):
        return "dedication"
    if n < 90 and (re.search(r"[—–]\s*[A-Z]", text) or re.search(r"\b\d+:\d+\b", text)):
        return "epigraph"  # a short quotation and whom it is from
    return ""


def front_checks(bid, rec, pages, first, skip, kept):
    """CHECK lines for pages before the first section that are left out but may be the book's own text."""
    out = []
    for p in pages:
        if p["page"] < first and p["page"] not in skip and p["page"] not in kept and p["paras"]:
            if not front_kind(p["text"]):
                out.append(
                    f"{bid}: PDF p. {p['page']} ({len(p['text'].split())} words) is before the first section, so "
                    "it is left out, but it is not contents, copyright, praise or a publisher's page; to keep it, "
                    f'add "{rec}" = [{p["page"]}] to library.toml [keep_front], or accept this line'
                )
    return out


def structure_checks(bid, divs, pages):
    """Flag capture structure that looks wrong (fix with `bookcap structure set`, then rebuild)."""
    out, n = [], (pages[-1]["page"] if pages else 0)
    text = {p["page"]: p.get("text", "") for p in pages}
    body = [d for d in divs if d["kind"] in ("chapter", "part", "appendix")]
    for d in body:
        span = d["pdf_end"] - d["pdf_page"] + 1
        if span > max(60, 0.3 * n):
            out.append(
                f"{bid}: '{d['title']}' spans {span} pages (pp. {d['pdf_page']}-{d['pdf_end']}); chapters missing?"
            )
    for d in divs:
        t = d["title"]
        if re.search(r"\bchapter\s+\S+:?\s+chapter\b", t, re.I) or re.search(r"\bCHAPTER$", t):
            out.append(f"{bid}: garbled title '{t}'")
    titles = [d["title"].lower() for d in body]
    for t in set(titles):
        if titles.count(t) > 2 and not re.match(r"(chapter|part|interlude|intermission)\b", t):
            out.append(f"{bid}: title '{t}' repeated {titles.count(t)} times")
    for d in divs:
        if not is_index(d):
            continue
        odd = [
            p
            for p in range(d["pdf_page"], d["pdf_end"] + 1)
            if len(text.get(p, "").split()) > 60
            and len(re.findall(r",\s*\d", text.get(p, ""))) < len(text.get(p, "").split()) / 25
            and len(re.findall(r"[a-z][.?!][\"”’]? [A-Z]", text.get(p, ""))) >= len(text.get(p, "").split()) / 40
        ]
        if len(odd) >= 3:
            out.append(
                f"{bid}: {len(odd)} pages in '{d['title']}' don't look like index (e.g. pp. {odd[:5]}); content would be dropped"
            )
    if body and body[-1]["pdf_end"] - body[-1]["pdf_page"] > 60 and not [d for d in divs if d["kind"] == "back"]:
        out.append(f"{bid}: no back matter after p. {body[-1]['pdf_page']}")
    return out


def split_accepted(checks, ok):
    """Split CHECK lines into (still shown, accepted) by exact match against library.toml [structure_ok],
    plus the accepted entries that no longer fire (stale: the book changed, so re-check and remove them)."""
    shown = [c for c in checks if c not in ok]
    accepted = [c for c in checks if c in ok]
    stale = sorted(set(ok) - set(checks))
    return shown, accepted, stale


def is_dropped(d):
    """The book's own index, and samples of other books the publisher appended (not this book's text)."""
    return is_index(d) or re.match(r"(excerpt|bonus sample)\b", d["title"].strip().lower()) is not None


def is_index(d):
    return d["kind"] == "back" and d["title"].strip().lower() in ("index", "general index", "subject index")


def previous_build():
    """The last finished build's manifest entries by record, to keep a book whose output can't be read now."""
    try:
        return {b["record"]: b for b in json.loads((OUT / "manifest.json").read_text())}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def keep_previous(prev, rec, before_copy=None):
    """Copy a book's library files from the last build into this one. Returns its manifest entry, or None
    when the last build has no complete copy of it. before_copy(entry) runs first (to claim the names)."""
    b = prev.get(rec)
    if not b or not b.get("files") or not all((TEXT / f["file"]).is_file() for f in b["files"]):
        return None
    if before_copy:
        before_copy(b)
    for f in b["files"]:
        shutil.copy2(TEXT / f["file"], TEXT_NEW / f["file"])
    return b


def main():  # noqa: C901
    if not W.is_dir():
        sys.exit(f"bookcap books folder not found: {W} (library.toml books, or BOOKCAP_HOME)")
    sheet = have_read()
    notes = notes_by_file()
    recs = sorted(r for r in os.listdir(W) if (W / r / "manifest.json").exists() and r not in EXCLUDE)
    for d in (TEXT, BRIEFS):  # inputs found: only now is anything written
        d.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(TEXT_NEW, ignore_errors=True)  # left by a build that stopped part way
    TEXT_NEW.mkdir(parents=True)
    manifest, problems, skipped = [], [], []
    db = sqlite3.connect(":memory:")  # built only as a check; search uses _lib.py's index of the Drive files
    for t in ("p", "h", "hf"):
        db.execute(f"drop table if exists {t}")
    db.execute(
        "create virtual table p using fts5(book unindexed, file unindexed, page unindexed, label unindexed, chapter unindexed, text, tokenize='porter unicode61')"
    )
    db.execute("create table h(book, page, kind, text)")
    used_notes = set()
    checks, restored, doubts = [], [], []
    prev = previous_build()

    # Library file names in this build: name_key -> the book holding it. Two books whose files would have the
    # same name (a PDF and its rescan, or two books with one title) are told apart by record_tag: a book that
    # had the plain name in the last build keeps it, else the book registered first gets it, so neither adding
    # a book nor finishing an older one renames a book already in the library. A book kept from the last
    # build keeps its file name as it is.
    holders = {}
    clashes = []

    def tagged(entry, tag):
        """Rename a built book's files in this build to carry `tag`."""
        for f in entry["files"]:
            stem = f["file"][: -len(".md")]
            part = re.search(r" \(Part \d+ of \d+\)$", stem)
            cut = part.start() if part else len(stem)
            new = f"{stem[:cut]} ({tag}){stem[cut:]}.md"
            dpart = re.search(r" \(Part \d+ of \d+\)$", f["drive"])
            dcut = dpart.start() if dpart else len(f["drive"])
            (TEXT_NEW / f["file"]).rename(TEXT_NEW / new)
            db.execute("update p set file=? where book=? and file=?", (new, entry["id"], f["file"]))
            f["file"], f["drive"] = new, f"{f['drive'][:dcut]} ({tag}){f['drive'][dcut:]}"

    def claim(key, rec, created, kept=False):
        """Whether this book gets the plain file name (True) or its record_tag (False)."""
        h = holders.get(key)
        # who has the better right to the plain name: the book that had it in the last build, then the
        # book registered first
        prior = any(name_key(f["file"]) == key for f in (prev.get(rec) or {}).get("files") or [])
        rank = (not (kept or prior), created, rec)
        if h is None:
            holders[key] = {"rec": rec, "created": created, "kept": kept, "rank": rank, "entry": None}
            return True
        if kept or (not h["kept"] and rank < h["rank"]):
            if h["kept"]:  # two kept books share a name (a build before 1.2.0): nothing to rename here
                clashes.append(f"{h['rec']} and {rec} were built with the same library file name; rebuild both")
                return True
            tagged(h["entry"], record_tag(h["rec"]))
            clashes.append(
                f"{h['rec']} and {rec} have the same library file name: {h['rec']} gets '({record_tag(h['rec'])})'"
            )
            holders[key] = {"rec": rec, "created": created, "kept": kept, "rank": rank, "entry": None}
            return True
        clashes.append(f"{h['rec']} and {rec} have the same library file name: {rec} gets '({record_tag(rec)})'")
        return False

    def unreadable(why, rec):  # a book that can't be read now keeps its last build's library file, if any
        kept = keep_previous(
            prev,
            rec,
            lambda b: [claim(k, rec, "", kept=True) for k in sorted({name_key(f["file"]) for f in b["files"]})],
        )
        if kept:
            manifest.append(kept)
            if kept.get("note"):
                used_notes.add(kept["note"])
            return why + "; its library file from the last build is kept unchanged"
        return why

    mans = {rec: read_manifest(W / rec / "manifest.json") for rec in recs}
    ids = book_ids(recs, mans, prev)
    readers = [
        r
        for r, m in mans.items()
        if not isinstance(m, Exception) and finished(r, m) and (m.get("source") or {}).get("type") != "epub"
    ]
    pool = concurrent.futures.ThreadPoolExecutor(4)  # reading the PDFs takes longer than all the rest
    layouts = {r: pool.submit(pdf_layout, r) for r in readers}
    for rec in recs:
        bid = ids[rec]
        man = mans[rec]
        if isinstance(man, Exception):
            e = man
            skipped.append(unreadable(f"{bid}: its manifest.json could not be read ({type(e).__name__}: {e})", rec))
            continue
        if not finished(rec, man):
            skipped.append(f"{bid}: not finished (state {man.get('state')}); run bookcap on it first")
            continue
        try:
            if (man.get("source") or {}).get("type") == "epub":
                pages, epub_divs = load_epub(draft_markdown(rec, man).read_text())
                fb = 0
            else:
                pages, fb = load_pages(rec, man)
                epub_divs = None
            divs = divisions(rec, pages[-1]["page"] if pages else 0, epub_divs)
            changes = []
            if epub_divs is None and any(p["reader"] for p in pages):
                try:
                    changes = restore_lines(rec, pages, divs, layouts.pop(rec).result())
                except NoPdfError as e:
                    doubts.append(f"{bid}: not checked for lines the reader left out ({e})")
        except (OSError, ValueError, KeyError) as e:
            skipped.append(unreadable(f"{bid}: its bookcap output could not be read ({type(e).__name__}: {e})", rec))
            continue
        src = man.get("source", {})
        short = re.sub(r"\s*\(rescan\)\s*", "", src.get("title", bid))
        author = src.get("author", "")
        row = (
            next((r for r in sheet if r["full"] == SHEET_TITLE[rec]), None)
            if rec in SHEET_TITLE
            else match_title(short, author, sheet, lambda r: r["full"])
        )
        if not row:
            problems.append(f"{bid}: no Have Read row")
            row = {"full": f"{short} by {author}", "read": "", "category": ""}
        full = row["full"]
        title, _, by = full.rpartition(" by ")
        title = title or full
        author = by or author
        nshort = re.split(r"[:]", title)[0].strip()
        nfile = match_title(nshort, author, list(notes), lambda n: n) or match_title(
            short, author, list(notes), lambda n: n
        )
        fm, body = ({}, "")
        if nfile:
            fm, body = front_matter(notes[nfile].read_text())
            used_notes.add(nfile)
        skip = set()
        for d in divs:
            if is_dropped(d):
                skip |= set(range(d["pdf_page"], d["pdf_end"] + 1))
        checks += structure_checks(bid, divs, pages)
        first = min((d["pdf_page"] for d in divs), default=1)
        kept_front = set(S.KEEP_FRONT.get(rec, []))  # chosen by hand: none unless library.toml names them
        checks += front_checks(bid, rec, pages, first, skip, kept_front)
        fixes = page_fixes(rec)
        pictured = {x["pdf_page"] for x in fixes}  # a page that is one picture has no text, but can have highlights
        keep = [
            p
            for p in pages
            if (p["page"] >= first or p["page"] in kept_front)
            and p["page"] not in skip
            and (p["paras"] or p["page"] in pictured)
        ]
        kept_pages = {p["page"] for p in keep}
        restored += [
            f"{bid} PDF p. {c.page}, {c.kind}: {c.text}"
            for c in changes
            if c.page in kept_pages and c.kind not in ("unsure", "last mark")
        ]
        marks = sum(1 for c in changes if c.page in kept_pages and c.kind == "last mark")
        if marks:
            restored.append(
                f"{bid}: the last character of a page's first paragraph, pages: {marks} "
                f"(page_coverage.py {rec} --all lists them)"
            )
        unsure = sum(1 for c in changes if c.page in kept_pages and c.kind == "unsure")
        if unsure:
            doubts.append(f"{bid}: printed lines not in its text: {unsure} (page_coverage.py {rec} lists them)")
        if epub_divs is None and captured(rec):
            titles = {}
            for d in divs:
                titles.setdefault(d["pdf_page"], []).append(d["title"])
            whole = continued_labels(pages, titles)
            for p in pages:
                p["label"] = whole[p["page"]]
        labels = {p["page"]: p["label"] for p in pages if p["label"]}  # the printed page numbers
        unit = "PDF" if epub_divs is None else "file page"
        intro = "book_file_intro"
        if labels:
            intro = "book_file_intro_printed"
        elif epub_divs is None and reader_numbers_only(rec):
            intro = "book_file_intro_reader"
        outline = body.strip() if fm.get("source") == "gdoc" else ""
        hl = parse_highlights(body) if body and not outline else []
        checks += [f"{bid}: {x}" for x in fix_pages(hl, keep, fixes)]
        stats = pin(hl, keep) if hl else {}
        checks += [f"{bid}: {x}" for x in page_doubts(hl)]
        exact_pages = set_printed(hl, printed_pages(nfile), labels)
        by_page = {}
        for h in hl:
            if "page" in h:
                by_page.setdefault(h["page"], []).append(h)
        pending = [d for d in divs if not is_dropped(d)]  # sorted; a division whose first page has no text still opens
        blocks, cur = [], None
        for p in keep:
            while pending and pending[0]["pdf_page"] <= p["page"]:
                d = pending.pop(0)
                cur = d
                blocks.append(("div", d, f"\n## {d['title']}\n"))
            s = f"\n{marker(p['page'], p['label'], bool(labels), unit)}\n" + "".join(f"\n{x}\n" for x in p["paras"])
            for h in by_page.get(p["page"], []):
                if h["kind"] == "text":
                    s += (
                        "\n★ "
                        + ("(page approximate) " if h.get("approx") else "")
                        + h["text"].replace("\n", " / ")
                        + "\n"
                    )
                else:
                    s += f"\n★ Picture{' (page approximate)' if h.get('approx') else ''}: " + h["text"] + "\n"
            blocks.append(("page", p, s))
            db.execute(
                "insert into p values (?,?,?,?,?,?)",
                (bid, "", p["page"], p["label"], cur["title"] if cur else "", p["text"]),
            )
            for h in by_page.get(p["page"], []):
                db.execute("insert into h values (?,?,?,?)", (bid, p["page"], h["kind"], h["text"]))
        hsec = highlights_section(hl, labels, unit)
        total = sum(len(b[2]) for b in blocks) + len(hsec)
        nparts = max(1, -(-total // MAX_CHARS))

        def fits(pts):  # 8k left for each file's header
            return (
                max(sum(len(x[2]) for x in pt) + (len(hsec) if k == 0 else 0) for k, pt in enumerate(pts))  # noqa: B023
                <= MAX_CHARS - 8000
            )

        while True:  # balanced split at a chapter start; else at a page; add a part only if neither fits the cap
            parts = next(
                (
                    pt
                    for sl in (0.1, 0.03, 0.0)
                    for pt in [split_parts(blocks, len(hsec), total, nparts, sl)]
                    if fits(pt)
                ),
                None,
            )
            if parts or nparts >= 6:
                break
            nparts += 1
        parts = parts or split_parts(blocks, len(hsec), total, nparts)
        fshort = re.split(r"[:–—]", title)[0].strip()
        fauthor = re.split(r",| & | and ", author)[0].strip()
        files = []
        parts = [p for p in parts if any(b[0] == "page" for b in p)]
        if not parts:
            problems.append(f"{bid}: no text at all")
            continue
        key = name_key(f"{fshort} - {fauthor}.md".replace("/", "-").replace("?", ""))
        tag = "" if claim(key, rec, man.get("created") or "") else f" ({record_tag(rec)})"
        for i, part in enumerate(parts, 1):
            pp = [b[1]["page"] for b in part if b[0] == "page"]
            suffix = f" (Part {i} of {len(parts)})" if len(parts) > 1 else ""
            fname = f"{fshort} - {fauthor}{tag}{suffix}.md".replace("/", "-").replace("?", "")
            contents = "\n".join(
                f"- {d['title']}: {ref(d['pdf_page'], labels.get(d['pdf_page'], ''), bool(labels), unit)}"
                for d in (b[1] for b in part if b[0] == "div")
            )
            head = (
                f"# {title}{suffix}\n\n"
                f"**Author:** {author} · **Book id:** `{bid}` · **{'Pages' if epub_divs is not None else 'PDF pages'} in this file:** {pp[0]}–{pp[-1]}"
                f" of {pages[-1]['page']}\n\n"
                + S.text(intro, unit=unit)
                + (S.text("book_highlights_first", where="This file" if i == 1 else "Part 1") if hsec else "")
                + f"## Contents of this file\n\n{contents}\n\n---\n"
            )
            if hsec and i == 1:
                head += hsec
            if outline and i == 1:
                head += S.text("own_notes_intro") + re.sub(r"^# .*\n", "", outline) + "\n\n---\n"
                db.execute("insert into h values (?,?,?,?)", (bid, 0, "notes", outline))
            text = head + "".join(b[2] for b in part)
            (TEXT_NEW / fname).write_text(text)
            files.append(
                {
                    "file": fname,
                    "drive": f"{S.BOOK_FILE_PREFIX}{full}{tag}{suffix}",
                    "pages": [pp[0], pp[-1]],
                    "chars": len(text),
                }
            )
            for p in pp:
                db.execute("update p set file=? where book=? and page=?", (fname, bid, p))
        brief = [
            f"# {title} — {author}\n`{bid}` · {pages[-1]['page']} PDF pages · category: {row['category'] or fm.get('category', '')}\n"
        ]
        ptext = {p["page"]: p["text"] for p in keep}
        for d in divs:
            if is_dropped(d):
                continue
            op = " ".join(
                ptext.get(x, "") for x in range(d["pdf_page"], min(d["pdf_end"], d["pdf_page"] + 1) + 1)
            ).split()[:120]
            brief.append(f"## {d['title']} ({d['kind']}, pp. {d['pdf_page']}–{d['pdf_end']})\n{' '.join(op)}\n")
        (BRIEFS / f"{bid}.md").write_text("\n".join(brief))
        entry = {
            "id": bid,
            "record": rec,
            "title": title,
            "author": author,
            "full": full,
            "read": row["read"] or fm.get("read", ""),
            "category": row["category"] or fm.get("category", ""),
            "note": nfile,
            "highlights": len(hl),
            "outline_notes": bool(outline),
            "pin": stats,
            "printed": exact_pages,
            "files": files,
            "pdf_pages": pages[-1]["page"],
            "page_unit": unit,
            "labels": labels,
            "words": sum(len(p["text"].split()) for p in keep),
            "pdftext_pages": fb,
        }
        manifest.append(entry)
        if not tag:
            holders[key]["entry"] = entry
        print(f"{bid[:40]:40s} parts={len(parts)} pdftext_pages={fb} hl={len(hl):3d} {stats}", file=sys.stderr)
    pool.shutdown()
    db.execute(
        "create virtual table hf using fts5(book unindexed, page unindexed, kind unindexed, text, tokenize='porter unicode61')"
    )
    db.execute("insert into hf select book, page, kind, text from h")
    db.commit()
    db.close()
    unused = sorted(set(notes) - used_notes)
    # every book is built: only now does this run's Text/ replace the previous one
    old = OUT / ".Text.old"
    shutil.rmtree(old, ignore_errors=True)
    if TEXT.exists():
        TEXT.rename(old)
    TEXT_NEW.rename(TEXT)
    shutil.rmtree(old, ignore_errors=True)
    tmp = OUT / ".manifest.json.tmp"
    with open(tmp, "w") as f:
        json.dump(manifest, f, indent=1, ensure_ascii=False)
    tmp.replace(OUT / "manifest.json")
    print(
        f"\n{len(manifest)} books, {len({f['file'].lower() for b in manifest for f in b['files']})} Text files, "
        f"{sum(b['highlights'] for b in manifest)} highlights, {len(skipped)} skipped",
        file=sys.stderr,
    )
    for p in skipped:
        print("SKIPPED", p, file=sys.stderr)
    seen = {}
    for b in manifest:  # (only a book kept from the last build can still share an id: built before 1.2.0)
        if b.get("id") in seen:
            clashes.append(f"{seen[b['id']]} and {b['record']} have the same Book id `{b['id']}`; rebuild both")
        seen.setdefault(b.get("id"), b["record"])
    for c in clashes:
        print("NAME CLASH", c, file=sys.stderr)
    for p in problems:
        print("PROBLEM", p, file=sys.stderr)
    for r in restored:
        print("RESTORED", r, file=sys.stderr)
    for d in doubts:
        print("IN DOUBT", d, file=sys.stderr)
    shown, accepted, stale = split_accepted(checks, S.STRUCTURE_OK)
    for c in shown:
        print("CHECK", c, file=sys.stderr)
    if accepted:
        print(f"CHECK {len(accepted)} accepted (library.toml [structure_ok])", file=sys.stderr)
    for c in stale:
        print("STALE structure_ok entry (no longer raised; re-check, then remove):", c, file=sys.stderr)
    for u in unused:
        print("NOTE WITHOUT BOOK", u, file=sys.stderr)


if __name__ == "__main__":
    main()
