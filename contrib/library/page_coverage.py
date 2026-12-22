"""Which PDF pages the library leaves out, and where a library page's text differs from its PDF page. Read only.

    .venv/bin/python contrib/library/page_coverage.py [RECORD ...] [-o report.md] [--all]

Reads the last build (build_library.py's Text/ files and manifest.json), each book's record and its PDF
(pdftotext, pdftoppm). Writes only the report: to stdout, or to -o. Nothing else is changed, and the
library files are as build_library.py wrote them. EPUB books have no PDF pages and are left out.

Each PDF page that is in no library file is one of:

  blank            no text in the PDF and next to no ink on the page
  front matter     before the book's first section and, by its look, contents, copyright, praise, a
                   publisher's page, an author's note on the author, a dedication or an epigraph (the
                   kind is given), or under 30 words
  back matter      the book's own index, or a sample of another book the publisher appended
  picture          ink but no text: a figure, map, photo or a page scanned with no text layer. Words
                   printed in a figure are left out of the text on purpose (bookcap/figures.py), so a
                   picture is never read here: look at the PDF page.
  possibly missed  30 words or more before the first section that look like the book's own text; the
                   build flags these too, and library.toml [keep_front] puts one in the library
  unexplained      anything else

Each page that is in the library is compared word for word with the PDF's text layer for that page
(curly and straight apostrophes are the same; case and punctuation are ignored):

  missing passage  a run of 12 or more of the PDF page's words that is on no nearby library page, and
                   whose words are mostly not on this one either (the same words in another order, as in a
                   table read row by row, are not reported)
  on another page  most of the PDF page's words are on the library page before or after, not this one
  repeated         the end of a library page is repeated at the start of the next one, and the PDF has it
                   only once (text the book itself prints twice is not reported)
  restored line    a line the reader left out, or words of the next page it put on this one, that the build
                   corrected from the PDF (reader_gaps.py): read it against the page
  last mark        the last character of the page's first paragraph, which the reader left out and the build put
                   back in the same way; only counted, unless --all is given
  line in doubt    a printed line of three words or more (or a web address, or the first or last line of the
                   page) that is not in the text and that the build could not place

A page read against the print is not reported again: its entry in the book's pages.json then has
"page_text_checked": true, and page_text is as it should be.

A page whose text came from the PDF layer (no reader text) matches it and is not compared further. These
are flags for review, never corrections: nothing here replaces any text.

A book that can't be checked (its PDF can't be read, say) is named in the report under "Not checked", with the
reason, and is in none of the counts. Exit status:

  0  every built book was checked
  1  no build to check, or a record named that is not in it (no report)
  2  the report was written, but some books could not be checked
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_library as L  # noqa: E402  (puts settings and the repository on sys.path)
from pageref import PAGE_RE, marker_page  # noqa: E402

RUN = 12  # words in a row: shorter runs differ for small reasons (a hyphen, a running head)
SHINGLE = 5
INK = 0.004  # share of dark pixels below which a page with no text is blank (a page number is less)
_APOS = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "`": "'"})
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


def words(text: str) -> list[str]:
    return _WORD.findall(text.translate(_APOS).lower())


def shingles(ws: list[str], k: int = SHINGLE) -> set[tuple]:
    return {tuple(ws[i : i + k]) for i in range(len(ws) - k + 1)}


def library_pages(entry: dict) -> dict[int, str]:
    """PDF page -> its text in the book's library files (headings and ★ highlight lines left out)."""
    md = "".join((L.TEXT / f["file"]).read_text(encoding="utf-8") for f in entry["files"])
    out, ms = {}, list(PAGE_RE.finditer(md))
    for i, m in enumerate(ms):
        body = md[m.end() : ms[i + 1].start() if i + 1 < len(ms) else len(md)]
        body = "\n".join(x for x in body.splitlines() if not x.startswith(("#", "★", "---")))
        out[marker_page(m)[0]] = out.get(marker_page(m)[0], "") + body
    return out


def ink(pdf: Path, page: int) -> float:
    """Share of dark pixels on a PDF page, rendered small and grey; -1 when it can't be rendered."""
    r = subprocess.run(
        ["pdftoppm", "-f", str(page), "-l", str(page), "-r", "30", "-gray", str(pdf)], capture_output=True
    )
    m = re.match(rb"P5\s+(\d+)\s+(\d+)\s+(\d+)\s", r.stdout)
    if r.returncode or not m:
        return -1.0
    px = r.stdout[m.end() :]
    return sum(1 for b in px if b < 160) / max(1, len(px))


def find(run: list[str], ws: list[str]) -> int:
    """Times a run of words occurs in a list of words."""
    k = len(run)
    return sum(1 for i in range(len(ws) - k + 1) if ws[i : i + k] == run)


