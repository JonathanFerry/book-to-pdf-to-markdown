"""Derived full-text draft: the book's text in Markdown, with page citations.

This file is *derived* (local, regenerable) — the permanent artifact is the
PDF. It gives the validated source text with stable location markers, so
nothing downstream (search, the optional summary hand-off) re-extracts it. It never
invents text: unreadable or uncertain passages carry `⟦issue: …⟧` markers, and
figures without a reviewed description are marked `figure-not-represented`; ones
written up as decorative (logos, ornaments, covers, author photos) are left out.
"""

from __future__ import annotations

import functools
import re
import statistics
from datetime import date
from pathlib import Path

from . import __version__
from .util import atomic_write_json, atomic_write_text, is_cjk, read_json, read_jsonl, rtl_letters, words

TERMINAL = (".", "!", "?", '"', "”", "’", ":", ";", ")", "…")


STOPW = {"the", "a", "an", "and", "of", "to", "in", "on", "for", "with", "how", "what", "why", "your", "you", "is"}


# a list item's opening: a bullet or dash, or a number or letter with a point or bracket ("1.", "(a)", "iv)")
_LIST_ITEM = re.compile(r"^(?:[•·▪◦‣*–—-]|\(?(?:\d{1,3}|[^\W\d_]|[ivxlc]{1,5})[.)])\s", re.I)


# a word for the hyphenation vocabulary: letters of any script, with apostrophes and hyphens inside
_VOCAB_WORD = re.compile(r"[^\W\d_](?:[^\W\d_]|['-])*[^\W\d_]")


def _join_lines(a: str, b: str) -> str:
    """Two printed lines of one paragraph: with a space between, except between two Chinese or Japanese
    characters (written without spaces: a line break there is not a word break)."""
    if a and b and _cjk_side(a[-1]) and _cjk_side(b[0]):
        return a + b
    return a + " " + b


def _cjk_side(c: str) -> bool:
    """A Chinese or Japanese character, or their punctuation (。，「」 and the full-width forms)."""
    return is_cjk(c) or 0x3000 <= ord(c) <= 0x303F or 0xFF00 <= ord(c) <= 0xFF65


def sig(s: str) -> set[str]:
    """A heading's telling words (as `structure.sig`): two letters or more, or one Chinese or Japanese character."""
    return {w for w in words(s.replace("’", "'"), cjk_pairs=True) if w not in STOPW and (len(w) > 1 or is_cjk(w))}


def copyright_meta(front: str) -> dict:
    """Publication year and ISBNs as printed on the copyright page (empty when not found)."""
    meta = {}
    m = re.search(r"(?:Copyright|©)\s*(?:©\s*)?(?:\(c\)\s*)?((?:19|20)\d{2})", front, re.I)
    if m:
        meta["published"] = m.group(1)
    isbns = re.findall(r"ISBN(?:-1[03])?:?\s*([0-9][0-9Xx-]{8,16}[0-9Xx])\s*(\([^)]{1,30}\))?", front)
    if isbns:
        meta["isbn"] = "; ".join(f"{i} {q}".strip() for i, q in isbns[:4])
    return meta


def _vocab(all_lines: list[str]) -> set[str]:
    v = set()
    for t in all_lines:
        for w in _VOCAB_WORD.findall(t):
            v.add(w.lower())
    return v


def _pkey(label: str) -> int:
    return int(label) if label.isdigit() else -1


def _page_map_note(b, page_marks) -> str:
    pm = b.stage("acquire").get("print_page_map") or {}
    if page_marks:
        note = (
            f"- Printed pages: from the publisher's print page map ({pm.get('source', 'page list')}), "
            f"pages {'-'.join(map(str, pm.get('arabic') or []))}."
        )
        if pm.get("blank_pages"):
            note += (
                f" Page(s) {', '.join(map(str, pm['blank_pages']))} are not in the map (blank pages in print); "
                "each is marked where the next page begins."
            )
        return note + "\n"
    if pm.get("present"):
        return f"- The EPUB has a print page map, but it is incomplete ({'; '.join(pm.get('problems', [])[:3])}); paragraph markers are used.\n"
    return "- The EPUB has no print page map; paragraph markers are used.\n"


