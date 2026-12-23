#!/usr/bin/env python3
"""Public OCR accuracy benchmark: convert scans of public-domain books with the real command line and score the
Markdown against Wikisource transcriptions that two volunteers have proofread.

  .venv/bin/python contrib/tools/benchmark.py fetch --out DIR            # download the sample (slow: one request at a time)
  .venv/bin/python contrib/tools/benchmark.py run --out DIR [--work ID]  # convert with bin/bookcap, then score
  .venv/bin/python contrib/tools/benchmark.py score --out DIR            # score again without converting

The sample is contrib/tools/benchmark.toml: page ids and revision ids only, so every run scores the same pages
against the same text. Scans and transcriptions are downloaded to --out, which must be outside this
repository; nothing from them is committed. docs/BENCHMARK.md has the method, the results and their limits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bookcap.util import word_chars, words  # noqa: E402

SAMPLE = Path(__file__).with_suffix(".toml")
API = "https://en.wikisource.org/w/api.php"
AGENT = "book-to-pdf-to-markdown-benchmark/1.0"
IMAGE_HOSTS = ("thumb.wikimedia.org", "upload.wikimedia.org")
WIDTH_PX = 1920  # the widest standard page image Wikimedia serves
PAGE_WIDTH_PT = 432  # 6 inches, so a page image is 320 dpi
MARK = re.compile(r"⟦PDF (\d+)[^⟧]*⟧")
LABEL = re.compile(r"⟦PDF (\d+) · p\. ([^⟧]+)⟧")
NOINCLUDE = re.compile(r"<noinclude>(.*?)</noinclude>", re.S)
REFERENCES = re.compile(r"<references\s*/>|\{\{\s*(?:small)?ref(?:list|s)?\s*(?:\|[^{}]*)?\}\}", re.I)
SPLIT = "BENCHMARKPARTEND"


# --- download ---------------------------------------------------------------------------------------------


class Web:
    """One request at a time with a pause between them, waits when asked to, and a cache on disk."""

    def __init__(self, cache: Path, pause: float = 1.5):
        self.cache, self.pause, self.last = cache, pause, 0.0
        cache.mkdir(parents=True, exist_ok=True)

    def get(self, url: str, data: dict | None = None) -> bytes:
        body = urllib.parse.urlencode(data).encode() if data else None
        f = self.cache / hashlib.sha256(url.encode() + b"\n" + (body or b"")).hexdigest()
        if f.exists():
            return f.read_bytes()
        for attempt in range(5):
            time.sleep(max(0.0, self.last + self.pause - time.monotonic()))
            self.last = time.monotonic()
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": AGENT})
                with urllib.request.urlopen(req, timeout=60) as r:
                    got = r.read()
            except urllib.error.HTTPError as e:
                if e.code not in (429, 503) or attempt == 4:
                    raise
                wait = e.headers.get("Retry-After") or ""
                time.sleep(max(int(wait) if wait.isdigit() else 0, 15 * (attempt + 1)))
                continue
            tmp = f.with_suffix(".part")
            tmp.write_bytes(got)
            tmp.replace(f)
            return got
        raise AssertionError("unreachable")

    def api(self, post: bool = False, **params) -> dict:
        params |= {"format": "json", "formatversion": 2}
        raw = self.get(API, params) if post else self.get(f"{API}?{urllib.parse.urlencode(params)}")
        d = json.loads(raw)
        if "error" in d:
            raise SystemExit(f"Wikisource: {d['error'].get('info', d['error'])}")
        return d


class _Text(HTMLParser):
    """The visible text of a rendered transcription, one line per block; footnote marks are left out."""

    BLOCK = {"p", "div", "br", "tr", "li", "dd", "dt", "table", "h1", "h2", "h3", "h4", "h5", "h6", "hr"}
    VOID = {"br", "hr", "img", "wbr", "input", "link", "meta", "col"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[tuple[str, bool]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        hide = (
            tag in ("style", "script")
            or (tag == "sup" and "reference" in cls)
            or "mw-cite-backlink" in cls
            or "display:none" in (a.get("style") or "").replace(" ", "")
        )
        if tag in self.BLOCK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" ")
        if tag not in self.VOID:
            self.stack.append((tag, hide or self.hidden))

    def handle_endtag(self, tag):
        if any(t == tag for t, _ in self.stack):
            while self.stack.pop()[0] != tag:
                pass
        if tag in self.BLOCK:
            self.out.append("\n")

    @property
    def hidden(self) -> bool:
        return bool(self.stack) and self.stack[-1][1]

    def handle_data(self, data):
        if not self.hidden:
            self.out.append(data.replace("\n", " "))  # a line break in the source is only a space


def html_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    p.close()
    lines = (" ".join(ln.split()) for ln in "".join(p.out).split("\n"))
    return "\n".join(ln for ln in lines if ln)


def parts(raw: str) -> tuple[str, str, str]:
    """(head, body, foot) of a page's wikitext: Wikisource keeps the running head and the page number in
    <noinclude> blocks before and after the text."""
    blocks = list(NOINCLUDE.finditer(raw))
    head = blocks[0] if blocks and not raw[: blocks[0].start()].strip() else None
    foot = blocks[-1] if blocks and not raw[blocks[-1].end() :].strip() and blocks[-1] is not head else None
    body = raw[head.end() if head else 0 : foot.start() if foot else len(raw)]
    head_text = re.sub(r"<pagequality[^>]*>", "", head[1]) if head else ""
    # without the foot's own footnote list, MediaWiki puts the footnotes after the text, where they belong
    return head_text, NOINCLUDE.sub("", body), REFERENCES.sub("", foot[1]) if foot else ""


def fetch_work(web: Web, work: dict, out: Path) -> None:
    d = out / str(work["index"])
    d.mkdir(parents=True, exist_ok=True)
    for n, (_, rev) in enumerate(work["pages"], 1):
        img, txt = d / f"{n:03d}.jpg", d / f"{n:03d}.json"
        if img.exists() and txt.exists():
            continue
        page = web.api(
            action="query", revids=rev, prop="revisions|imageforpage", rvprop="content", rvslots="main",
            prppifpprop="responsiveimages|fullsize",
        )["query"]["pages"][0]  # fmt: skip
        head, body, foot = parts(page["revisions"][0]["slots"]["main"]["content"])
        raw = f"{head}\n\n{SPLIT}\n\n{foot}\n\n{SPLIT}\n\n{body}"
        html = web.api(
            post=True, action="parse", title=page["title"], text=raw, contentmodel="wikitext", prop="text",
            disablelimitreport=1, disableeditsection=1,
        )["parse"]["text"]  # fmt: skip
        im = page["imagesforpage"]
        urls = [*im.get("responsiveimages", {}).values(), im["fullsize"]]
        url = "https:" + next((u for u in urls if f"-{WIDTH_PX}px-" in u), im["fullsize"])
        if urllib.parse.urlsplit(url).hostname not in IMAGE_HOSTS:
            raise SystemExit(f"unexpected image address for revision {rev}: {url}")
        jpg = web.get(url)
        if not jpg.startswith(b"\xff\xd8"):
            raise SystemExit(f"the page image for revision {rev} is not a JPEG")
        text = [t.strip() for t in html_text(html).split(SPLIT)]
        if len(text) != 3:
            raise SystemExit(f"revision {rev}: the running head could not be told from the text")
        txt.write_text(json.dumps(dict(zip(("head", "foot", "body"), text, strict=True))), encoding="utf-8")
        img.write_bytes(jpg)
    print(f"{work['index']}: {len(work['pages'])} pages", flush=True)


# --- convert ----------------------------------------------------------------------------------------------


def scan_pdf(images: list[Path], path: Path) -> None:
    """A PDF of page images with no text layer, like a scanned book."""
    import pikepdf
    from PIL import Image

    pdf = pikepdf.new()
    for jp in images:
        with Image.open(jp) as im:
            (w, h), mode = im.size, im.mode
        st = pikepdf.Stream(pdf, jp.read_bytes())
        st.Type, st.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
        st.Width, st.Height, st.BitsPerComponent = w, h, 8
        st.ColorSpace = pikepdf.Name.DeviceGray if mode == "L" else pikepdf.Name.DeviceRGB
        st.Filter = pikepdf.Name.DCTDecode
        pw, ph = PAGE_WIDTH_PT, round(PAGE_WIDTH_PT * h / w, 2)
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, pw, ph],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=st)),
            Contents=pikepdf.Stream(pdf, f"q {pw} 0 0 {ph} 0 0 cm /Im0 Do Q".encode()),
        )
        pdf.pages.append(pikepdf.Page(page))
    pdf.save(path)


def convert(work: dict, out: Path) -> None:
    """The work's scans through `bin/bookcap add-pdf` and `run`, in a workspace of its own."""
    d = out / str(work["index"])
    images = sorted(d.glob("[0-9][0-9][0-9].jpg"))
    if len(images) != len(work["pages"]):
        raise SystemExit(f"{work['index']}: {len(images)} of {len(work['pages'])} scans; run `fetch` first")
    if (d / "got.md").exists():
        return
    env = dict(os.environ, BOOKCAP_HOME=str(d / "workspace"), BOOKCAP_PYTHON=sys.executable)

    def bookcap(*args: str) -> str:
        r = subprocess.run([str(ROOT / "bin" / "bookcap"), *args], env=env, capture_output=True, text=True)
        (d / "bookcap.log").open("a", encoding="utf-8").write(r.stdout + r.stderr)
        return r.stdout

    books = d / "workspace" / "books"
    if not list(books.glob("*/manifest.json")):
        scan_pdf(images, d / "scan.pdf")
        bookcap("add-pdf", str(d / "scan.pdf"), "--title", f"Sample {work['index']}")
    book = next((m.parent for m in books.glob("*/manifest.json")), None)
    if book is None:
        raise SystemExit(f"{work['index']}: add-pdf failed; see {d / 'bookcap.log'}")
    said = bookcap("run", book.name)  # after a failure, the same command continues the registered book
    md = next((book / "output").glob("Full Text draft - *.md"), None)
    if md is None and "NEEDS_REVIEW" in said:
        # stopped for a person to look at: say so, then go on as they would, so that a book the converter
        # doubts is scored like the others
        (d / "stopped.txt").write_text(said, encoding="utf-8")
        bookcap("accept", book.name, "--note", "benchmark: scored as it is")
        bookcap("run", book.name)
        md = next((book / "output").glob("Full Text draft - *.md"), None)
    if md is None:
        raise SystemExit(f"{work['index']}: no Markdown was written; see {d / 'bookcap.log'}; run this again to retry")
    (d / "got.md").write_bytes(md.read_bytes())