def missing_runs(layer: list[str], found: set[tuple], bag: collections.Counter) -> list[tuple[int, int]]:
    """(start, length) of each run of RUN or more PDF words that no found shingle covers and whose words are
    mostly not in bag (the library page's words)."""
    covered = [False] * len(layer)
    for i in range(len(layer) - SHINGLE + 1):
        if tuple(layer[i : i + SHINGLE]) in found:
            for j in range(i, i + SHINGLE):
                covered[j] = True
    if len(layer) < SHINGLE:
        return []
    runs, i = [], 0
    while i < len(layer):
        if covered[i]:
            i += 1
            continue
        j = i
        while j < len(layer) and not covered[j]:
            j += 1
        if j - i >= RUN and sum(1 for w in layer[i:j] if bag[w]) < 0.5 * (j - i):
            runs.append((i, j - i))
        i = j
    return runs


def compare(n: int, layer: list[str], lib: dict[int, list[str]], next_layer: list[str]) -> list[str]:
    """What differs between PDF page n's text layer and library page n ([] when nothing)."""
    own = lib[n]
    out = []
    if len(layer) >= 20:
        mine = shingles(own)
        near = shingles(lib.get(n - 1, [])) | shingles(lib.get(n + 1, []))
        sh = [tuple(layer[i : i + SHINGLE]) for i in range(len(layer) - SHINGLE + 1)]
        on_own = sum(1 for s in sh if s in mine) / len(sh)
        on_near = sum(1 for s in sh if s not in mine and s in near) / len(sh)
        if on_own < 0.2 and on_near >= 0.6:
            side = n - 1 if shingles(lib.get(n - 1, [])) & set(sh) else n + 1
            out.append(f"on another page: most of its text is on library page {side}")
        else:
            for start, k in missing_runs(layer, mine | near, collections.Counter(own)):
                out.append(f"missing passage: {k} words, from “{' '.join(layer[start : start + 6])} …”")
    if n + 1 in lib:
        nxt = lib[n + 1]
        k = next((k for k in range(min(len(own), len(nxt), 400), 7, -1) if own[-k:] == nxt[:k]), 0)
        if k and find(own[-k:], layer + next_layer) < 2:
            out.append(f"repeated: its last {k} words open library page {n + 1} too, once in the PDF")
    return out


def check_book(entry: dict) -> dict:
    """The report rows for one built book: {"left_out": {kind: [(page, note)]}, "differs": [(page, note)], ...}."""
    rec = entry["record"]
    man = json.loads((L.W / rec / "manifest.json").read_text())
    if (man.get("source") or {}).get("type") == "epub":
        return {"record": rec, "epub": True}
    pages, _ = L.load_pages(rec, man)
    npages = pages[-1]["page"] if pages else 0
    divs = L.divisions(rec, npages)
    try:
        changes = L.restore_lines(rec, pages, divs)  # as the build does
    except L.NoPdfError:
        changes = []  # final_pdf's reason is given just below
    skip = set()
    for d in divs:
        if L.is_dropped(d):
            skip |= set(range(d["pdf_page"], d["pdf_end"] + 1))
    first = min((d["pdf_page"] for d in divs), default=1)
    pdf, layer_text = L.final_pdf(rec), L.pdf_text(rec)
    if layer_text and not layer_text[-1].strip():
        layer_text = layer_text[:-1]  # pdftotext ends with a form feed
    by_page = {p["page"]: p for p in pages}
    in_lib = library_pages(entry)
    lib = {n: words(t) for n, t in in_lib.items()}
    reader = {p["page"] for p in pages if p["reader"]}  # their library text is the reader's, not the PDF layer's
    left_out: dict[str, list] = collections.defaultdict(list)
    differs = []
    for n in range(1, len(layer_text) + 1):
        layer = words(layer_text[n - 1])
        if n in lib:
            if n in reader:
                nxt = words(layer_text[n]) if n < len(layer_text) else []
                differs += [(n, x) for x in compare(n, layer, lib, nxt)]
            continue
        text = by_page[n]["text"] if n in by_page else ""
        nw = max(len(layer), len(text.split()))
        if n in skip:
            title = next(d["title"] for d in divs if d["pdf_page"] <= n <= d["pdf_end"] and L.is_dropped(d))
            left_out["back matter"].append((n, title))
        elif nw < 5:
            share = ink(pdf, n)
            if 0 <= share < INK:
                left_out["blank"].append((n, ""))
            else:
                left_out["picture"].append((n, f"{share:.0%} ink" if share >= 0 else "could not be rendered"))
        elif n < first:
            kind = L.front_kind(text or " ".join(layer))
            if kind:
                left_out["front matter"].append((n, kind))
            elif n in set(L.S.KEEP_FRONT.get(rec, [])):
                left_out["unexplained"].append((n, "named in [keep_front] but not in the library file"))
            else:
                left_out["possibly missed"].append((n, f"{nw} words"))
        else:
            left_out["unexplained"].append((n, f"{nw} words"))
    for c in changes:
        if c.page in lib:
            what = {"unsure": "line in doubt:", "last mark": "last mark:"}.get(c.kind, f"restored line: {c.kind},")
            differs.append((c.page, f"{what} “{c.text}”"))
    differs.sort(key=lambda d: d[0])
    return {
        "record": rec,
        "book": entry.get("id", rec),
        "pdf_pages": len(layer_text),
        "in_library": sum(1 for n in lib if 1 <= n <= len(layer_text)),
        "left_out": dict(left_out),
        "differs": differs,
    }