def _draft_dir(b) -> Path:
    """Where the text stage writes its files before they are placed in output/ (`Pipeline._place_artifact`)."""
    d = b.d("work") / "text"
    d.mkdir(exist_ok=True)
    return d


def export_epub_text(pl, idx: dict) -> Path:
    b = pl.book
    title, author = pl.title_author()
    data = read_json(b.root / "work" / "epub_text.json")
    out = []
    page_marks = data.get("page_marks")  # set only when the print page map is complete
    for c, blocks in enumerate(data["blocks"], 1):
        n = 0
        by_block: dict[int, list] = {}
        for bi, off, lab in page_marks[c - 1] if page_marks else []:
            by_block.setdefault(bi, []).append((off, lab))
        if page_marks:
            # a page whose file has no text (an image-only title page, a blank last page) keeps its marker
            for bi in sorted(k for k in by_block if k >= len(blocks)):
                out.append(
                    " ".join(f"⟦p. {lab.lower()}⟧" for _, lab in sorted(by_block[bi], key=lambda x: _pkey(x[1])))
                )
        for bi, (tag, text) in enumerate(blocks):
            if page_marks:
                # printed-page scheme: ⟦p. n⟧ where the print page begins, snapped to a word start
                pre = ""
                for off, lab in sorted(by_block.get(bi, []), key=lambda x: (x[0], _pkey(x[1])), reverse=True):
                    if off <= 0:
                        pre = f"⟦p. {lab.lower()}⟧ " + pre
                        continue
                    sp = text.find(" ", off - 1) if off < len(text) else len(text)
                    sp = len(text) if sp < 0 else sp
                    text = text[:sp] + f" ⟦p. {lab.lower()}⟧" + text[sp:]
                if tag in ("h1", "h2", "h3"):
                    out.append((pre + "\n\n" if pre else "") + f"## {text}")
                else:
                    out.append(pre + text)
                continue
            if tag in ("h1", "h2", "h3"):
                out.append(f"## {text}")
                continue
            n += 1
            out.append(f"⟦¶ {c}.{n}⟧ {text}")
    fp = b.m["source"].get("fingerprint", "")
    meta = {k: v for k, v in b.m.get("meta", {}).items() if v not in ("", None)}
    permanent = b.m["artifacts"].get("permanent_source") or b.m["artifacts"].get("searchable_pdf") or {}
    fm = "\n".join(
        [
            "---",
            "doc_type: book_full_text",
            "derived: true",
            f'title: "{title}"',
            f'author: "{author}"',
            f'published: "{meta.get("published", "")}"',
            f'edition: "{meta.get("edition", "")}"',
            f'isbn: "{meta.get("isbn", "")}"',
            f'category: "{meta.get("category", "")}"',
            f'read: "{meta.get("read", "")}"',
            f'book_id: "{b.book_id}"',
            f'source_file: "{Path(permanent.get("path", "")).name}"',
            f'source_sha256: "{permanent.get("sha256", "")}"',
            f'source: "{Path(b.m["source"].get("path", "")).name} (epub), {fp[:30]}…"',
            "source_type: epub",
            f"location_scheme: {'printed_page' if page_marks else 'paragraph'}",
            f"extracted: {date.today().isoformat()}",
            f'method: "book-to-pdf-to-markdown {__version__}, epub spine via html.parser"',
            "extraction_status: unverified",
            "open_issues: 0",
            *(['framework: "summary-framework 3.2"'] if pl.cfg.summary_handoff else []),
            "---",
        ]
    )
    conv = (
        "`⟦p. n⟧` marks where printed page n of the print edition begins, from the publisher's page map in the EPUB"
        if page_marks
        else "`⟦¶ c.n⟧` starts paragraph n of spine item c of the preserved EPUB (the EPUB has no complete print page map)"
    )
    body = (
        f"# {title} by {author}\n\n*Conventions of this machine draft: {conv}; `##` lines are the book's own "
        "h1–h3 headings.*\n\n"
        + "\n\n".join(out)
        + f"\n\n## Transcription notes\n\n- Source: preserved EPUB, fingerprint {fp}.\n"
        + _page_map_note(b, page_marks)
    )
    dst = _draft_dir(b) / f"Full Text draft - {pl.artifact_name('.md')}"
    atomic_write_text(dst, fm + "\n\n" + body)
    return dst