# --- score ------------------------------------------------------------------------------------------------


def pages_of(md: str) -> dict[int, str]:
    """PDF page -> its text in the converted Markdown, without markers, headings' # signs and tags."""
    found = MARK.split(md.split("\n## Transcription notes")[0])
    out: dict[int, str] = {}
    for n, t in zip(found[1::2], found[2::2], strict=True):
        t = re.sub(r"⟦[^⟧]*⟧|\{[^}\n]*\}", " ", t)
        out[int(n)] = out.get(int(n), "") + re.sub(r"^#+\s*", "", t, flags=re.M)
    return out


_SAME = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "—": "-", "–": "-", "‑": "-", "\u00ad": None})  # fmt: skip


def as_printed(s: str) -> str:
    """Text with case, punctuation and accents kept; curly and straight quotes, and kinds of dash, are equal,
    and spaces are ignored (line breaks and spacing around dashes differ between the two sources)."""
    return re.sub(r"\s+", "", re.sub(r"-{2,}", "-", unicodedata.normalize("NFKC", s).translate(_SAME)))


def _errors(truth: str, got: str) -> dict[str, int]:
    from rapidfuzz.distance import Levenshtein

    t, g, tw, gw = word_chars(truth), word_chars(got), words(truth), words(got)
    tp, gp = as_printed(truth), as_printed(got)
    return {
        "chars": len(t), "char_errors": Levenshtein.distance(t, g),
        "words": len(tw), "word_errors": Levenshtein.distance(tw, gw),
        "printed": len(tp), "printed_errors": Levenshtein.distance(tp, gp),
    }  # fmt: skip