LISTED = ("possibly missed", "picture", "unexplained")  # left-out kinds listed page by page (--all: every kind)
DIFFERS = ("missing passage", "on another page", "repeated", "restored line", "last mark", "line in doubt")
KINDS = ("blank", "front matter", "back matter", "picture", "possibly missed", "unexplained")


def render(rows: list[dict], everything: bool = False, unchecked: list[tuple[str, str]] | None = None) -> str:
    """The report. unchecked: (record, why) for each book that could not be checked."""
    unchecked = unchecked or []
    books = [r for r in rows if not r.get("epub")]
    total = collections.Counter()
    for r in books:
        for k, v in r["left_out"].items():
            total[k] += len(v)
    kinds = collections.Counter(x.split(":")[0] for r in books for _, x in r["differs"])
    out = [
        "# Library page coverage",
        "",
        f"{len(books)} PDF books checked"
        + (f", {len(unchecked)} could not be (see Not checked)" if unchecked else "")
        + f" ({len(rows) - len(books)} EPUB books have no PDF pages). "
        f"PDF pages: {sum(r['pdf_pages'] for r in books):,}; in the library: {sum(r['in_library'] for r in books):,}; "
        f"left out: {sum(total.values()):,}.",
        "",
        "| Left out | Pages |",
        "|---|---:|",
        *(f"| {k} | {total[k]:,} |" for k in KINDS),
        "",
        "| Library page differs from its PDF page | Pages |",
        "|---|---:|",
        *(f"| {k} | {kinds[k]:,} |" for k in DIFFERS),
        "",
        "Read only: nothing was changed. contrib/library/page_coverage.py says what each kind means.",
    ]
    if unchecked:
        out += ["", "## Not checked", "", "These books are in none of the counts above:", ""]
        out += [f"- {rec}: {why}" for rec, why in sorted(unchecked)]
    for r in sorted(books, key=lambda r: r["book"]):
        listed = [(n, k, note) for k, v in r["left_out"].items() if everything or k in LISTED for n, note in v]
        differs = [(n, note) for n, note in r["differs"] if everything or not note.startswith("last mark:")]
        if not listed and not differs:
            continue
        counts = ", ".join(f"{k} {len(r['left_out'][k])}" for k in KINDS if r["left_out"].get(k))
        out += [
            "",
            f"## {r['book']}",
            "",
            f"PDF pages {r['pdf_pages']}, in the library {r['in_library']}; left out: {counts or 'none'}.",
            "",
        ]
        for n, k, note in sorted(listed):
            out.append(f"- PDF p. {n}: left out, {k}" + (f" ({note})" if note else ""))
        for n, note in differs:
            out.append(f"- PDF p. {n}: {note}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("records", nargs="*", help="only these bookcap records (default: every built book)")
    ap.add_argument("-o", "--output", type=Path, help="write the report here instead of to stdout")
    ap.add_argument(
        "--all", action="store_true", help="list every page left out and every last mark, not just what to look at"
    )
    args = ap.parse_args(argv)
    try:
        built = json.loads((L.OUT / "manifest.json").read_text())
    except (OSError, ValueError):
        print(f"no build to check in {L.OUT}: run build_library.py first", file=sys.stderr)
        return 1
    if args.records:
        unknown = set(args.records) - {b["record"] for b in built}
        if unknown:
            print(f"not in the last build: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        built = [b for b in built if b["record"] in args.records]
    rows, unchecked = [], []
    for b in built:
        try:
            rows.append(check_book(b))
        except Exception as e:  # whatever stops one book, the report names it and the rest are checked
            unchecked.append((b["record"], f"{type(e).__name__}: {e}"))
            print(f"{b['record']}: could not be checked ({type(e).__name__}: {e})", file=sys.stderr)
    text = render(rows, args.all, unchecked)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    if unchecked:
        print(f"{len(unchecked)} of {len(built)} books could not be checked: the report names them", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