def print_label_starts(labels: list[str | None]) -> list[list[str]]:
    """The print pages that begin on each screen, from the reader's print labels ("57", "57-58").
    A page continued from the previous screen isn't repeated; a single skipped number (a blank page in
    print) begins where the next page does. Page boundaries are known to the screen only."""
    # Print pages never go backwards: a label below the highest one already seen is a misread (the
    # reader's own screen number read before it switched); drop it and let the gap-filling place the
    # page, as for an unlabelled screen.
    clean: list[str | None] = []
    hi: int | None = None
    for lab in labels:
        a = (lab or "").partition("-")[0]
        if a.isdigit() and hi is not None and int(a) < hi:
            clean.append(None)
            continue
        if a.isdigit():
            hi = max(hi or 0, int((lab or "").partition("-")[2] or a))
        clean.append(lab)
    labels = clean
    out: list[list[str]] = []
    last: int | None = None
    for lab in labels:
        if not lab:
            out.append([])
            continue
        a, _, b = lab.partition("-")
        b = b or a
        if a.isdigit() and b.isdigit():
            first, final = int(a), int(b)
            lo = first if last is None else max(first, last + 1)
            if last is not None and first == last + 2:
                lo = last + 1  # the blank page between
            out.append([str(x) for x in range(lo, final + 1)])
            last = max(final, last or 0)
        else:  # roman front matter: one label per screen, no repeats
            out.append([] if out and out[-1] == [a.lower()] else [a.lower()])
    # Screens the reader left unlabelled between two labelled ones (back matter, for example): the
    # print pages skipped between the labels are on them. Give each such screen the next missing page,
    # the last one the rest; the numbering stays complete and in order (boundaries inferred).
    for i, lab in enumerate(labels):
        if lab or out[i]:
            continue
        prev = next((int(x) for j in range(i - 1, -1, -1) for x in reversed(out[j]) if x.isdigit()), None)
        nxt_i = next((j for j in range(i + 1, len(out)) if out[j] and out[j][0].isdigit()), None)
        if prev is None or nxt_i is None:
            continue
        first_next = int(out[nxt_i][0])
        if first_next > prev + 1:
            run_end = next(j for j in range(i, nxt_i + 1) if j == nxt_i or labels[j])
            if i == run_end - 1:
                out[i] = [str(x) for x in range(prev + 1, first_next)]
            else:
                out[i] = [str(prev + 1)]
    return out