def carry_broken_words(pages: list[dict]) -> list[str]:
    """For each page, the start of a word broken over the page turn before it ("permis" of "permis-"), taken off the page
    before: bookcap prints such a word with the second page."""
    carried = [""]
    for p in pages:
        m = re.search(r"(?:^|\s)(\S*\w)[-‐]$", p["body"].rstrip())
        if m:
            p["body"] = p["body"].rstrip()[: m.start(1)].rstrip()
        carried.append(m[1] if m else "")
    return carried[:-1]


def score_page(page: dict, got: str, carried: str = "") -> dict[str, int]:
    """Errors on one page. A running head or page number is not part of the text: whether it was dropped or kept
    is no reading error, so the page is scored against the nearest of the four readings. `margin` and
    `margin_kept` count it instead."""
    best, kept = None, False
    for head in {"", page["head"]}:
        for foot in {"", page["foot"]}:
            # a carried word part comes before a head that was kept, and joins its other half otherwise
            start = f"{carried}- {head} " if head and carried else f"{head} " if head else carried
            e = _errors(f"{start}{page['body']} {foot}", got)
            if best is None or (e["char_errors"], e["chars"]) < (best["char_errors"], best["chars"]):
                best, kept = e, bool(word_chars(head) or word_chars(foot))
    assert best is not None
    return best | {"margin": int(bool(word_chars(page["head"] + page["foot"]))), "margin_kept": int(kept)}


