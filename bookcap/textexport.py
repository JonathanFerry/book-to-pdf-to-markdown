"""Derived full-text draft in the summary framework's part-A shape.

This file is *derived* (local, regenerable) — the permanent artifact is the
PDF. It exists so the summary framework's step 2 starts from the validated
source text with stable location markers instead of re-extracting. It never
invents text: unreadable or uncertain passages carry `⟦issue: …⟧` markers, and
figures without a reviewed description are marked `figure-not-represented`.
"""

from __future__ import annotations

import re
import statistics
from datetime import date
from pathlib import Path

from . import __version__
from .util import atomic_write_json, atomic_write_text, read_json, read_jsonl

TERMINAL = ('.', '!', '?', '"', '”', '’', ':', ';', ')', '…')


def _vocab(all_lines: list[str]) -> set[str]:
    v = set()
    for t in all_lines:
        for w in re.findall(r"[A-Za-z][A-Za-z'-]*[A-Za-z]", t):
            v.add(w.lower())
    return v


def export_epub_text(pl, idx: dict) -> Path:
    b = pl.book
    title, author = pl.title_author()
    data = read_json(b.root / "work" / "epub_text.json")
    out = []
    for c, blocks in enumerate(data["blocks"], 1):
        n = 0
        for tag, text in blocks:
            if tag in ("h1", "h2", "h3"):
                out.append(f"## {text}")
                continue
            n += 1
            out.append(f"⟦¶ {c}.{n}⟧ {text}")
    fp = b.m["source"].get("fingerprint", "")
    fm = "\n".join(["---", "doc_type: book_full_text", f'title: "{title}"', f'author: "{author}"', 'published: ""',
                    'edition: ""', 'isbn: ""', 'category: ""', 'read: ""',
                    f'source: "{Path(b.m["source"].get("path", "")).name} (epub), {fp[:30]}…"', "source_type: epub",
                    "location_scheme: paragraph", f"extracted: {date.today().isoformat()}",
                    f'method: "personal-book-capture {__version__}, epub spine via html.parser; machine draft"',
                    "extraction_status: unverified", "open_issues: 0", 'framework: "summary-framework 2.0"', "---"])
    body = (f"# {title} by {author}\n\n*Conventions of this machine draft: `⟦¶ c.n⟧` starts paragraph n of spine "
            "item c of the preserved EPUB; `##` lines are the book's own h1–h3 headings.*\n\n" + "\n\n".join(out) +
            f"\n\n## Transcription notes\n\n- Source: preserved EPUB, fingerprint {fp}.\n")
    dst = b.output_dir / f"Full Text draft - {pl.artifact_name('.md')}"
    atomic_write_text(dst, fm + "\n\n" + body)
    return dst


