#!/usr/bin/env python3
"""Draw the benchmark's works (contrib/tools/benchmark.py; docs/BENCHMARK.md has the rules).

  .venv/bin/python contrib/tools/benchmark_draw.py --cache DIR --first 1 --last 12 > sample.toml

benchmark-works.txt lists the page ids of the 8,258 works in Wikisource's category "Index Validated" on 2026-12-18.
They are shuffled with a fixed seed, and works --first to --last of those that meet the rules are printed, each with
15 consecutive pages and the revision of each page. Volunteers go on editing, so a later run can find newer
revisions, or pages validated since; the .toml samples hold what was drawn.
"""

from __future__ import annotations

import argparse
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchmark import Web

SEED, PAGES, PROOFREAD_TWICE, NO_TEXT = 20261218, 15, 4, 0


def eligible(title: str, wikitext: str) -> int | None:
    """The work's year, when it is English, dated 1800 to 1929, and a PDF or DjVu scan."""

    def field(name):
        m = re.search(rf"\|\s*{name}\s*=[ \t]*(.*)", wikitext)
        return m[1][:40].strip() if m else ""

    year = re.search(r"\b(1[0-9]{3})\b", field("Year"))
    ok = year and 1800 <= int(year[1]) < 1930 and field("Language") in ("en", "")
    return int(year[1]) if year and ok and re.search(r"\.(djvu|pdf)$", title, re.I) else None


def run_of_pages(work: int, quality: dict[int, int | None]) -> int | None:
    """First page of one run of 15 pages, all validated or without text and at least 13 validated."""
    runs = [
        n
        for n in sorted(quality)
        if all(quality.get(k) in (PROOFREAD_TWICE, NO_TEXT) for k in range(n, n + PAGES))
        and sum(quality[k] == PROOFREAD_TWICE for k in range(n, n + PAGES)) >= PAGES - 2
    ]
    return random.Random(work).choice(runs) if len(quality) >= 60 and runs else None


def pages_of_work(web: Web, work: int) -> dict[int, dict]:
    """{scan page number: {"pageid", "lastrevid", "proofread"}} of a work's transcribed pages."""
    by_title: dict[str, dict] = {}
    more: dict = {}
    while True:
        r = web.api(
            action="query", generator="proofreadpagesinindex", gprppiipageid=work, gprppiiprop="ids|title",
            prop="proofread|info", **more,
        )  # fmt: skip
        for p in r.get("query", {}).get("pages", []):
            by_title.setdefault(p["title"], {}).update(p)
        more = r.get("continue", {})
        if not more:
            return {int(t.rsplit("/", 1)[1]): p for t, p in by_title.items() if re.search(r"/\d+$", t)}


def draw(web: Web, last: int):
    """The first `last` works of the draw that meet the rules, as (page id, year, [(page id, revision id)])."""
    order = [int(x) for x in Path(__file__).with_name("benchmark-works.txt").read_text().split()]
    random.Random(SEED).shuffle(order)
    found = 0
    for at in range(0, len(order), 50):
        ids = order[at : at + 50]
        r = web.api(
            action="query", prop="revisions", rvprop="content", rvslots="main", pageids="|".join(map(str, ids))
        )  # fmt: skip
        works = {p["pageid"]: p for p in r["query"]["pages"] if p.get("revisions")}
        for work in ids:
            p = works.get(work)
            year = p and eligible(p["title"], p["revisions"][0]["slots"]["main"]["content"])
            if not year:
                continue
            pages = pages_of_work(web, work)
            start = run_of_pages(work, {n: (q.get("proofread") or {}).get("quality") for n, q in pages.items()})
            if start is None:
                continue
            found += 1
            yield work, year, [(pages[n]["pageid"], pages[n]["lastrevid"]) for n in range(start, start + PAGES)]
            if found == last:
                return


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--cache", required=True, type=Path, help="folder for what is downloaded, outside this repository")
    ap.add_argument("--first", type=int, default=1)
    ap.add_argument("--last", type=int, default=12)
    a = ap.parse_args()
    for k, (work, year, pages) in enumerate(draw(Web(a.cache), a.last), 1):
        if k >= a.first:
            rows = "\n".join(f"    [{p}, {rev}]," for p, rev in pages)
            print(f"[[work]]\nindex = {work}\nyear = {year}\npages = [\n{rows}\n]\n", flush=True)


if __name__ == "__main__":
    main()