def box_moved(body: str, got: str) -> str:
    """The transcription with one block of up to five whole paragraphs moved to where it fits `got` best. A box or a
    picture's caption set into two columns has no one place in the text: the volunteers put it before the text, after it
    or between any two paragraphs. The words and the order of everything else count as before."""
    from rapidfuzz.distance import Levenshtein

    ps = [p for p in body.split("\n") if word_chars(p)]
    letters, g = [word_chars(p) for p in ps], word_chars(got)
    best, found = Levenshtein.distance("".join(letters), g), body
    for i in range(len(ps)):
        for j in range(i + 1, min(len(ps), i + 5) + 1):
            if not 40 <= sum(map(len, letters[i:j])) <= 2500:
                continue
            rest = [*range(i), *range(j, len(ps))]
            for k in range(len(rest) + 1):
                order = [*rest[:k], *range(i, j), *rest[k:]]
                e = Levenshtein.distance("".join(letters[n] for n in order), g, score_cutoff=best)
                if e < best:
                    best, found = e, "\n".join(ps[n] for n in order)
    return found


def page_number(page: dict, got_label: str) -> dict[str, int]:
    """Whether a page that prints its number was labelled with it ("⟦PDF 9 · p. 53⟧")."""
    want = re.findall(r"\d+", f"{page['head']} {page['foot']}")
    return {"numbered": int(bool(want)), "number_right": int(got_label in want)}


def total(rows: list[dict]) -> dict[str, float]:
    s = {
        k: sum(r[k] for r in rows)
        for k in (
            "chars",
            "char_errors",
            "words",
            "word_errors",
            "printed",
            "printed_errors",
            "margin",
            "margin_kept",
            "numbered",
            "number_right",
        )
    }
    return s | {
        "cer": s["char_errors"] / max(1, s["chars"]),
        "wer": s["word_errors"] / max(1, s["words"]),
        "printed_cer": s["printed_errors"] / max(1, s["printed"]),
    }


def interval(by_work: list[list[dict]], key: str, n: int = 2000) -> tuple[float, float]:
    """95% bootstrap interval that resamples whole works: pages of one book share its type and scan. With a dozen
    works, one of them much worse than the rest, it is a rough guide and tends to be too narrow."""
    rng = random.Random(0)
    got = sorted(
        total([r for w in rng.choices(by_work, k=len(by_work)) for r in w])[key] for _ in range(n)
    )  # fmt: skip
    return got[int(n * 0.025)], got[int(n * 0.975) - 1]