def export_full_text(pl) -> Path:
    b = pl.book
    idx = pl.pages_index()
    if idx["route"] == "epub":
        return export_epub_text(pl, idx)
    ana = read_json(b.output_dir / "analysis.json")
    title, author = pl.title_author()
    low_line = pl.cfg.limits.low_confidence_line
    reviewed = {r["id"]: r for r in read_jsonl(b.review_dir / "results.jsonl") if r.get("accepted")}
    route = idx["route"]
    source_type = {"pdf": "pdf_text_layer" if idx.get("mode") != "rebuild" else "ocr", "photos": "ocr",
                   "capture": "capture"}[route]
    pages = ana["pages"]
    ocrs = [pl.ocr_for(e) or {"lines": [], "width": 1, "height": 1} for e in idx["pages"]]
    everything = [l["text"] for o in ocrs for l in o["lines"]]
    vocab = _vocab(everything)
    issues: list[str] = []
    joins = {"dropped": 0, "kept": 0, "unverified": 0}
    out: list[str] = []
    gaps = {g["before_page"]: g for g in ana["book"]["printed_sequence"].get("gaps", [])} if route != "pdf" else {}
    pending = ""     # hyphen-split word fragment carried across a page break

    for e, o, p in zip(idx["pages"], ocrs, pages):
        n = e["index"]
        if n in gaps:
            g = gaps[n]
            m = f"⟦issue: missing-page: printed page(s) {g['missing_printed'][:5]} between PDF {g['after_page']} and {n}⟧"
            issues.append(m)
            out.append(m + "\n")
        marker = f"⟦PDF {n} · p. {p['printed']}⟧" if p.get("printed") else f"⟦PDF {n}⟧"
        roles = {int(k): v for k, v in p["roles"].items()}
        body = [i for i in p["order"] if roles.get(i) in ("body", "heading", "footnote")]
        if not body and not p["figures"]:
            out.append(f"{marker} {{Blank page}}\n" if e.get("blank") or p["chars"] == 0 else f"{marker}\n")
            continue
        lines = o["lines"]
        suspects = {}
        for f in p["flags"]:
            if f["kind"] in ("possible_misread", "possible_dropcap"):
                for li in f.get("lines", []):
                    suspects.setdefault(li, []).append(f["detail"])
        heights = [lines[i]["box"][3] for i in body if roles.get(i) == "body"] or [10]
        lh = statistics.median(heights)
        lefts = [lines[i]["box"][0] for i in body if roles.get(i) == "body"] or [0]
        left = statistics.median(lefts)
        paras: list[str] = []
        cur = pending
        pending = ""
        prev_bottom = None
        footnotes = []
        for i in body:
            ln = lines[i]
            text = ln["text"].strip()
            rid = f"p{n:04d}-l{i:03d}"
            if rid in reviewed and reviewed[rid].get("text"):
                text = reviewed[rid]["text"].strip()
            elif float(ln.get("confidence", 1)) < low_line:
                m = f"⟦issue: ocr-uncertain: PDF {n}, line reads “{text[:50]}” (confidence {float(ln['confidence']):.2f})⟧"
                issues.append(m)
                text = text + " " + m
            elif i in suspects:
                m = f"⟦issue: ocr-uncertain: PDF {n}, {'; '.join(suspects[i])[:120]}⟧"
                issues.append(m)
                text = text + " " + m
            role = roles.get(i)
            if role == "heading":
                if cur:
                    paras.append(cur)
                    cur = ""
                paras.append(f"## {text}")
                prev_bottom = ln["box"][1] + ln["box"][3]
                continue
            if role == "footnote":
                footnotes.append(f"{{Footnote}} {text}")
                continue
            x, y, w, h = ln["box"]
            new_para = False
            if prev_bottom is not None and (y - prev_bottom) > 0.9 * lh:
                new_para = True
            if x > left + 1.5 * lh and cur:
                new_para = True
            if new_para and cur:
                paras.append(cur)
                cur = ""
            if not cur:
                cur = text
            elif cur.endswith("-") and len(cur) > 1 and cur[-2].isalpha() and text[:1].islower():
                head = re.findall(r"[A-Za-z'-]+$", cur[:-1])
                tail = re.findall(r"^[A-Za-z'-]+", text)
                joined = (head[0] if head else "") + (tail[0] if tail else "")
                if joined.lower() in vocab:
                    cur = cur[:-1] + text
                    joins["dropped"] += 1
                elif f"{head[0] if head else ''}-{tail[0] if tail else ''}".lower() in vocab:
                    cur = cur + text
                    joins["kept"] += 1
                else:
                    cur = cur[:-1] + text
                    joins["unverified"] += 1
            else:
                cur = cur + " " + text
            prev_bottom = y + h
        if cur:
            # A paragraph that ends with a hyphenated fragment continues on the next page.
            if cur.endswith("-") and len(cur) > 1 and cur[-2].isalpha():
                frag = re.findall(r"\S+$", cur)[0]
                cur = cur[: -len(frag)].rstrip()
                pending = frag
            if cur:
                paras.append(cur)
        for f in p["figures"]:
            fid = [k for k in reviewed if k.startswith(f"p{n:04d}-figure")]
            if fid and reviewed[fid[0]].get("description"):
                paras.append(f"{{Figure: {reviewed[fid[0]]['description']}}}")
            else:
                m = f"⟦issue: figure-not-represented: graphic on PDF {n}; see the PDF page⟧"
                issues.append(m)
                paras.append(m)
        out.append(marker + " " + "\n\n".join(paras + footnotes) + "\n")
        if pending:
            out[-1] = out[-1].rstrip("\n") + "\n"
    if pending:
        out.append(pending + "\n")
    fp = b.m["source"].get("fingerprint", "")
    src_desc = Path(b.m["source"].get("path", "")).name or b.m["source"].get("title", "")
    fm = "\n".join([
        "---",
        "doc_type: book_full_text",
        f'title: "{title}"',
        f'author: "{author}"',
        'published: ""                     # fill from the copyright page (framework step 0/2)',
        'edition: ""',
        'isbn: ""',
        'category: ""                      # from the Book List; never invented',
        'read: ""',
        f'source: "{src_desc} ({route}), {fp[:30]}…"',
        f"source_type: {source_type}",
        "location_scheme: printed_page",
        f"extracted: {date.today().isoformat()}",
        f'method: "personal-book-capture {__version__}, {route}{"/" + idx.get("mode", "") if idx.get("mode") else ""}; machine draft"',
        "extraction_status: unverified      # set by summary-framework step 3",
        f"open_issues: {len(issues)}",
        'framework: "summary-framework 2.0"',
        "---",
    ])
    conventions = (
        f"# {title} by {author}\n\n"
        "*Conventions of this machine draft (personal-book-capture; extraction checks still to do): "
        "each `⟦PDF n · p. m⟧` opens page n of the permanent searchable PDF, with its printed number m when known. "
        "Margin furniture (running heads, folios) has been dropped. A word split by a hyphen at a line end is "
        "joined if the same book prints it unhyphenated somewhere, and keeps its hyphen if the book prints it "
        "hyphenated. Notes at the foot of a page follow that page, tagged {Footnote}. Lines marked `##` were "
        "recognised by their larger type and must be compared with the contents page. `⟦issue: …⟧` marks every "
        "place the machine could not read with confidence. Italics are not reproduced.*\n"
    )
    notes = ["## Transcription notes", "",
             f"- Source: {src_desc}; fingerprint {fp}.",
             f"- Searchable PDF: {Path(b.m['pdf'].get('path', '')).name}, sha256 {b.m['pdf'].get('sha256', '')}.",
             f"- Route {route}; OCR engine Apple Vision where the source had no text layer.",
             f"- Hyphenation: {joins['dropped']} joins confirmed by the book's vocabulary, {joins['kept']} hyphens kept, "
             f"{joins['unverified']} typesetter breaks joined without confirmation.",
             f"- Open issues: {len(issues)}."]
    notes += [f"  - {m}" for m in issues[:500]]
    text = fm + "\n\n" + conventions + "\n" + "\n".join(out) + "\n" + "\n".join(notes) + "\n"
    dst = b.output_dir / f"Full Text draft - {pl.artifact_name('.md')}"
    atomic_write_text(dst, text)
    atomic_write_json(b.output_dir / "uncertain.json", {"issues": issues, "hyphenation": joins})
    return dst