def export_full_text(pl) -> tuple[Path, Path | None]:  # noqa: C901
    """The book's page-cited Markdown and its uncertain.json (None for an EPUB book, which has none), written in
    the book's work folder; the text stage places them in output/."""
    b = pl.book
    idx = pl.pages_index()
    if idx["route"] == "epub":
        return export_epub_text(pl, idx), None
    ana = read_json(b.output_dir / "analysis.json")
    title, author = pl.title_author()
    low_line = pl.cfg.limits.low_confidence_line
    reviewed = {r["id"]: r for r in read_jsonl(b.review_dir / "results.jsonl") if r.get("accepted")}
    route = idx["route"]
    source_type = {
        "pdf": "pdf_text_layer" if idx.get("mode") != "rebuild" else "ocr",
        "photos": "ocr",
        "capture": "capture",
    }[route]
    pages = ana["pages"]
    ocrs = [pl.ocr_for(e) or {"lines": [], "width": 1, "height": 1} for e in idx["pages"]]
    everything = [lin["text"] for o in ocrs for lin in o["lines"]]
    vocab = _vocab(everything)
    issues: list[str] = []
    joins = {"dropped": 0, "kept": 0, "unverified": 0}
    out: list[str] = []
    gaps = {g["before_page"]: g for g in ana["book"]["printed_sequence"].get("gaps", [])} if route != "pdf" else {}
    pending = ""  # hyphen-split word fragment carried across a page break
    struct = read_json(b.output_dir / "structure.json") if (b.output_dir / "structure.json").exists() else {}
    divs_at: dict[int, list[dict]] = {}
    for d in struct.get("divisions", []):
        if d.get("pdf_page"):
            divs_at.setdefault(int(d["pdf_page"]), []).append(d)

    from .structure import infer_printed

    printed_labels, n_inferred = infer_printed([p.get("printed") for p in pages])
    starts_here = (
        print_label_starts([e.get("print_label") for e in idx["pages"]])
        if any("print_label" in e for e in idx["pages"])
        else None
    )
    if starts_here is not None:
        gaps = {}  # the print edition's own labels replace footer folios
    for k, (e, o, p, printed) in enumerate(zip(idx["pages"], ocrs, pages, printed_labels, strict=False)):
        n = e["index"]
        if starts_here is not None:
            new = starts_here[k]
            printed = new[0] if new else None
        if n in gaps:
            g = gaps[n]
            m = f"⟦issue: missing-page: printed page(s) {g['missing_printed'][:5]} between PDF {g['after_page']} and {n}⟧"
            issues.append(m)
            out.append(m + "\n")
        marker = f"⟦PDF {n} · p. {printed}⟧" if printed else f"⟦PDF {n}⟧"
        if starts_here is not None and len(starts_here[k]) > 1:
            marker += "".join(f" ⟦p. {x}⟧" for x in starts_here[k][1:])
        roles = {int(k): v for k, v in p["roles"].items()}
        body = [i for i in p["order"] if roles.get(i) in ("body", "heading", "footnote")]
        if not body and not p["figures"]:
            heads = "".join(f"\n\n## {d['title']}" for d in divs_at.get(n, []))
            out.append((f"{marker} {{Blank page}}" if e.get("blank") or p["chars"] == 0 else marker) + heads + "\n")
            continue
        lines = o["lines"]
        suspects: dict = {}
        for f in p["flags"]:
            if f["kind"] in ("possible_misread", "possible_dropcap"):
                for li in f.get("lines", []):
                    suspects.setdefault(li, []).append(f["detail"])
        heights = [lines[i]["box"][3] for i in body if roles.get(i) == "body"] or [10]
        lh = statistics.median(heights)
        lefts = [lines[i]["box"][0] for i in body if roles.get(i) == "body"] or [0]
        left = statistics.median(lefts)
        # A page that is mostly block quotation: most lines are indented, so the median is the quotation's
        # edge, not the margin. When a tenth of the lines (three or more) start well left of it, and they are
        # not the numbers of a list with a hanging indent, the margin is theirs.
        low = sorted(lefts)[len(lefts) // 10]
        if left - low > 1.5 * lh:
            at_low = [lines[i]["text"] for i in body if roles.get(i) == "body" and abs(lines[i]["box"][0] - low) <= lh]
            if len(at_low) >= 3 and sum(1 for t in at_low if _LIST_ITEM.match(t.strip())) < len(at_low) / 2:
                left = low
        paras: list[str] = []
        cur = pending
        pending = ""
        prev_bottom = None
        # the line before (its left and right edge), and the run of indented lines it belongs to (a block
        # quotation, a list, the right-hand column of the page): how many lines, and its right edge
        prev_x = prev_right = None
        run_n, run_right, run_chars, prev_len = 0, 0.0, 0, 0
        footnotes = []
        starts = divs_at.get(n, [])
        title_words = set()
        for d in starts:
            paras.append(f"## {d['title']}")
            title_words |= sig(d["title"]) | sig(d.get("contents_title", "")) | {"chapter", "part"}
        dropping = bool(starts)  # leading display lines that repeat the division title are dropped
        display: list[str] = []  # a run of other large-type lines (sub-headings, pull quotes)
        dropcap = ""
        rtl_marked = False  # a page's first right-to-left line carries the page's marker
        for i in body:
            ln = lines[i]
            text = ln["text"].strip()
            rid = f"p{n:04d}-l{i:03d}"
            if rid in reviewed and reviewed[rid].get("text"):
                text = reviewed[rid]["text"].strip()
            elif not rtl_marked and rtl_letters(text) >= 3:
                # Arabic or Hebrew: the text layer and OCR give its letters and words in an order the Markdown
                # can't rely on (validate names these pages; below 5% of the book they don't stop it)
                rtl_marked = True
                m = f"⟦issue: right-to-left: PDF {n}, Arabic or Hebrew text, its letters or words may be in reverse order; see the PDF page⟧"  # fmt: skip
                issues.append(m)
                text = text + " " + m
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
                if re.fullmatch(r"[A-Z]", text):
                    dropcap = text  # a drop cap: it begins the next body line
                    continue
                if dropping and (not sig(text) or sig(text) <= title_words):
                    continue
                if cur:
                    paras.append(cur)
                    cur = ""
                display.append(text)
                prev_bottom = ln["box"][1] + ln["box"][3]
                prev_x = prev_right = None
                run_n = 0
                continue
            dropping = False
            if display:
                paras.append("### " + functools.reduce(_join_lines, display))
                display = []
            if dropcap:
                text = dropcap + text if text[:1].islower() else dropcap + " " + text
                dropcap = ""
            if role == "footnote":
                footnotes.append(f"{{Footnote}} {text}")
                continue
            x, y, w, h = ln["box"]
            new_para = False
            gap = prev_bottom is not None and (y - prev_bottom) > 0.9 * lh
            if gap:
                new_para = True
            indent = 1.5 * lh
            if not gap and prev_x is not None and prev_x > left + indent and abs(x - prev_x) <= indent:
                # the next line of an indented run (a block quotation, the right-hand column): it goes on with
                # the paragraph when the line before ran to the run's right edge, as in a column of text; a
                # short line before it (a paragraph's last line, a line of verse) or a list item starts anew.
                # Short: this line's first word would have fitted after it, both in width and in characters
                # (so a ragged right edge is not a break), and 2 line heights short of the edge at the least.
                run_n += 1
                run_right = max(run_right, x + w)
                run_chars = max(run_chars, len(text))
                first = text[:1] if is_cjk(text[:1] or "a") else text.split(" ", 1)[0]
                fits = (len(first) + 1) * w / max(len(text), 1)
                if (
                    prev_right < run_right - max(2 * lh, fits) and prev_len + 1 + len(first) <= run_chars
                ) or _LIST_ITEM.match(text):
                    new_para = True
            elif x > left + indent:
                new_para = True  # an indented line after the margin: a quotation, a list or a column begins
                run_n, run_right, run_chars = 1, x + w, len(text)
            else:
                if run_n >= 2 and not gap and prev_x is not None and prev_x > left + indent:
                    new_para = True  # back at the margin after an indented block: the text after it
                run_n = 0
            prev_x, prev_right, prev_len = x, x + w, len(text)
            if new_para and cur:
                paras.append(cur)
                cur = ""
            if not cur:
                cur = text
            elif cur.endswith("-") and len(cur) > 1 and cur[-2].isalpha() and text[:1].islower():
                head = re.findall(r"(?:[^\W\d_]|['-])+$", cur[:-1])
                tail = re.findall(r"^(?:[^\W\d_]|['-])+", text)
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
                cur = _join_lines(cur, text)
            prev_bottom = y + h
        if display:
            paras.append("### " + functools.reduce(_join_lines, display))
        if dropcap:
            cur = (cur + " " + dropcap).strip()
        if cur:
            # A paragraph that ends with a hyphenated fragment continues on the next page.
            if cur.endswith("-") and len(cur) > 1 and cur[-2].isalpha():
                frag = re.findall(r"\S+$", cur)[0]
                cur = cur[: -len(frag)].rstrip()
                pending = frag
            if cur:
                paras.append(cur)
        # Review ids are p<page>-figure-<k>, in the page's figure order (k counts all tasks on the page).
        fids = sorted(
            (k for k in reviewed if k.startswith(f"p{n:04d}-figure-")), key=lambda k: int(k.rsplit("-", 1)[1])
        )
        for i in range(len(p["figures"])):
            if n == 1 and b.m.get("cover"):
                continue  # the cover: not reviewed (review.py); its title and author are checked from its OCR
            r = reviewed[fids[i]] if i < len(fids) else {}
            if str(r.get("description", "")).lower().startswith("decorative"):
                continue  # a logo, ornament, cover or author photo: nothing to summarize
            if r.get("description"):
                paras.append(f"{{Figure: {r['description']}}}")
            else:
                m = f"⟦issue: figure-not-represented: graphic on PDF {n}; see the PDF page⟧"
                issues.append(m)
                paras.append(m)
        chunk = "\n\n".join(paras + footnotes)
        out.append(marker + ("\n\n" if chunk.startswith("#") else " ") + chunk + "\n")
        if pending:
            out[-1] = out[-1].rstrip("\n") + "\n"
    if pending:
        out.append(pending + "\n")
    fp = b.m["source"].get("fingerprint", "")
    src_desc = Path(b.m["source"].get("path", "")).name or b.m["source"].get("title", "")
    meta = {
        **copyright_meta("\n".join(out[:40])),
        **{k: v for k, v in b.m.get("meta", {}).items() if v not in ("", None)},
    }
    permanent = b.m["artifacts"].get("searchable_pdf") or b.m["artifacts"].get("permanent_source") or {}
    handoff = pl.cfg.summary_handoff  # the summary framework's fields, only for the optional hand-off
    fm = "\n".join(
        [
            "---",
            "doc_type: book_full_text",
            "derived: true                     # regenerated from the permanent source file; local only",
            f'title: "{title}"',
            f'author: "{author}"',
            f'published: "{meta.get("published", "")}"',
            f'edition: "{meta.get("edition", "")}"',
            f'isbn: "{meta.get("isbn", "")}"',
            f'category: "{meta.get("category", "")}"'
            + ("                      # from the Book List; never invented" if handoff else ""),
            f'read: "{meta.get("read", "")}"',
            f'book_id: "{b.book_id}"',
            f'source_file: "{Path(permanent.get("path", "")).name}"',
            f'source_sha256: "{permanent.get("sha256", "")}"',
            f'source: "{src_desc} ({route}), {fp[:30]}…"',
            f"source_type: {source_type}",
            "location_scheme: printed_page",
            f'structure: "{struct.get("method", "none")}, {len(struct.get("divisions", []))} divisions, {struct.get("confirmed", 0)} confirmed"',
            f"extracted: {date.today().isoformat()}",
            f'method: "book-to-pdf-to-markdown {__version__}, {route}{"/" + idx.get("mode", "") if idx.get("mode") else ""}"',
            "extraction_status: unverified" + ("      # set by the source gate (bookcap produce)" if handoff else ""),
            f"open_issues: {len(issues)}",
            *(['framework: "summary-framework 3.2"'] if handoff else []),
            "---",
        ]
    )
    conventions = (
        f"# {title} by {author}\n\n"
        "*Conventions of this machine draft (book-to-pdf-to-markdown; extraction checks still to do): "
        "each `⟦PDF n · p. m⟧` opens page n of the permanent searchable PDF, with its printed number m when known. "
        "Margin furniture (running heads, folios) has been dropped. A word split by a hyphen at a line end is "
        "joined if the same book prints it unhyphenated somewhere, and keeps its hyphen if the book prints it "
        "hyphenated. Notes at the foot of a page follow that page, tagged {Footnote}. `##` headings are the book's "
        "divisions as its contents page (or PDF outline) gives them; the printed title lines they replace are not "
        "repeated. `###` lines are other large type (sub-headings, display quotes), joined into one line. "
        "`⟦issue: …⟧` marks every place the machine could not read with confidence. Italics are not reproduced.*\n"
    )
    notes = [
        "## Transcription notes",
        "",
        f"- Source: {src_desc}; fingerprint {fp}.",
        f"- Searchable PDF: {Path(b.m['pdf'].get('path', '')).name}, sha256 {b.m['pdf'].get('sha256', '')}.",
        f"- Route {route}; OCR engine Apple Vision where the source had no text layer.",
        f"- Hyphenation: {joins['dropped']} joins confirmed by the book's vocabulary, {joins['kept']} hyphens kept, "
        f"{joins['unverified']} typesetter breaks joined without confirmation.",
        f"- Printed page numbers: {n_inferred} inferred from the neighbouring folios (consistent numbering on both sides).",
        f"- Open issues: {len(issues)}.",
    ]
    notes += [f"  - {m.strip('⟦⟧')}" for m in issues[:500]]  # listed without brackets: the body markers are the count
    text = fm + "\n\n" + conventions + "\n" + "\n".join(out) + "\n" + "\n".join(notes) + "\n"
    dst = _draft_dir(b) / f"Full Text draft - {pl.artifact_name('.md')}"
    atomic_write_text(dst, text)
    uncertain = _draft_dir(b) / "uncertain.json"
    atomic_write_json(uncertain, {"issues": issues, "hyphenation": joins})
    return dst, uncertain
