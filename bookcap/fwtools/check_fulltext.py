#!/usr/bin/env python3
"""Mechanical checks for a complete-text file (summary-framework 3.2; QUALITY_CONTROL.md part A1).

Canonical copy: book-to-pdf-to-markdown/bookcap/fwtools/ (Git); summary-framework/tools/ runs this file.

Usage:  python3 -I check_fulltext.py "<Full Text>.md" [--json out.json]
Exit:   0 = no FAIL, 1 = at least one FAIL, 2 = usage error.

FAIL lines must be fixed (or the extraction marked unverified). WARN lines are candidates for a person
or model to review; each one is explained in the file's "Transcription notes". Standard library only.
"""

import json
import re
import sys
import unicodedata

REQUIRED = [
    "doc_type",
    "title",
    "author",
    "source",
    "source_type",
    "location_scheme",
    "extracted",
    "method",
    "extraction_status",
    "open_issues",
]
# Bibliographic and reading metadata: needed for the library, not for the text's validity (WARN when empty).
METADATA = ["published", "edition", "category", "read"]
ENUMS = {
    "doc_type": {"book_full_text"},
    "source_type": {"pdf_text_layer", "epub", "capture", "ocr"},
    "location_scheme": {"printed_page", "paragraph"},
    "extraction_status": {"verified", "verified_with_issues", "unverified"},
}
ROMAN = re.compile(r"^[ivxlcdm]+$")


def parse_value(v):
    v = v.strip()
    if v.startswith('"'):
        end = v.find('"', 1)
        return v[1:end] if end > 0 else v[1:]
    if v.startswith("["):
        end = v.find("]")
        return [x.strip().strip('"') for x in (v[1:end] if end > 0 else v[1:]).split(",") if x.strip()]
    return re.split(r"\s+#", v)[0].strip()


def front_matter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None, text
    fm = {}
    for line in m.group(1).splitlines():
        km = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if km:
            fm[km.group(1)] = parse_value(km.group(2))
    return fm, text[m.end() :]


def strip_code(text):
    """Blank out fenced code blocks and inline code so example markers in conventions aren't parsed."""
    text = re.sub(r"(?ms)^```.*?^```", lambda m: " " * len(m.group(0)), text)
    return re.sub(r"`[^`\n]*`", lambda m: " " * len(m.group(0)), text)