def score(works: list[dict], out: Path, box_anywhere: bool = False) -> dict:
    result: dict = {"works": []}
    by_work = []
    for w in works:
        d = out / str(w["index"])
        md = (d / "got.md").read_text(encoding="utf-8")
        got, labels = pages_of(md), {int(n): x for n, x in LABEL.findall(md)}
        rows = []
        truth = [json.loads((d / f"{n:03d}.json").read_text(encoding="utf-8")) for n in range(1, len(w["pages"]) + 1)]
        carried = carry_broken_words(truth)
        for n, (pageid, rev) in enumerate(w["pages"], 1):
            t, text = truth[n - 1], got.get(n, "")
            r = score_page(t, text, carried[n - 1])
            if box_anywhere:
                moved = score_page(t | {"body": box_moved(t["body"], text)}, text, carried[n - 1])
                r = min(r, moved, key=lambda x: x["char_errors"])
            r |= page_number(truth[n - 1], labels.get(n, ""))
            rows.append({"page": n, "pageid": pageid, "revision": rev, **r})
        by_work.append(rows)
        stopped = (d / "stopped.txt").exists()
        result["works"].append(
            {"index": w["index"], "year": w["year"], "total": total(rows), "stopped": stopped, "pages": rows}
        )
    allrows = [r for rows in by_work for r in rows]
    result["total"] = total(allrows)
    result["interval"] = {k: interval(by_work, k) for k in ("cer", "wer", "printed_cer")}
    scored = sorted(r["char_errors"] / r["chars"] for r in allrows if r["chars"])
    result["median_page_cer"] = scored[len(scored) // 2] if scored else 0.0
    return result


def report(res: dict) -> str:
    pc = lambda x: f"{100 * x:.2f}%"  # noqa: E731
    lines = [
        "| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |",
        "|---|---|---|---|---|---|---|",
    ]
    for w in res["works"]:
        t = w["total"]
        link = f"[{w['index']}](https://en.wikisource.org/?curid={w['index']})"
        lines.append(
            f"| {link} | {w['year']} | {len(w['pages'])} | {t['words']:,} | {pc(t['cer'])} | {pc(t['wer'])} | "
            f"{pc(t['printed_cer'])} |"
        )
    t, i = res["total"], res["interval"]
    cells = [f"**{pc(t[k])}** ({pc(i[k][0])} to {pc(i[k][1])})" for k in ("cer", "wer", "printed_cer")]
    n = sum(len(w["pages"]) for w in res["works"])
    lines.append(f"| **All** (95% interval) | | {n} | {t['words']:,} | " + " | ".join(cells) + " |")
    lines.append(f"\nMedian page: {pc(res['median_page_cer'])} character errors.")
    lines.append(
        f"\nRunning heads and page numbers left in the text: {t['margin_kept']} of the {t['margin']} pages that have them."
    )
    lines.append(
        f"\nPages labelled with the right printed number: {t['number_right']} of the {t['numbered']} that print one."
    )
    stopped = [str(w["index"]) for w in res["works"] if w.get("stopped")]
    lines.append(f"\nStopped for review before they were finished: {', '.join(stopped) or 'none'}.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("command", choices=("fetch", "run", "score"))
    ap.add_argument("--out", required=True, type=Path, help="working folder, outside this repository")
    ap.add_argument("--work", type=int, action="append", help="only this index id (repeatable)")
    ap.add_argument(
        "--box-anywhere", action="store_true", help="don't count where a box set into the columns stands in the text"
    )
    ap.add_argument("--sample", type=Path, default=SAMPLE, help="another list of works, such as benchmark-unseen.toml")
    a = ap.parse_args(argv)
    out = a.out.expanduser().resolve()
    if out == ROOT or ROOT in out.parents:
        ap.error(f"--out must be outside this repository ({ROOT})")
    works = tomllib.loads(a.sample.read_text(encoding="utf-8"))["work"]
    if a.work:
        works = [w for w in works if w["index"] in a.work]
        if not works:
            ap.error("no such work in the sample")
    if a.command == "fetch":
        web = Web(out / "cache")
        for w in works:
            fetch_work(web, w, out)
        return
    if a.command == "run":
        for w in works:
            t0 = time.monotonic()
            convert(w, out)
            print(f"{w['index']}: converted in {time.monotonic() - t0:.0f} s", flush=True)
    res = score(works, out, a.box_anywhere)
    (out / "results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(report(res))


if __name__ == "__main__":
    main()
