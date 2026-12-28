"""Book structure: where each chapter and other division starts in the permanent PDF.

The summary checks need reliable divisions (every substantive chapter must be summarized, citations must
fall inside their chapter), and large display type is not a reliable signal: pull quotes, title pages and
part openers all look like headings. So divisions come, in order of preference, from:

1. the PDF's own outline (bookmarks), when it has one;
2. the printed contents page: "Title ........ 17" lines, with printed page numbers resolved to PDF pages
   through the analysed folios, and each entry confirmed against the lines at the top of its page;
3. a contents page without page numbers (reflowable ebooks captured from Apple Books): each entry is matched
   to the page after the contents that prints it at the top, in contents order, only where the match is
   unambiguous (structure_text.py; method `contents_titles`, with the matched lines as evidence);
4. nothing: the book is flagged `structure_unresolved` and needs an operator (or `bookcap structure set`).

EPUB books keep the publisher's own h1-h3 headings (their table of contents is checked by the EPUB route).

`structure.json` (in output/) records the method, every division, and how each one was confirmed. Pure
functions here are unit-tested with synthetic pages; nothing here reads book text into Git.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .util import is_cjk, words as util_words

ROMAN = re.compile(r"^[ivxlcdm]{1,7}$", re.I)
ENTRY = re.compile(
    r"^(?P<title>.*?[^\s.…])\s*(?:\.{2,}|…+|(?:\s?\.\s?){3,}|\s{2,}|\s)\s*(?P<page>\d{1,4}|[ivxlcdm]{1,7})\s*$", re.I
)
LEADER = re.compile(r"\.{3,}|…|(?:\.\s){3,}")
# a contents page's own heading, in the languages bookcap reads (it is not an entry)
CONTENTS_HEADINGS = (
    "contents",
    "table of contents",
    "содержание",
    "оглавление",
    "зміст",
    "目录",
    "目錄",
    "目次",
    "차례",
    "목차",
    "inhalt",
    "inhaltsverzeichnis",
    "table des matières",
    "sommaire",
    "índice",
    "indice",
    "sumário",
    "spis treści",
    "inhoud",
)
STOP = {"the", "a", "an", "and", "of", "to", "in", "on", "for", "with", "how", "what", "why", "your", "you", "is"}


NUMBER_ONLY = re.compile(r"^[.…·\s]*(\d{1,4}|[ivxlcdm]{1,7})\s*$", re.I)


def pair_number_column(lines: list[tuple[str, list[float]]]) -> list[str]:
    """A contents page whose page numbers OCR'd as a separate right-hand column: attach each number to the
    title line at the same height. `lines` are (text, [x, y, w, h]); returns texts in top-to-bottom order."""
    nums = [(t, b) for t, b in lines if NUMBER_ONLY.match(t.strip())]
    texts = [(t, b) for t, b in lines if not NUMBER_ONLY.match(t.strip())]
    if len(nums) < 3 or not texts:
        return [t for t, _ in sorted(lines, key=lambda x: x[1][1])]
    right = sorted(b[0] for _, b in texts)[len(texts) // 2]
    out = {i: t for i, (t, _) in enumerate(texts)}
    for t, b in nums:
        if b[0] <= right:
            continue
        cy = b[1] + b[3] / 2
        j = min(range(len(texts)), key=lambda k: abs(texts[k][1][1] + texts[k][1][3] / 2 - cy))
        if abs(texts[j][1][1] + texts[j][1][3] / 2 - cy) <= max(texts[j][1][3], b[3]) * 0.9:
            out[j] = out[j].rstrip(" .…") + " .... " + NUMBER_ONLY.match(t.strip()).group(1)  # type: ignore[union-attr]  # (t was chosen by it)
    return [out[i] for i in sorted(out, key=lambda k: texts[k][1][1])]


def infer_printed(labels: list) -> tuple[list, int]:
    """Fill in printed page numbers the OCR did not find (chapter openers, missed folios), only where the
    book's own numbering pins them: between two arabic folios whose difference equals their page distance,
    and backwards from the first such pair down to page 1. Anything inconsistent stays unknown, so a real
    gap still shows as a gap. Returns (labels, number inferred)."""
    out, n = list(labels), 0
    anchors = [(i, int(ln)) for i, ln in enumerate(labels) if ln and str(ln).isdigit()]
    for (i1, v1), (i2, v2) in zip(anchors, anchors[1:], strict=False):
        if v2 - v1 == i2 - i1:
            for k in range(i1 + 1, i2):
                if out[k] in (None, ""):
                    out[k] = str(v1 + k - i1)
                    n += 1
    if len(anchors) >= 2 and anchors[1][1] - anchors[0][1] == anchors[1][0] - anchors[0][0]:
        i1, v1 = anchors[0]
        for k in range(i1 - 1, -1, -1):
            v = v1 - (i1 - k)
            if v < 1 or out[k] not in (None, ""):
                break
            out[k] = str(v)
            n += 1
    if len(anchors) >= 2 and anchors[-1][1] - anchors[-2][1] == anchors[-1][0] - anchors[-2][0]:
        i2, v2 = anchors[-1]  # forwards from the last consistent pair: back matter keeps the numbering
        for k in range(i2 + 1, len(out)):
            if out[k] not in (None, ""):
                break
            out[k] = str(v2 + k - i2)
            n += 1
    return out, n


def words(s: str) -> list[str]:
    """The words of `s` in any script (util.words; Chinese and Japanese as pairs of characters)."""
    return util_words(s.replace("’", "'"), cjk_pairs=True)


def sig(s: str) -> set[str]:
    """A title's telling words: not stop words, and two letters or more, or one Chinese or Japanese character
    (a title of one, "海")."""
    return {w for w in words(s) if w not in STOP and (len(w) > 1 or is_cjk(w))}


def roman_to_int(s: str) -> int:
    vals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    s = s.lower()
    total = 0
    for i, ch in enumerate(s):
        v = vals[ch]
        total += -v if i + 1 < len(s) and vals[s[i + 1]] > v else v
    return total


def canonical_title(raw: str) -> tuple[str, str]:
    """('Chapter 3: Rivers and Roads', 'chapter') from '3 Rivers and Roads'; keeps Part/Appendix as printed."""
    t = re.sub(r"\s+", " ", raw).strip(" .:-–—")
    # (a Chinese or Japanese title may follow its number with no space: "3粮仓")
    m = re.match(r"^(?:chapter\s+)?(\d{1,3})[.:)]?(?:\s+|(?=[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]))(.+)$", t, re.I)
    if m:
        return f"Chapter {int(m.group(1))}: {m.group(2).strip()}", "chapter"
    m = re.match(r"^chapter\s+([ivxlc]+|[a-z]+)[.:]?\s*(.*)$", t, re.I)
    if m:
        rest = m.group(2).strip()
        return (f"Chapter {m.group(1)}: {rest}" if rest else f"Chapter {m.group(1)}"), "chapter"
    low = t.lower()
    if low.startswith("part "):
        return t, "part"
    if low.startswith("appendix") or low.startswith("appendices"):
        return t, "appendix"
    if re.match(r"^(introduction|preface|prologue|foreword|author'?s note|a note)", low):
        return t, "front"
    if re.match(r"^(conclusion|epilogue|afterword|coda|final)", low):
        return t, "chapter"
    if re.match(
        r"^(acknowledg|notes|endnotes|references|bibliography|index|about the author|also by|"
        r"contact|further reading|permissions|credits|glossary|sources)",
        low,
    ):
        return t, "back"
    return t, "chapter"


def parse_contents_lines(lines: list[str]) -> list[dict]:
    """Entries from the lines of one or more contents pages, in order. A title that wraps onto the next line
    is joined to it; lines that end in a page number are entries. A page with fewer than three entries, or
    without dot leaders on at least half of them, is not treated as a contents page by `find_contents`."""
    entries, carry = [], ""
    for raw in lines:
        s = re.sub(r"\s+", " ", raw).strip()
        if not s or s.lower() in CONTENTS_HEADINGS:
            continue
        m = ENTRY.match((carry + " " + s).strip() if carry else s)
        if m and (LEADER.search(s) or re.search(r"\d\s*$|[ivxlc]\s*$", s)):
            title = LEADER.sub(" ", m.group("title")).strip(" .")
            if title and not re.fullmatch(r"[\d\s.]+", title):
                entries.append(
                    {"raw_title": title, "printed": m.group("page").lower(), "leader": bool(LEADER.search(s))}
                )
            carry = ""
        else:
            carry = (carry + " " + s).strip() if len(carry) < 300 else s
    return entries


def split_joined_entries(text: str) -> list[str]:
    """A contents page whose lines were joined into one paragraph: one entry per leader+number."""
    return [
        f"{m.group(1).strip()} .... {m.group(2)}"
        for m in re.finditer(r"(.+?)\s*(?:\.{3,}|…+)\s*(\d{1,4}|[ivxlcdm]{1,7})\b", text, re.I)
    ]


def find_contents(pages: list[dict]) -> tuple[list[int], list[dict]]:
    """pages: [{index, printed, lines:[text…]}]. Returns (contents page indexes, entries)."""
    found, entries = [], []
    for p in pages[: max(40, len(pages) // 5)]:
        lines = p["lines"]
        if len(lines) <= 3 and lines and len(" ".join(lines)) > 200:
            lines = split_joined_entries(" ".join(lines))
        es = parse_contents_lines(lines)
        head = " ".join(lines[:3]).lower()
        lead = sum(e["leader"] for e in es)
        if len(es) >= 3 and (lead >= len(es) / 2 or any(h in head for h in CONTENTS_HEADINGS)):
            found.append(p["index"])
            entries += es
        elif found:
            break  # contents pages are consecutive
    return found, entries


def resolve(entries: list[dict], pages: list[dict]) -> list[dict]:
    """Map printed page labels to PDF page indexes and confirm each title against the top of its page."""
    by_printed: dict[str, int] = {}
    for p in pages:
        if p.get("printed"):
            by_printed.setdefault(str(p["printed"]).lower(), p["index"])
    tops = {p["index"]: " ".join(p.get("top", p["lines"][:8])) for p in pages}
    out = []
    for e in entries:
        title, kind = canonical_title(e["raw_title"])
        idx = by_printed.get(e["printed"])
        conf = "unresolved"
        if idx is not None:
            want = sig(e["raw_title"])
            have = sig(tops.get(idx, ""))
            hit = len(want & have) / max(len(want), 1)
            num = re.match(r"^(\d{1,3})\s", e["raw_title"].strip())
            if hit >= 0.6 or (num and num.group(1) in words(tops.get(idx, ""))[:3] and hit >= 0.3):
                conf = "confirmed"
            else:
                # the printed page may sit one off (a title page before the chapter): look at neighbours
                for step in (1, -1, 2):
                    alt = idx + step
                    if alt in tops and len(want & sig(tops[alt])) / max(len(want), 1) >= 0.6:
                        idx, conf = alt, "confirmed_neighbour"
                        break
                else:
                    conf = "page_only"
        out.append(
            {
                "title": title,
                "kind": kind,
                "printed": e["printed"],
                "pdf_page": idx,
                "confirmation": conf,
                "contents_title": e["raw_title"],
            }
        )
    # An entry not confirmed at its page (a misread page number, say) is looked for by its title between the
    # neighbouring confirmed divisions; found there, it moves; otherwise it keeps its page and stays unconfirmed.
    for i, d in enumerate(out):
        if d["confirmation"] in ("page_only", "unresolved"):
            lo = max(
                [x["pdf_page"] for x in out[:i] if x["confirmation"].startswith("confirmed") and x["pdf_page"]] or [0]
            )
            hi = min(
                [x["pdf_page"] for x in out[i + 1 :] if x["confirmation"].startswith("confirmed") and x["pdf_page"]]
                or [10**9]
            )
            want = sig(d["contents_title"])
            best = max(
                ((len(want & sig(tops[k])) / max(len(want), 1), k) for k in tops if lo < k < hi), default=(0, None)
            )
            if best[0] >= 0.6:
                d.update(
                    pdf_page=best[1],
                    confirmation="confirmed_by_title",
                    printed=next(
                        (str(p["printed"]) for p in pages if p["index"] == best[1] and p.get("printed")), d["printed"]
                    ),
                )
    return out


def assemble(divisions: list[dict], n_pages: int, contents_pages: list[int]) -> dict:
    """Order, de-duplicate, add the front-matter division and judge confidence."""
    good = [d for d in divisions if d["pdf_page"] is not None]
    good.sort(key=lambda d: d["pdf_page"])
    order_ok = [d["pdf_page"] for d in good] == sorted(d["pdf_page"] for d in good)
    confirmed = sum(d["confirmation"].startswith("confirmed") for d in good)
    out = []
    if good and good[0]["pdf_page"] > 1:
        out.append(
            {"title": "Front matter", "kind": "front_matter", "printed": "", "pdf_page": 1, "confirmation": "implied"}
        )
    out += good
    problems = []
    if len(good) < len(divisions):
        problems.append(
            f"{len(divisions) - len(good)} contents entr(y/ies) point to printed pages not found in the book"
        )
    if not order_ok:
        problems.append("contents entries are out of page order")
    if good and confirmed < 0.8 * len(good):
        problems.append(f"only {confirmed} of {len(good)} divisions confirmed by the text at the top of their page")
    chapters = [d for d in good if d["kind"] in ("chapter", "front", "appendix", "part")]
    if not chapters:
        problems.append("no chapter-like division found")
    return {
        "divisions": out,
        "contents_pages": contents_pages,
        "confirmed": confirmed,
        "entries": len(divisions),
        "problems": problems,
        "ok": not problems,
        "pages": n_pages,
    }


GARBLED = (re.compile(r"\bchapter\s+\S+:?\s+chapter\b", re.I), re.compile(r"\bCHAPTER$"))
BODY = ("chapter", "part", "appendix")


def doubts(res: dict) -> list[str]:
    """Signs that a detected structure is wrong even though every entry was matched: a contents page read only
    in part (one chapter swallows the rest of the book), titles paired with the wrong label, or an index long
    enough to hide notes or other material. Each is a doubt, not proof: the operator confirms (`bookcap structure accept`) or
    corrects (`bookcap structure set`)."""
    divs = sorted(res.get("divisions", []), key=lambda d: d["pdf_page"])
    n = res.get("pages") or (divs[-1]["pdf_page"] if divs else 0)
    out = []
    for i, d in enumerate(divs):
        end = (divs[i + 1]["pdf_page"] - 1) if i + 1 < len(divs) else n
        span = end - d["pdf_page"] + 1
        if d["kind"] in BODY and span > max(60, 0.3 * n):
            out.append(
                f"'{d['title']}' spans {span} of {n} pages (pp. {d['pdf_page']}-{end}): later chapters may be missing"
            )
        if any(g.search(d["title"]) for g in GARBLED):
            out.append(f"garbled title '{d['title']}': contents labels and titles may be paired wrongly")
        if (
            d["kind"] == "back"
            and d["title"].strip().lower() in ("index", "general index")
            and span > max(40, 0.15 * n)
        ):
            out.append(f"index spans {span} pages (pp. {d['pdf_page']}-{end}): it may hold notes or other material")
    return out


def pdf_outline(pdf: Path) -> list[dict]:
    """Top-level outline entries [{title, pdf_page}] via qpdf, or [] when the PDF has none."""
    try:
        r = subprocess.run(
            ["qpdf", "--json", "--json-key=outlines", str(pdf)], capture_output=True, text=True, timeout=120
        )
        data = json.loads(r.stdout or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []
    out = []
    for o in data.get("outlines", []) or []:
        page = o.get("destpageposfrom1")
        if o.get("title") and page:
            out.append({"raw_title": o["title"], "pdf_page": int(page)})
    return out


def detect(pl) -> dict:
    """Structure for a non-EPUB book from its pages (PDF index, printed label, line texts by role)."""
    from .util import read_json

    b = pl.book
    idx = pl.pages_index()
    if idx["route"] == "epub":
        return {
            "method": "epub_headings",
            "ok": True,
            "divisions": [],
            "problems": [],
            "note": "EPUB books keep the publisher's h1-h3 headings; the EPUB route checks its table of contents",
        }
    ana = read_json(b.output_dir / "analysis.json")
    pages = []
    printed, inferred = infer_printed([p.get("printed") for p in ana["pages"]])
    for e, p, pr in zip(idx["pages"], ana["pages"], printed, strict=False):
        o = pl.ocr_for(e) or {"lines": []}
        roles = {int(k): v for k, v in p["roles"].items()}
        body = [i for i in p["order"] if roles.get(i) in ("body", "heading", "footnote")]
        lines = [o["lines"][i]["text"] for i in body if i < len(o["lines"])]
        heads = [o["lines"][i]["text"] for i in body if roles.get(i) == "heading" and i < len(o["lines"])]
        if e["index"] <= max(40, len(idx["pages"]) // 5):  # contents pages: all lines, numbers paired by height
            allb = [(ln["text"], ln["box"]) for ln in o["lines"]]
            lines_c = pair_number_column(allb) if allb else lines
        else:
            lines_c = lines
        pages.append(
            {
                "index": e["index"],
                "printed": pr,
                "lines": lines_c,
                "top": (heads[:6] + lines[:4]),
                "rows": [(ln["text"], ln["box"]) for ln in o["lines"] if ln.get("text") and ln.get("box")],
            }
        )
    n = len(pages)
    src = Path(b.m["source"].get("path", ""))
    outline = pdf_outline(src) if src.suffix.lower() == ".pdf" and src.exists() else []
    if len(outline) >= 3:
        divs = []
        for o in outline:
            title, kind = canonical_title(o["raw_title"])
            divs.append(
                {
                    "title": title,
                    "kind": kind,
                    "printed": next((p["printed"] for p in pages if p["index"] == o["pdf_page"]), ""),
                    "pdf_page": o["pdf_page"],
                    "confirmation": "outline",
                    "contents_title": o["raw_title"],
                }
            )
        res = assemble(divs, n, [])
        res["method"] = "pdf_outline"
        res["confirmed"] = len(divs)
        res["problems"] = [x for x in res["problems"] if not x.startswith("only ")]
        res["ok"] = not res["problems"]
        return res
    cpages, entries = find_contents(pages)
    printed_res = None
    if entries:
        printed_res = assemble(resolve(entries, pages), n, cpages)
        printed_res["method"] = "contents_page"
        printed_res["printed_inferred"] = inferred
        if printed_res["ok"]:
            return printed_res
    from .structure_text import match_contents

    tm = match_contents(pages)
    if tm is not None:
        res = from_contents_titles(tm, pages)
        if printed_res is not None:
            res["printed_contents_attempt"] = printed_res["problems"]
        return res
    if printed_res is not None:
        return printed_res
    return {
        "method": "none",
        "ok": False,
        "divisions": [],
        "contents_pages": [],
        "pages": n,
        "problems": ["no PDF outline and no contents page was found"],
    }


def from_contents_titles(tm: dict, pages: list[dict]) -> dict:
    """Structure from structure_text.match_contents: a division for every contents entry whose opener page
    was found (unambiguously and in order); every entry left unresolved that is not navigation, a text-less
    part heading or a numbered chapter's tagline is a problem, so the structure is not `ok`."""
    from .structure_text import without_leader

    printed = {p["index"]: p.get("printed") or "" for p in pages}
    divs, problems, notes = [], [], []
    by_i = {}
    for i, e in enumerate(tm["entries"]):
        if e["status"] == "resolved":
            title, kind = canonical_title(without_leader(e["contents_title"]))
            d = {
                "title": title,
                "kind": kind,
                "printed": printed.get(e["pdf_page"], ""),
                "pdf_page": e["pdf_page"],
                "confirmation": "confirmed_by_opener_title",
                "contents_title": e["contents_title"],
                "evidence": {"contents_page": e["contents_page"], **e["evidence"]},
            }
            by_i[i] = d
            divs.append(d)
        elif e["status"] == "same_page" and e.get("joins") in by_i:
            d = by_i[e["joins"]]
            if " " not in d["title"] or re.fullmatch(r"(Chapter|Part) \S+", d["title"]):
                d["title"] = canonical_title(
                    without_leader(d["contents_title"]) + " " + without_leader(e["contents_title"])
                )[0]
            d["contents_title"] += " / " + e["contents_title"]
            d["evidence"].setdefault("same_page_lines", []).append(e["evidence"])
        elif e.get("blocking"):
            why = {
                "none": "no page after the contents prints it at the top",
                "ambiguous": f"more than one page fits (pages {e.get('candidates')})",
                "out_of_order": f"its only openers (pages {e.get('candidates')}) contradict the contents order",
                "repeated": f"printed at the top of many pages (a running head?): {e.get('candidates')}",
            }
            problems.append(
                f"contents entry '{e['contents_title'][:60]}' not placed: {why.get(e['status'], e['status'])}"
            )
        else:
            notes.append(f"'{e['contents_title'][:60]}' left out: {e.get('note', e['status'])}")
    res = assemble(divs, len(pages), tm["contents_pages"])
    res["method"] = "contents_titles"
    res["problems"] = problems + res["problems"]
    res["ok"] = not res["problems"]
    res["notes"] = notes
    res["entries_detail"] = [{k: v for k, v in e.items() if k != "optional"} for e in tm["entries"]]
    return res


def load_override(path: Path) -> dict | None:
    """An operator-supplied structure (`bookcap structure set`): [{title, pdf_page}] in a JSON file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    divs = []
    for d in data:
        title, kind = canonical_title(d["title"])
        divs.append(
            {
                "title": d.get("as_is") and d["title"] or title,
                "kind": d.get("kind", kind),
                "printed": d.get("printed", ""),
                "pdf_page": int(d["pdf_page"]),
                "confirmation": "operator",
            }
        )
    res = assemble(divs, 10**6, [])
    res["method"] = "operator"
    res["ok"] = True
    res["problems"] = []
    return res