def main(argv):  # noqa: C901
    if len(argv) < 2:
        print(__doc__)
        return 2
    path = argv[1]
    out_json = argv[argv.index("--json") + 1] if "--json" in argv else None
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    fails, warns, info = [], [], {}
    fm, body = front_matter(raw)
    if fm is None:
        fails.append("M-FM: no YAML front matter (--- … ---) at the top of the file")
        fm = {}
    for k in REQUIRED:
        if k not in fm or fm[k] in ("", []):
            if k == "isbn":
                continue
            fails.append(f"front matter: missing '{k}'")
    for k in METADATA:
        if not fm.get(k):
            warns.append(f"front matter: '{k}' is empty (fill it with `bookcap meta`; never invent it)")
    if str(fm.get("derived", "")).lower() == "true" and not fm.get("source_sha256"):
        fails.append("front matter: a derived text must name its permanent source (source_sha256)")
    for k, allowed in ENUMS.items():
        if k in fm and fm[k] and fm[k] not in allowed:
            fails.append(f"front matter: {k} = '{fm[k]}' (allowed: {', '.join(sorted(allowed))})")
    scheme = fm.get("location_scheme", "printed_page")
    code_free = strip_code(body)

    # ---- location markers -------------------------------------------------------------------
    markers = [(m.start(), m.group(1)) for m in re.finditer(r"⟦([^⟧]*)⟧", code_free)]
    pages, pdfs, paras, issues, unknown = [], [], [], [], []
    for pos, s in markers:
        s = s.strip()
        mi = re.match(r"^issue:\s*([\w-]+)\s*:\s*(.*)$", s)
        mp = re.match(r"^(?:PDF (\d+))?(?:\s*·\s*)?(?:p\. ([0-9]+|[ivxlcdm]+))?$", s)
        mq = re.match(r"^¶\s*(\d+)\.(\d+)$", s)
        if mi:
            issues.append((pos, mi.group(1), mi.group(2)))
        elif mq:
            paras.append((pos, int(mq.group(1)), int(mq.group(2))))
        elif mp and (mp.group(1) or mp.group(2)):
            if mp.group(1):
                pdfs.append((pos, int(mp.group(1))))
            if mp.group(2):
                pages.append((pos, mp.group(2)))
        else:
            unknown.append(s)
    missing_page_issue_pos = [p for p, kind, _ in issues if kind == "missing-page"]

    def explained(a, b):
        return any(a < p < b for p in missing_page_issue_pos)

    if scheme == "printed_page":
        if not pages:
            fails.append("markers: location_scheme is printed_page but there are no ⟦p. n⟧ markers")
        arabic = [(p, int(v)) for p, v in pages if v.isdigit()]
        for (p1, a), (p2, b) in zip(arabic, arabic[1:], strict=False):
            if b <= a:
                fails.append(f"markers: printed page {b} follows page {a} (backwards or repeated)")
            elif b > a + 1 and not explained(p1, p2):
                fails.append(
                    f"markers: pages {a + 1}-{b - 1} missing between p. {a} and p. {b} (no ⟦issue: missing-page⟧)"
                )
        romans = [v for _, v in pages if ROMAN.match(v)]
        dup_r = sorted({v for v in romans if romans.count(v) > 1})
        if dup_r:
            fails.append(f"markers: roman page(s) repeated: {', '.join(dup_r)}")
        for (p1, a), (p2, b) in zip(pdfs, pdfs[1:], strict=False):
            if b != a + 1 and not explained(p1, p2):
                fails.append(f"markers: PDF page {b} follows PDF page {a}")
        info["printed_pages"] = f"{len(pages)} markers" + (f", arabic {arabic[0][1]}-{arabic[-1][1]}" if arabic else "")
        if pdfs:
            info["pdf_pages"] = f"{pdfs[0][1]}-{pdfs[-1][1]} ({len(pdfs)} markers)"
    else:
        if not paras:
            fails.append("markers: location_scheme is paragraph but there are no ⟦¶ c.n⟧ markers")
        for (p1, c1, n1), (p2, c2, n2) in zip(paras, paras[1:], strict=False):
            ok = (c2 == c1 and n2 == n1 + 1) or (c2 == c1 + 1 and n2 == 1)
            if not ok and not explained(p1, p2):
                fails.append(f"markers: ¶ {c2}.{n2} follows ¶ {c1}.{n1}")
        info["paragraph_markers"] = len(paras)
    if unknown:
        warns.append(f"markers: {len(unknown)} marker(s) in an unknown form, e.g. ⟦{unknown[0]}⟧")

    # ---- issues -----------------------------------------------------------------------------
    try:
        declared = int(str(fm.get("open_issues", "0")))
    except ValueError:
        declared = None
        fails.append(f"front matter: open_issues = '{fm.get('open_issues')}' is not a number")
    if declared is not None and declared != len(issues):
        fails.append(f"issues: {len(issues)} ⟦issue: …⟧ marker(s) in the body, but open_issues = {declared}")
    info["issues"] = [f"{k}: {d}" for _, k, d in issues]
    if fm.get("extraction_status") == "verified" and issues:
        fails.append("status: extraction_status is 'verified' but open issues exist (use verified_with_issues)")
    grave = [k for _, k, _ in issues if k in ("missing-page", "order-uncertain")]
    if grave and fm.get("extraction_status") != "unverified":
        fails.append(
            f"status: {', '.join(sorted(set(grave)))} issue(s) open, so extraction_status must be 'unverified'"
        )

    # ---- headings ---------------------------------------------------------------------------
    heads = [(m.start(), m.group(1).strip()) for m in re.finditer(r"(?m)^## (.+)$", code_free)]
    divisions = []
    for i, (pos, title) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(body)
        chunk = re.sub(r"⟦[^⟧]*⟧|\{[^}]*\}", " ", body[pos:end].split("\n", 1)[-1])
        words = len(re.findall(r"\S+", chunk))
        divisions.append((title, words))
        if words == 0:
            if re.match(
                r"^(introduction|preface|prologue|chapter\b|conclusion|epilogue|afterword|appendix|\d)", title, re.I
            ):
                fails.append(f"headings: '## {title}' has no text")
            else:
                warns.append(f"headings: '## {title}' has no text (fine for a title-only part page)")
    names = [t for t, _ in divisions]
    dups = sorted({t for t in names if names.count(t) > 1})
    if dups:
        warns.append(f"headings: repeated heading(s): {'; '.join(dups)}")
    info["divisions"] = [f"{t} ({w} words)" for t, w in divisions]

    # ---- tags -------------------------------------------------------------------------------
    o, c = len(re.findall(r"\{Sidebar\}", code_free)), len(re.findall(r"\{End of sidebar\}", code_free))
    if o != c:
        fails.append(f"tags: {o} {{Sidebar}} but {c} {{End of sidebar}}")

    # ---- warnings: duplicates, artefacts, OCR-like damage, split sentences ------------------
    paras_txt = [p.strip() for p in re.split(r"\n\s*\n", code_free) if p.strip()]
    seen, dup_examples = {}, []
    for p in paras_txt:
        if p.startswith(("> {Pull quote}", "{Pull quote}", "#")):
            continue
        k = re.sub(r"\s+", " ", re.sub(r"⟦[^⟧]*⟧", " ", p)).strip().lower()
        if len(k) >= 120:
            seen[k] = seen.get(k, 0) + 1
            if seen[k] == 2:
                dup_examples.append(k[:80])
    if dup_examples:
        warns.append(f"duplicates: {len(dup_examples)} paragraph(s) appear more than once, e.g. '{dup_examples[0]}…'")
    art = {"replacement character": "�", "ligature glyph": "ﬀﬁﬂﬃﬄ", "soft hyphen": "­", "zero-width character": "​‌‍﻿"}
    for name, chars in art.items():
        n = sum(code_free.count(ch) for ch in chars)
        if n:
            warns.append(f"artefacts: {n} {name}(s)")
    ctrl = sum(1 for ch in code_free if unicodedata.category(ch) == "Cc" and ch not in "\n\t\r")
    if ctrl:
        warns.append(f"artefacts: {ctrl} control character(s)")
    text_only = re.sub(r"⟦[^⟧]*⟧", " ", code_free)
    for label, rx in [
        ("broken hyphenation", r"\b[a-z]{2,}- [a-z]{2,}\b"),
        ("words run together", r"\b[a-z]{2,}[A-Z][a-z]{2,}\b"),
        ("very long tokens", r"\b[A-Za-z]{31,}\b"),
        ("letter-spaced lines", r"(?m)^(?:\S ){4,}\S$"),
    ]:
        hits = re.findall(rx, text_only)
        if hits:
            ex = ", ".join(sorted(set(hits))[:6])
            warns.append(f"possible damage, {label}: {len(hits)} (e.g. {ex}) — some may be legitimate")
    split = 0
    for a, b in zip(paras_txt, paras_txt[1:], strict=False):
        if a.startswith(("#", "-", "*", ">", "{", "|")) or b.startswith(("#", "-", "*", ">", "{", "|", "⟦")):
            continue
        a2 = re.sub(r"⟦[^⟧]*⟧", "", a).rstrip()
        b2 = re.sub(r"⟦[^⟧]*⟧", "", b).lstrip()
        if a2 and b2 and a2[-1].isalpha() and b2[0].islower():
            split += 1
    if split:
        warns.append(f"split sentences: {split} paragraph(s) end without punctuation before a lower-case start")

    words = len(re.findall(r"\S+", re.sub(r"⟦[^⟧]*⟧", " ", body)))
    info["words"] = words
    # ---- report -----------------------------------------------------------------------------
    print(f"Full-text check: {path}")
    print(
        f"  title: {fm.get('title', '?')} | scheme: {scheme} | words: {words:,} | status: {fm.get('extraction_status', '?')}"
    )
    for k in ("printed_pages", "pdf_pages", "paragraph_markers"):
        if k in info:
            print(f"  {k}: {info[k]}")
    print(f"  divisions ({len(divisions)}):")
    for d in info["divisions"]:
        print(f"    - {d}")
    for i in info["issues"]:
        print(f"  open issue: {i}")
    for f in fails:
        print(f"FAIL {f}")
    for w in warns:
        print(f"WARN {w}")
    print(f"Result: {len(fails)} FAIL, {len(warns)} WARN")
    if out_json:
        with open(out_json, "w") as fh:
            json.dump({"file": path, "fails": fails, "warns": warns, "info": info}, fh, indent=1)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
