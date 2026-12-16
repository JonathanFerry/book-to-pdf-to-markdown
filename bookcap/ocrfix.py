"""Deterministic, recorded repairs of known Apple Vision failure modes.

Measured on a 208-page book captured live (CER 0.30 % against the book's own text layer),
the largest causes of error were not body text:

* **Garbled closing quotes.** Vision wrote characters from the Vietnamese block
  (U+1E00–U+1EFF, e.g. "ại", "ạẠạ") where the book has a closing quotation mark (it writes
  only straight quotes otherwise). Such letters do not occur in an English text, so the run
  is removed; a closing '"' is written only where a quotation is open (odd number of '"' on
  the page before it), otherwise nothing is written. An i/l glued to the run is treated as
  part of it only if the book never uses the longer word.
* **Page numbers (folios).** Old-style figures were read as letters ("12" → "i2", "10" → "IO")
  or not at all. A folio token is corrected only when the book's page sequence (neighbouring
  pages) predicts exactly that number; a missing folio is recovered by a magnified re-read of
  the margin, accepted only if it reads exactly the predicted number.

Nothing here invents text: every change is either removal of impossible characters,
punctuation where a quotation is provably open, or a number that two independent signals
agree on. Each change is recorded on the line (`repairs`) and the raw OCR stays in the cache.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

# A run of Vietnamese-block letters, with i/l between them (never a trailing i/l that
# starts the next word: "ạẠạIf" keeps its "If"; see _fix_text for the vocabulary check);
# underscores touching the run belong to it ("_ằ_"). Also an i/l glued right after sentence
# punctuation ("strange?i"): in the pilot that was always a misread closing quote.
GARBAGE = re.compile(r"_?(?:[\u1E00-\u1EFF](?:[iIl](?![A-Za-z]))?)+_?|(?<=[.?!,;:])[iIl](?=[\s_\"']|$)")
WORD_AFTER = re.compile(r"^([iIl])([A-Za-z]+)")
WORD_BEFORE = re.compile(r"([A-Za-z]+)([iIl])$")
CONFUSABLE = str.maketrans({"I": "1", "l": "1", "i": "1", "|": "1", "O": "0", "o": "0"})


_DICT: set[str] | None = None


def dictionary() -> set[str]:
    """The system word list (macOS /usr/share/dict/words); empty where absent. Used to decide that a
    token is NOT an English word; it picks a replacement only in `correct_confusions`, on pages with no
    reader text, and only where a single usual misreading of one letter explains the word."""
    global _DICT
    if _DICT is None:
        try:
            with open("/usr/share/dict/words", encoding="utf-8", errors="ignore") as fh:
                _DICT = {w.strip().lower() for w in fh}
        except OSError:
            _DICT = set()
    return _DICT


def known_word(w: str, vocab: set | None = None) -> bool:
    """A word of the word list, or one of its usual forms ("years", "invested", "businesses", "spiked")."""
    vocab = dictionary() if vocab is None else vocab
    w = w.lower().replace("\u2019", "'")
    if w.endswith("'s"):
        w = w[:-2]
    if w in vocab:
        return True
    for suf, rep in (
        ("ies", "y"),
        ("ied", "y"),
        ("es", ""),
        ("s", ""),
        ("ed", ""),
        ("ed", "e"),
        ("d", ""),
        ("ing", ""),
        ("ing", "e"),
        ("ly", ""),
        ("er", ""),
        ("est", ""),
    ):
        if w.endswith(suf) and len(w) - len(suf) >= 2 and w[: -len(suf)] + rep in vocab:
            return True
    return False


GLUED_I = re.compile(r"\b([A-Za-z]{3,})i\b(?!-)")


def strip_glued_i(text: str, vocab: dict[str, int], quote_open: bool) -> tuple[str, list[dict]]:
    """'Reporti Weekly' -> 'Report" Weekly' — only where a quotation is open at that point (so the
    i can only be its closing quote), the word with the i is not an English word, and the book
    uses the word without it. Never on a word that continues on the next line ("capabili-")."""
    reps: list[dict] = []
    d = dictionary()
    out, pos = [], 0
    for m in GLUED_I.finditer(text):
        before = text[pos : m.start()]
        quote_open ^= before.count('"') % 2 == 1
        base, whole = m.group(1), m.group(0)
        if (
            quote_open
            and d
            and whole.lower() not in d
            and vocab.get(base.lower(), 0) >= 2
            and vocab.get(whole.lower(), 0) <= 2
        ):
            out += [before, base + '"']
            reps.append({"kind": "garbled_quote", "from": whole, "to": base + '"'})
            quote_open = False
        else:
            out += [before, whole]
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), reps


def book_vocabulary(ocrs: list[dict]) -> dict[str, int]:
    vocab: dict[str, int] = {}
    for o in ocrs:
        for ln in o.get("lines", []):
            clean = re.sub(
                r"[A-Za-z]*(?:" + GARBAGE.pattern + r")[A-Za-z]*", " ", ln.get("text", "")
            )  # skip garbled words
            for w in re.findall(r"[A-Za-z]+", clean):
                vocab[w.lower()] = vocab.get(w.lower(), 0) + 1
    return vocab


def _fix_text(text: str, quote_open: bool, vocab: dict[str, int]) -> tuple[str, bool, list[dict]]:
    """Repair one string; returns (new text, quote_open after it, repairs)."""
    out, pos, reps = [], 0, []
    for m in GARBAGE.finditer(text):
        seg = text[pos : m.start()]
        quote_open ^= seg.count('"') % 2 == 1
        # An i/l glued before the garbage belongs to it when the book never writes the longer word.
        wm = WORD_BEFORE.search(seg)
        cut = ""
        if wm and vocab.get((wm.group(1) + wm.group(2)).lower(), 0) == 0 and vocab.get(wm.group(1).lower(), 0) > 0:
            cut, seg = wm.group(2), seg[:-1]
        repl = '"' if quote_open else ""
        if repl:
            quote_open = False
        end = m.end()
        # An i/l glued after the garbage belongs to it when the book never writes that word
        # but does write the word without it ("isaid" -> "said"); "If" stays "If".
        wa = WORD_AFTER.match(text[end:])
        if wa and vocab.get((wa.group(1) + wa.group(2)).lower(), 0) == 0 and vocab.get(wa.group(2).lower(), 0) > 0:
            cut_after = wa.group(1)
            end += 1
        else:
            cut_after = ""
        nxt = text[end : end + 1]
        if nxt and nxt.isalnum():
            repl += " "
        reps.append({"kind": "garbled_quote", "from": cut + m.group(0) + cut_after, "to": repl})
        out += [seg, repl]
        pos = end
    tail = text[pos:]
    quote_open ^= tail.count('"') % 2 == 1
    out.append(tail)
    return "".join(out), quote_open, reps


def repair_quotes(ocrs: list[dict], language: str = "en") -> int:
    """Fix Vision's garbled closing quotes on every page, in place. Returns repairs made.
    Vision writes straight quotes, so a quotation is open after an odd number of '"' on
    the page; only then does the garbage become a closing '"'; otherwise it is just removed."""
    if not language.lower().startswith("en"):
        return 0
    vocab = book_vocabulary(ocrs)
    n = 0
    for ocr in ocrs:
        quote_open = False
        for line in ocr.get("lines", []):
            text = line.get("text", "")
            glued, greps = strip_glued_i(text, vocab, quote_open)
            if greps:
                line["text_raw"] = text
                line["text"] = text = glued
                line.setdefault("repairs", []).extend(greps)
                fixed_words = {r["from"]: r["to"] for r in greps}
                for w in line.get("words") or []:
                    if w["text"] in fixed_words:
                        w["text"] = fixed_words[w["text"]]
                n += len(greps)
            if not GARBAGE.search(text):
                quote_open ^= text.count('"') % 2 == 1
                continue
            new, q_after, reps = _fix_text(text, quote_open, vocab)
            # words: same decisions, applied word by word in order
            wq = quote_open
            new_words = []
            for w in line.get("words") or []:
                if GARBAGE.search(w["text"]):
                    wt, wq, _ = _fix_text(w["text"], wq, vocab)
                    parts = wt.split()
                    if len(parts) <= 1:
                        if parts:
                            new_words.append({**w, "text": parts[0]})
                        continue
                    x, y, bw, bh = w["box"]
                    total = sum(len(p) for p in parts) or 1
                    cur = x
                    for p_ in parts:
                        pw = bw * len(p_) / total
                        new_words.append({"text": p_, "box": [cur, y, pw, bh]})
                        cur += pw
                else:
                    wq ^= w["text"].count('"') % 2 == 1
                    new_words.append(w)
            line.setdefault("text_raw", text)
            line["text"] = new
            if line.get("words"):
                line["words"] = new_words
            line.setdefault("repairs", []).extend(reps)
            quote_open = q_after
            n += len(reps)
    return n


# ---------------------------------------------------------------- punctuation before a closing quote
# Vision reads the small mark before a curly closing quote badly: '."' comes out as one garbled run
# (removed above, taking the period with it), '.’' as "?'" (a statement made a question) or ".?'".
# The page shows which mark it is, so it is read from the ink: the trailing quote marks (small, high,
# taller than wide), then the glyph before them, whose shape and place against the baseline say
# period, comma, ! or ?. Only that mark is set; a quote is added only where OCR's own reading had a
# garbled run or a ?/! the ink does not show, and punctuation OCR read is never deleted.
_QP_NOTE = re.compile(r"[.,?!;:\"'\u201d\u2019][0-9]+$")
_QP_TAIL = re.compile(r"^(.*?)([.,?!;:—]*)([\"'”’]*)$", re.S)


def _ink_components(ink) -> list[list[int]]:
    """8-connected components of a small boolean array: [y0, y1, x0, x1, pixels] each (ends exclusive)."""
    import numpy as np

    h, w = ink.shape
    lab = np.zeros((h, w), np.int32)
    out, n = [], 0
    for y, x in zip(*np.nonzero(ink), strict=False):
        if lab[y, x]:
            continue
        n += 1
        lab[y, x] = n
        st, y0, y1, x0, x1, c = [(y, x)], y, y, x, x, 0
        while st:
            cy, cx = st.pop()
            c += 1
            y0, y1, x0, x1 = min(y0, cy), max(y1, cy), min(x0, cx), max(x1, cx)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < h and 0 <= nx < w and ink[ny, nx] and not lab[ny, nx]:
                        lab[ny, nx] = n
                        st.append((ny, nx))
        out.append([int(y0), int(y1) + 1, int(x0), int(x1) + 1, c])
    return out


def quote_tail_from_ink(gray, base: float, xh: float, tight: bool = False):
    """The end of a word: (mark before the closing quote, number of quote marks), read from a grayscale
    crop whose baseline is at row `base` (x-height `xh` px). The mark is "." "," "!" "?" "—" or ""
    (a letter). None when there is no closing quote or the shapes don't settle it."""
    import numpy as np

    bg = int(np.median(gray))
    ink = gray < min(150, bg - 70)
    comps = [c for c in _ink_components(ink) if c[4] >= max(3, int(0.02 * xh * xh))]
    # the baseline from the letters themselves (a measured line baseline can be off on a short line):
    # the bottom most letter-sized marks share, descenders left out; ties go to the higher one
    bots = [k[1] for k in comps if k[1] - k[0] >= 0.6 * xh and base - 0.5 * xh <= k[1] <= base + 0.6 * xh]
    if len(bots) >= 2:
        tol = max(1.0, 0.15 * xh)
        base = max(bots, key=lambda b: (sum(abs(b2 - b) <= tol for b2 in bots), -b))

    def quote_like(k):
        hh, ww = k[1] - k[0], k[3] - k[2]
        return (
            k[1] <= base - 0.45 * xh
            and k[0] <= base - 0.95 * xh
            and 0.25 * xh <= hh <= 0.85 * xh
            and ww <= 0.7 * xh
            and hh >= 1.05 * ww
        )

    comps.sort(key=lambda k: k[3])
    popped = []
    while comps and quote_like(comps[-1]):
        popped.append(comps.pop())
    # a mark standing over a dot is the stroke of a slanted ! or ?, not a quote
    if popped and comps:
        q = popped[-1]
        if any(
            k[1] - k[0] <= 0.5 * xh and k[0] > q[1] and min(q[3], k[3]) - max(q[2], k[2]) > 0.3 * (k[3] - k[2])
            for k in comps
        ):
            comps.append(popped.pop())
            comps.sort(key=lambda k: k[3])
    nq = len(popped)
    if not nq or not comps:
        return None
    # a closing quote sits against the mark or letter before it; one a word space away opens the next
    # word ("Lincoln, “he"): there is no closing quote here
    if tight and min(k[2] for k in popped) - max(k[3] for k in comps) > 0.5 * xh:
        return None
    groups: list[list] = []  # glyphs: components stacked over each other (! ? i)
    for c in sorted(comps, key=lambda k: k[2]):
        for g in groups:
            gx0, gx1 = min(k[2] for k in g), max(k[3] for k in g)
            if min(gx1, c[3]) - max(gx0, c[2]) > 0.5 * min(gx1 - gx0, c[3] - c[2]):
                g.append(c)
                break
        else:
            groups.append([c])
    groups.sort(key=lambda g: max(k[3] for k in g))
    g = sorted(groups[-1], key=lambda k: k[0])

    def dot(k):
        hh, ww = k[1] - k[0], k[3] - k[2]
        return hh <= 0.5 * xh and ww <= 0.55 * xh and hh <= 1.35 * ww and abs(k[1] - base) <= 0.3 * xh

    if len(g) == 1:
        y0, y1, x0, x1, _ = g[0]
        hh, ww = y1 - y0, x1 - x0
        if dot(g[0]):
            return ".", nq
        if y0 >= base - 0.5 * xh and y1 >= base + 0.15 * xh and hh <= 1.1 * xh and ww <= 0.55 * xh and hh > 1.35 * ww:
            return ",", nq
        if hh <= 0.3 * xh and ww >= 0.9 * xh and base - 0.85 * xh <= (y0 + y1) / 2 <= base - 0.1 * xh:
            return "—", nq
        return ("", nq) if hh >= 0.6 * xh else None
    if len(g) == 2:
        up, lo = g
        if dot(lo) and up[0] <= base - 1.1 * xh and up[1] <= base - 0.2 * xh:
            return ("!" if (up[3] - up[2]) <= 0.38 * xh else "?"), nq
    if any(dot(k) for k in g):
        return None  # a mark joined to a letter (italic): can't tell
    return ("", nq) if max(k[1] - k[0] for k in g) >= 0.6 * xh else None


def restore_quote_punctuation(ocr: dict, image_path) -> int:
    """Set the mark before each closing quote from the page's ink (see above). Run after repair_quotes,
    on lines with a measured baseline. Records a `quote_punct` repair per change; returns how many."""
    import numpy as np
    from PIL import Image

    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    # the page's usual x-height: a line of one short word measures its own badly ("harder?'" -> 10 for 17)
    xhs = sorted(
        ln["x_height"] for ln in ocr.get("lines", []) if ln.get("x_height") and len(ln.get("words") or []) >= 3
    )
    page_xh = xhs[len(xhs) // 2] if xhs else None
    n = 0
    for ln in ocr.get("lines", []):
        ws = ln.get("words") or []
        base, xh = ln.get("baseline"), ln.get("x_height")
        if not ws or not base or not xh:
            continue
        if page_xh and len(ws) < 3 and abs(xh - page_xh) > 0.25 * page_xh:
            xh = page_xh
        garbled_line = any(r.get("kind") == "garbled_quote" for r in ln.get("repairs", []))
        raw = (ln.get("text_raw") or "").split()
        gmap = [bool(GARBAGE.search(t)) for t in raw] if len(raw) == len(ws) else None
        for wi, w in enumerate(ws):
            t = w.get("text", "")
            core, op, oq = _QP_TAIL.match(t).groups()
            if not core or not core[-1].isalnum() or not w.get("box") or _QP_NOTE.search(core):
                continue  # (a footnote number after the quote: 'said."12')
            gw = garbled_line and (gmap[wi] if gmap else True)
            if not (op or oq or gw) or ".." in op or "…" in op or "—" in op:
                continue
            x, y, bw, bh = w["box"]
            nxt = ws[wi + 1]["box"][0] if wi + 1 < len(ws) and ws[wi + 1].get("box") else x + bw + 2.0 * xh
            x0, x1 = max(x, x + bw - 4 * xh), min(x + bw + (2.0 if gw else 0.8) * xh, nxt - 1)
            y0, y1 = base - 1.9 * xh, base + 0.8 * xh
            crop = g[max(0, int(y0 * sy)) : int(y1 * sy), max(0, int(x0 * sx)) : int(x1 * sx)]
            if crop.size == 0 or crop.shape[1] < 3:
                continue
            # (no quote OCR read: the one in the ink must sit against the word, not open the next one)
            r = quote_tail_from_ink(crop, (base - max(0.0, y0)) * sy, xh * sy, tight=not oq)
            if r is None:
                continue
            p_, nq = r
            if (not p_ and op) or (op and op[-1] == p_):
                continue  # never delete punctuation OCR read; agreed: leave it
            if op and not (
                (op[-1] in "?!," and p_ == ".")  # "?'" / ",\"" for ".'"
                or (len(op) >= 2 and op[-1] in "?!" and op[-2] == p_)  # "that,?": the ? was the quote
                or (op in ("?", "!") and p_ in ("?", "!"))
            ):  # "?!"
                continue  # never a "." made a "?", nor a "?" a "," ("You?," titles)
            if not oq and not gw and not (set(op) & set("?!") and p_ != op[-1:]):
                continue  # a quote is added only where OCR's reading was garbled
            qs = oq or {1: "'", 2: '"', 3: "'\""}.get(nq)
            if not qs:
                continue
            if op in ("?", "!") and p_ in ("?", "!") and p_ != op:
                p_ = op + p_  # "?!"
            new = core + p_ + qs
            if new == t:
                continue
            toks = ln.get("text", "").split(" ")
            idx = [i for i, tk in enumerate(toks) if tk == t]
            if len(toks) == len(ws) and toks[wi] == t:
                toks[wi] = new
            elif len(idx) == 1:
                toks[idx[0]] = new
            else:
                continue  # can't place it in the line's text: leave both alone
            ln.setdefault("text_raw", ln.get("text", ""))
            ln["text"] = " ".join(toks)
            w["text"] = new
            ln.setdefault("repairs", []).append({"kind": "quote_punct", "from": t, "to": new})
            n += 1
    return n


def _comma_like(ink, k) -> bool:
    """A component shaped like a curly quote's mark or a comma: its ink heavier in its top half (the
    round head), the thin tail below."""
    y0, y1, x0, x1, _ = k
    sub = ink[y0:y1, x0:x1]
    h = y1 - y0
    top, bot = sub[: h // 2].sum(), sub[h - h // 2 :].sum()
    return top >= 1.3 * max(1, bot)


def closing_double_after_single(gray, base: float, xh: float):
    """Whether the ink at the right of a grayscale crop ends in ’ ” : a single closing quote, then a
    double one (two comma-like marks side by side, of the single's size, at the top of the letters),
    with nothing after it. `base` is the baseline row, `xh` the x-height in px. Returns the double
    quote's right edge in px, or None."""
    import numpy as np

    bg = int(np.median(gray))
    ink = gray < min(150, bg - 70)
    comps = [c for c in _ink_components(ink) if c[4] >= max(3, int(0.02 * xh * xh))]
    bots = [k[1] for k in comps if k[1] - k[0] >= 0.6 * xh and base - 0.5 * xh <= k[1] <= base + 0.6 * xh]
    if len(bots) >= 2:
        tol = max(1.0, 0.15 * xh)
        base = max(bots, key=lambda b: (sum(abs(b2 - b) <= tol for b2 in bots), -b))

    def mark(k):
        hh, ww = k[1] - k[0], k[3] - k[2]
        return (
            k[1] <= base - 0.45 * xh
            and k[0] <= base - 0.95 * xh
            and 0.25 * xh <= hh <= 0.85 * xh
            and ww <= 0.7 * xh
            and hh >= 1.05 * ww
            and _comma_like(ink, k)
        )

    # (a descender of the line above reaching into the crop's top is not on this line)
    comps = sorted((k for k in comps if k[1] > base - 1.5 * xh), key=lambda k: (k[3], k[2]))
    if len(comps) < 4:
        return None
    a, b = comps[-2], comps[-1]  # the double quote's two marks
    s = comps[-3]  # the single quote
    before = comps[-4]  # the mark or letter before it
    if not (mark(a) and mark(b) and mark(s)) or mark(before):
        return None
    ha, hb, hs_ = a[1] - a[0], b[1] - b[0], s[1] - s[0]
    if not (
        b[2] - a[3] <= 0.45 * xh
        and b[2] >= a[3] - 0.05 * xh
        and abs(a[0] - b[0]) <= 0.2 * xh
        and min(ha, hb) >= 0.75 * max(ha, hb)
    ):
        return None  # not a pair: two marks of one size, side by side
    if not (0.75 * max(ha, hb) <= hs_ <= 1.33 * min(ha, hb) and abs(s[0] - a[0]) <= 0.3 * xh):
        return None  # the single quote is the same glyph, as high
    gap = a[2] - s[3]
    if not (0.05 * xh <= gap <= 1.5 * xh):
        return None  # a space's width or less after the single
    if s[2] - before[3] > 0.6 * xh:
        return None  # the single closes the word: against its last mark
    # nothing above or below the pair's span past the single (a stacked mark: not a quote)
    if any(k is not a and k is not b and k is not s and k[3] > s[2] and k[1] > base - 1.5 * xh for k in comps):
        return None
    return b[3]


def outer_quote_from_ink(ocr: dict, page_text, image_path) -> int:
    """The outer quote of a nested close the reader's text left out ('said.’' where the page prints
    'said.’ ”'): a line ending in sentence punctuation and a single closing quote, whose word the
    reader's text has with no double quote after it, takes ” where the ink just right of it is one
    (closing_double_after_single). Run after reconcile_lines, on reader-text pages. Returns lines changed."""
    import numpy as np
    from PIL import Image

    if not page_text:
        return 0
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s))]
    cand = []
    for ln in ocr.get("lines", []):
        ws = ln.get("words") or []
        if not ws or not ln.get("box") or not ws[-1].get("box"):
            continue
        t = ws[-1].get("text", "")
        if not re.search(r"\w[.,!?]\u2019$", t) or not ln.get("text", "").endswith(t):
            continue
        st = _rt_style(t)
        occ = [i for i, b in enumerate(B) if _rt_style(b) == st or _rt_style(b).endswith(st) and len(_rt_core(st)) >= 3]
        # (the reader's text has the word, never with a double quote after it)
        if not occ or any(i + 1 < len(B) and B[i + 1][:1] in '”"' for i in occ):
            continue
        cand.append(ln)
    if not cand:
        return 0
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    lines = ocr.get("lines", [])
    meas = {id(lin): (lin.get("baseline"), lin.get("x_height")) for lin in lines}
    if any(not all(meas[id(lin)]) for lin in cand):
        # (lines not measured yet: measured on a copy, the page's lines left as they are)
        import copy

        tmp = copy.deepcopy({"width": ocr.get("width"), "height": ocr.get("height"), "lines": lines})
        measure_baselines(tmp, image_path)
        meas = {id(lin): (t.get("baseline"), t.get("x_height")) for lin, t in zip(lines, tmp["lines"], strict=False)}
    # the page's usual x-height: a line of a word or two measures its own badly (as in
    # restore_quote_punctuation)
    xhs = sorted(
        v[1] for lin, v in ((lin, meas[id(lin)]) for lin in lines) if v[1] and len(lin.get("words") or []) >= 3
    )
    page_xh = xhs[len(xhs) // 2] if xhs else None
    n = 0
    for ln in cand:
        base, xh = meas[id(ln)]
        if (not base or not xh) and page_xh:
            # (a line the measure skipped, its box too tall for its few letters: the baseline is where
            # most of its letters end)
            lx, ly, lw, lh = ln["box"]
            r0 = max(0, int((ly + 0.3 * lh) * sy))
            reg = g[
                r0 : min(g.shape[0], int((ly + 1.1 * lh) * sy)),
                max(0, int(lx * sx)) : min(g.shape[1], int((lx + lw) * sx)),
            ]
            if reg.size:
                bg_ = int(np.median(reg))
                xp = page_xh * sy
                bots = [
                    k[1]
                    for k in _ink_components(reg < min(150, bg_ - 70))
                    if 0.6 * xp <= k[1] - k[0] <= 1.6 * xp and k[4] >= 0.1 * xp * xp
                ]
                if len(bots) >= 2:
                    tol = max(1.0, 0.15 * xp)
                    bb = max(bots, key=lambda b_: (sum(abs(b2 - b_) <= tol for b2 in bots), -b_))
                    if sum(abs(b2 - bb) <= tol for b2 in bots) >= 2:
                        base, xh = (r0 + bb) / sy, page_xh
        if not base or not xh:
            continue
        if page_xh and len(ln["words"]) < 3 and abs(xh - page_xh) > 0.25 * page_xh:
            xh = page_xh
        w = ln["words"][-1]
        lx, _, lw, _ = ln["box"]
        right = max(lx + lw, w["box"][0] + w["box"][2])
        x0 = max(w["box"][0], right - 5 * xh)
        x1 = right + 3 * xh
        y0, y1 = base - 1.9 * xh, base + 0.8 * xh
        c0, c1 = max(0, int(x0 * sx)), min(g.shape[1], int(x1 * sx))
        crop = g[max(0, int(y0 * sy)) : min(g.shape[0], int(y1 * sy)), c0:c1]
        if crop.size == 0 or crop.shape[1] < 3:
            continue
        end = closing_double_after_single(crop, (base - max(0.0, y0)) * sy, xh * sy)
        # (the crop reaches well past the pair: nothing after it on the line)
        if end is None or c0 + end + 1.0 * xh * sx > c1:
            continue
        t = w["text"]
        w["text"] = t + " \u201d"
        ln.setdefault("text_raw", ln.get("text", ""))
        ln["text"] = ln["text"] + " \u201d"
        ln.setdefault("repairs", []).append({"kind": "outer_quote_ink", "from": t, "to": w["text"]})
        n += 1
    return n


def _folio_token(tok: str) -> str | None:
    if (
        1 <= len(tok) <= 4
        and re.fullmatch(r"[0-9IliO|o]+", tok)
        and re.search(r"[0-9]", tok + ("1" if len(tok) >= 2 else ""))
    ):
        return tok.translate(CONFUSABLE)
    return None


def repair_folio(ocr: dict, expected: int, margin_lines: list[int]) -> int:
    """Replace a misread folio token on a margin line by `expected` when the token's
    confusable-normalized digits equal it exactly. Returns repairs made."""
    n = 0
    for i in margin_lines:
        line = ocr["lines"][i]
        toks = line["text"].split()
        for k in (0, len(toks) - 1):
            if not toks:
                continue
            t = toks[k]
            fixed = _folio_token(t)
            if fixed and fixed == str(expected) and t != fixed:
                line.setdefault("repairs", []).append({"kind": "folio_digits", "from": t, "to": fixed})
                line.setdefault("text_raw", line["text"])
                toks[k] = fixed
                line["text"] = " ".join(toks)
                for w in line.get("words") or []:
                    if w["text"] == t:
                        w["text"] = fixed
                n += 1
                return n
    return n


def recover_folio(ocr: dict, image: Path, expected: int, native_exe: Path, bands=((0.0, 0.09), (0.91, 1.0))) -> bool:
    """Re-read the top and bottom margins magnified; add the folio line if (and only if)
    a standalone token there reads exactly `expected`."""
    W, H = float(ocr["width"]), float(ocr["height"])
    # Already on the page (just not classified as a folio)? Then there is nothing to recover.
    for ln in ocr.get("lines", []):
        y = ln["box"][1]
        if y < H * 0.12 or y > H * 0.88:
            toks = [w["text"] for w in ln.get("words") or []] or ln.get("text", "").split()
            for t in toks:
                if (_folio_token(t) or t) == str(expected):
                    return False
    with Image.open(image) as im:
        im.load()
        sx, sy = im.width / W, im.height / H
        for t0, t1 in bands:
            box = (0, int(t0 * im.height), im.width, int(t1 * im.height))
            crop = im.crop(box)
            big = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS)
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / "band.png"
                big.save(p)
                r = subprocess.run([str(native_exe), "ocr", str(p), "--lang", "en-US"], capture_output=True, text=True)
            if r.returncode != 0:
                continue
            res = json.loads(r.stdout.strip().split("\n")[-1])
            for ln in res.get("lines", []):
                for w in ln.get("words") or [{"text": ln["text"], "box": ln["box"]}]:
                    fixed = _folio_token(w["text"]) or (w["text"] if w["text"].isdigit() else None)
                    if fixed == str(expected):
                        bx = w["box"]
                        x = bx[0] / 3 / sx
                        y = (bx[1] / 3 + box[1]) / sy
                        line = {
                            "text": fixed,
                            "confidence": round(float(ln.get("confidence", 0)), 3),
                            "box": [x, y, bx[2] / 3 / sx, bx[3] / 3 / sy],
                            "words": [{"text": fixed, "box": [x, y, bx[2] / 3 / sx, bx[3] / 3 / sy]}],
                            "repairs": [
                                {
                                    "kind": "folio_recovered",
                                    "from": w["text"],
                                    "to": fixed,
                                    "how": "magnified margin re-read matched the page sequence",
                                }
                            ],
                        }
                        # keep the line list in top-to-bottom order (Vision's own order)
                        k = next((j for j, ln in enumerate(ocr["lines"]) if ln["box"][1] > y), len(ocr["lines"]))
                        ocr["lines"].insert(k, line)
                        return True
    return False


# ---------------------------------------------------------------- glyph confusions (measured on a live capture)
# Vision reads this family of book fonts' "1" as "I" (and sometimes "0" as "O") inside numbers, and an initial
# "J" as "F". Both are repaired only where the result is certain: a token that already contains a digit, or a
# capitalized word absent from the dictionary and the book whose J-form is present in either.
DIGIT_TOKEN = re.compile(r"(?<![A-Za-z])(?=[0-9IlO]*[0-9])[0-9IlO]{2,}(?![A-Za-z])")
DIGIT_SUFFIX = re.compile(r"(?<=[a-z])(?=[0-9IlO]*[0-9])[0-9IlO]{2,}\b")  # "pubI53" (a URL or code)
J_AS_F = re.compile(r"\bF([a-z]{2,})\b")


# letters OCR confuses in rounded or small type ("taced" / "faced", "reincarnotion" / "reincarnation")
_CONFUSIONS = (
    ("a", "o"),
    ("o", "a"),
    ("t", "f"),
    ("f", "t"),
    ("c", "e"),
    ("e", "c"),
    ("l", "i"),
    ("i", "l"),
    ("rn", "m"),
    ("m", "rn"),
    ("cl", "d"),
    ("d", "cl"),
    ("h", "b"),
    ("b", "h"),
    ("u", "n"),
    ("n", "u"),
    ("u", "v"),
    ("v", "u"),
    ("vv", "w"),
    ("ii", "u"),
)


def book_bigrams(ocrs: list[dict]) -> dict[tuple, int]:
    """How often each pair of neighbouring words appears in the book's text (lower case, within a line)."""
    big: dict[tuple, int] = {}
    for o in ocrs:
        for ln in o.get("lines", []):
            ws = [w.lower() for w in re.findall(r"[A-Za-z]+", ln.get("text", ""))]
            for a, b in zip(ws, ws[1:], strict=False):
                big[(a, b)] = big.get((a, b), 0) + 1
    return big


def correct_confusions(ocrs: list[dict], vocab: dict[str, int], unknown, bigrams: dict | None = None) -> list[dict]:
    """Words misread on pages with no reader text to check them against (pictures of pages, forms):
    a word the spell checker doesn't know becomes the one word that a single usual OCR confusion of its
    letters makes, and only where that word is a known one the book itself uses (or, at seven letters or
    more, any word the spell checker knows). Never a word broken at a line's end, never under four
    letters, never where two words fit ("loue": "love" or "lone"). `unknown(words)` returns the words
    the spell checker doesn't know. A short lower-case word ("out ot it") is corrected the same way when
    the book's own word pairs settle which word it is ("out of" and "of it", not "out at"): the one fit
    used at least three times as often as any other, given `bigrams` (book_bigrams). Only the text layer's
    lines; returns the corrections made."""
    found = []  # (line, token index, word, prefix, suffix, candidate)
    for o in ocrs:
        lines = [ln for ln in o.get("lines", []) if ln.get("text", "").strip()]
        for li, ln in enumerate(lines):
            toks = ln["text"].split()
            broken_before = li > 0 and re.search(r"[-­]$", lines[li - 1]["text"].strip())
            for ti, tok in enumerate(toks):
                if bigrams and not (ti == 0 and broken_before):
                    sm = re.match(r"^([^\w]*)([a-z]{2,3})([^\w-]*)$", tok)
                    if sm and not known_word(sm.group(2)) and vocab.get(sm.group(2), 0) < 2:
                        w = sm.group(2)
                        cands = set()
                        for a, c in _CONFUSIONS:
                            for k in (x.start() for x in re.finditer(re.escape(a), w)):
                                cw = w[:k] + c + w[k + len(a) :]
                                if cw != w and known_word(cw) and vocab.get(cw, 0) >= 5:
                                    cands.add(cw)
                        prev_w = re.sub(r"[^a-z]", "", toks[ti - 1].lower()) if ti else ""
                        next_w = re.sub(r"[^a-z]", "", toks[ti + 1].lower()) if ti + 1 < len(toks) else ""
                        score = {c: bigrams.get((prev_w, c), 0) + bigrams.get((c, next_w), 0) for c in cands}
                        ranked = sorted(score.items(), key=lambda kv: -kv[1])
                        if ranked and ranked[0][1] >= 3 and (len(ranked) == 1 or ranked[0][1] >= 3 * ranked[1][1]):
                            found.append((ln, ti, w, sm.group(1), sm.group(3), ranked[0][0]))
                        continue
                m = re.match(r"^([^\w]*)([A-Za-z]{4,})([^\w-]*)$", tok)
                if not m or (ti == 0 and broken_before):
                    continue
                w = m.group(2)
                if known_word(w) or vocab.get(w.lower(), 0) >= 2:
                    continue
                cands = set()
                for a, c in _CONFUSIONS:
                    for k in (x.start() for x in re.finditer(re.escape(a), w)):
                        cw = w[:k] + c + w[k + len(a) :]
                        if known_word(cw) and (vocab.get(cw.lower(), 0) >= 2 or len(cw) >= 7):
                            cands.add(cw)
                if len(cands) == 1:
                    found.append((ln, ti, w, m.group(1), m.group(3), cands.pop()))
    if not found:
        return []
    unk = unknown(sorted({f[2] for f in found} | {f[5] for f in found}))
    made = []
    for ln, ti, w, pre, suf, cw in found:
        if w not in unk or cw in unk:
            continue
        toks = ln["text"].split()
        new = pre + cw + suf
        if ln.get("words"):
            if len(ln["words"]) != len(toks) or ln["words"][ti].get("text") != toks[ti]:
                continue  # (the text layer is drawn from the words: both or neither)
            ln["words"][ti]["text"] = new
        toks[ti] = new
        ln["text"] = " ".join(toks)
        ln.setdefault("repairs", []).append({"kind": "ocr_confusion", "from": w, "to": cw})
        made.append({"from": w, "to": cw})
    return made


def repair_glyphs(ocrs: list[dict]) -> int:
    """Fix digit/letter and J/F confusions in place (line text). Returns the number of tokens changed."""
    words = dictionary()
    vocab = book_vocabulary(ocrs)

    def known(w):
        return w.lower() in words or vocab.get(w, 0) >= 2

    n = 0

    def fix(t: str) -> str:
        t2 = DIGIT_TOKEN.sub(lambda m: m.group(0).translate(str.maketrans({"I": "1", "l": "1", "O": "0"})), t)
        t2 = DIGIT_SUFFIX.sub(lambda m: m.group(0).translate(str.maketrans({"I": "1", "l": "1", "O": "0"})), t2)
        return J_AS_F.sub(
            lambda m: ("J" + m.group(1)) if not known("F" + m.group(1)) and known("J" + m.group(1)) else m.group(0), t2
        )

    for o in ocrs:
        for ln in o.get("lines", []):
            t = ln.get("text", "")
            t2 = fix(t)
            if t2 != t:
                n += sum(1 for a, b in zip(t.split(), t2.split(), strict=False) if a != b) or 1
                ln.setdefault("repairs", []).append({"kind": "glyph", "before": t})
                ln["text"] = t2
                # the text layer is drawn from the words: the same repair there ("I948" stayed in the PDF)
                ws = ln.get("words") or []
                if len(ws) == len(t2.split()):
                    for w, nt in zip(ws, t2.split(), strict=False):
                        if w.get("text") != nt and fix(w.get("text", "")) == nt:
                            w["text"] = nt
    return n


_LOOKALIKE_SRC = "АВЕЗКМНОРСТУХаеорсухіІЗ"
_LOOKALIKE = str.maketrans(_LOOKALIKE_SRC, "ABE3KMHOPCTYXaeopcyxiI3")


# italic type adds look-alikes upright type doesn't have (italic u, n, m, k read as и, п, т, к)
_ITALIC_LOOKALIKE = str.maketrans(_LOOKALIKE_SRC + "ипткИП", "ABE3KMHOPCTYXaeopcyxiI3unmkUN")


def fix_lookalikes(ocr: dict) -> int:
    """OCR sometimes reads Latin capitals and digits as Cyrillic look-alikes ("З Мау 1905" for "3 May
    1905"), which breaks search. In a line that is otherwise Latin or digits, look-alike letters are
    replaced when every Cyrillic letter on the line is a look-alike. Returns words changed."""
    n = 0
    for ln in ocr.get("lines", []):
        t = ln.get("text") or ""
        cyr = set(re.findall(r"[\u0400-\u04FF]", t))
        # only when every Cyrillic letter on the line has a Latin twin: genuine Russian always has letters
        # that don't (Ж, Ы, д, л...), so it is never touched
        if not cyr or not cyr <= set(_LOOKALIKE_SRC):
            continue
        ln["text"] = t.translate(_LOOKALIKE)
        for w in ln.get("words") or []:
            if re.search(r"[\u0400-\u04FF]", w.get("text", "")):
                w["text"] = w["text"].translate(_LOOKALIKE)
                n += 1
    return n


def drop_ornaments(ocr: dict) -> int:
    """Remove lines that are decoration read as text: no letters, and either no digits or a leading
    symbol (a fleuron under a heading came out as "_20"). Page numbers, index continuation lines and
    bare chapter numbers ("3", "IV") stay. Returns the number removed."""
    keep, dropped = [], 0
    for ln in ocr.get("lines", []):
        t = (ln.get("text") or "").strip()
        if not re.search(r"[A-Za-z]", t) and (not re.search(r"\d", t) or re.match(r"^[_~^`|\\/<>«»•·*=+]", t)):
            dropped += 1
            continue
        keep.append(ln)
    ocr["lines"] = keep
    return dropped


def recover_standalone(ocr: dict, reader_text: list[str], image_path, native_bin=None) -> int:
    """A short item the reader's own text has on this page (a chapter number "3", a roman "IV") that OCR
    missed in large display type: re-read ink OCR didn't cover, magnified, and add it where it reads
    exactly as the reader's text says. Returns the number added."""
    import tempfile
    from pathlib import Path

    import numpy as np
    from PIL import Image

    from . import native

    wanted = [t.strip() for t in (reader_text or []) if re.fullmatch(r"\d{1,3}|[IVXLC]{1,6}", t.strip())]
    have = {(ln.get("text") or "").strip() for ln in ocr.get("lines", [])}
    wanted = [t for t in dict.fromkeys(wanted) if t not in have]
    if not wanted:
        return 0
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    ink = g < 140
    for ln in ocr.get("lines", []):
        x, y, w, h = ln["box"]
        ink[max(0, int((y - 6) * sy)) : int((y + h + 6) * sy), max(0, int((x - 6) * sx)) : int((x + w + 6) * sx)] = (
            False
        )
    rows = np.where(ink.sum(axis=1) > 2)[0]
    if not len(rows):
        return 0
    bands, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 8:
            bands.append((start, prev + 1))
            start = r
        prev = r
    bands.append((start, prev + 1))
    added = 0
    with tempfile.TemporaryDirectory() as td:
        for y0, y1 in bands:
            if y1 - y0 < 15:
                continue
            cols = np.where(ink[y0:y1].any(axis=0))[0]
            segs, s0, pv = [], cols[0], cols[0]
            for c in cols[1:]:
                if c - pv > 25:
                    segs.append((s0, pv + 1))
                    s0 = c
                pv = c
            segs.append((s0, pv + 1))
            for x0, x1 in segs:
                pad = 30
                base = Image.fromarray(g[max(0, y0 - pad) : y1 + pad, max(0, x0 - pad) : x1 + pad])
                got = None
                for scale in (2, 3):
                    f = Path(td) / f"c{y0}_{x0}_{scale}.png"
                    base.resize((base.width * scale, base.height * scale)).save(f)
                    try:
                        lines = native.call("ocr", str(f), timeout=60).get("lines", [])
                    except Exception:
                        continue
                    # OCR may read a "3" as the Cyrillic look-alike "З": compare readings and alternatives as Latin
                    reads = {(ln.get("text") or "").strip().translate(_LOOKALIKE) for ln in lines}
                    for ln in lines:
                        reads |= {
                            (a.get("text") or "").strip().translate(_LOOKALIKE) for a in ln.get("alternatives", [])
                        }
                    hit = next((w for w in wanted if w in reads), None)
                    if hit:
                        got = hit
                        break
                if got:
                    box = [x0 / sx, y0 / sy, (x1 - x0) / sx, (y1 - y0) / sy]
                    ocr["lines"].append(
                        {
                            "text": got,
                            "box": box,
                            "confidence": 1.0,
                            "recovered_from_reader_text": True,
                            "words": [{"text": got, "box": box}],
                        }
                    )
                    wanted.remove(got)
                    added += 1
                    if not wanted:
                        break
            if not wanted:
                break
    ocr["lines"].sort(key=lambda ln: (ln["box"][1], ln["box"][0]))
    return added


class _Read(tuple):
    """(text, box, words) from a band re-read, with OCR's own confidence for the line as `.confidence`."""

    confidence = 0.5


def _read(text, box, words, confidence) -> _Read:
    r = _Read((text, box, words))
    r.confidence = float(confidence if confidence is not None else 0.5)
    return r


def _read_band(band, td, tag):
    """OCR one strip of a page (2-D grey array) on a white margin; Vision's latest model sometimes returns
    nothing for a line it would read at another size, or in pieces, so try those in turn. Returns
    [(text, [x, y, w, h] in the strip's pixels, words)] or []."""
    from pathlib import Path

    from PIL import Image

    from . import native

    m = 60

    def ocr(arr, scale, x_off):
        im = Image.fromarray(arr)
        if scale != 1:
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
        cv = Image.new("L", (im.width + 2 * m, im.height + 2 * m), 255)
        cv.paste(im, (m, m))
        f = Path(td) / f"{tag}_{x_off}_{scale}.png"
        cv.save(f)
        try:
            got = native.call("ocr", str(f), timeout=60).get("lines", [])
        except Exception:
            return []

        def back(b):
            return [x_off + (b[0] - m) / scale, (b[1] - m) / scale, b[2] / scale, b[3] / scale]

        return [
            _read(
                ln["text"],
                back(ln["box"]),
                [{"text": w["text"], "box": back(w["box"])} for w in ln.get("words", [])],
                ln.get("confidence"),
            )
            for ln in got
            if len((ln.get("text") or "").strip()) >= 2 or (ln.get("text") or "").strip().isdigit()
        ]

    for scale in (1, 2, 0.5, 0.75, 1.5):
        got = ocr(band, scale, 0)
        if got:
            return got
    # in pieces, cut at the widest blank columns (word spaces) near even points
    blank = (band < 140).sum(axis=0) == 0
    W = band.shape[1]
    for k in (2, 3):
        cuts = []
        for j in range(1, k):
            target = W * j // k
            cand = [c for c in range(max(0, target - W // 6), min(W, target + W // 6)) if blank[c]]
            if not cand:
                break
            cuts.append(min(cand, key=lambda c: abs(c - target)))
        if len(cuts) != k - 1:
            continue
        edges = [0] + cuts + [W]
        parts = []
        for a, b in zip(edges, edges[1:], strict=False):
            got = []
            for scale in (1, 2, 0.5):
                got = ocr(band[:, a:b], scale, a)
                if got:
                    break
            if not got:
                parts = []
                break
            parts.extend(got)
        if parts:
            text = " ".join(t for t, _, _ in parts)
            x0 = min(b[0] for _, b, _ in parts)
            y0 = min(b[1] for _, b, _ in parts)
            x1 = max(b[0] + b[2] for _, b, _ in parts)
            y1 = max(b[1] + b[3] for _, b, _ in parts)
            return [
                _read(
                    text,
                    [x0, y0, x1 - x0, y1 - y0],
                    [w for _, _, ws in parts for w in ws],
                    min(getattr(p_, "confidence", 0.5) for p_ in parts),
                )
            ]
    return []


_MARKER = re.compile(
    r"^(?:\d{1,3}[.)]|[a-zA-Z][.)]|[\u2022\u25aa\u25a0\u25a1\u25cf\u25cb\u2610\u2023\u25e6*\u2013-]|_{2,})$"
)


def attach_line_starts(ocr: dict, image_path) -> int:
    """What OCR leaves off the start of a line: a list's number or bullet ("1.", "\u2022") and a fill-in
    blank ("____ happened"). OCR reads them unevenly (the 1. dropped, the 2. as a line of its own, the 3.
    joined to its text), so a page's selection and copied text lose them here and there. A marker read as
    a line of its own joins the line to its right; ink just left of a line that no word covers is read:
    a solid dot or square is a bullet, a thin bar a blank, anything else is OCR'd alone and kept only if
    it reads as a number or letter marker. Returns the number of lines changed."""
    import tempfile

    import numpy as np
    from PIL import Image

    lines = [ln for ln in ocr.get("lines", []) if ln.get("box")]
    if len(lines) < 3:
        return 0
    changed = 0

    def prepend(line, text, box):
        nonlocal changed
        ws = line.get("words") or []
        if text.startswith("_") and ws and set(ws[0].get("text", "")) == {"_"}:
            # "____ _": the blank OCR read in part is one blank
            first = ws[0]
            fx, fy, fw, fh = first["box"]
            x0, x1 = min(fx, box[0]), max(fx + fw, box[0] + box[2])
            first["box"] = [x0, fy, x1 - x0, fh]
            first["text"] = text + first["text"]
            line["text"] = text + (line.get("text") or "")
            x, y, w, h = line["box"]
            nx = min(x, box[0])
            line["box"] = [nx, y, x + w - nx, h]
            changed += 1
            return
        x, y, w, h = line["box"]
        x0, y0 = min(x, box[0]), min(y, box[1])
        x1, y1 = max(x + w, box[0] + box[2]), max(y + h, box[1] + box[3])
        line["box"] = [x0, y0, x1 - x0, y1 - y0]
        line["text"] = text + " " + (line.get("text") or "")
        line["words"] = [{"text": text, "box": list(box)}] + list(line.get("words") or [])
        changed += 1

    # a marker read as its own line joins the text line beside it; a bare number too when it continues
    # the page's numbered list (OCR dropped the full stop of note "4." between "3." and "5.")
    numbered = {
        int(mm.group(1)) for ln in lines for mm in [re.match(r"^(\d{1,3})[.)]\s", (ln.get("text") or "") + " ")] if mm
    }

    def bare(t):
        return re.fullmatch(r"\d{1,3}", t) and (int(t) - 1 in numbered or int(t) + 1 in numbered)

    for m in [
        ln for ln in lines if _MARKER.match((ln.get("text") or "").strip()) or bare((ln.get("text") or "").strip())
    ]:
        if bare((m.get("text") or "").strip()):
            m["text"] = m["text"].strip() + "."
        mx, my, mw, mh = m["box"]
        right = [
            ln
            for ln in lines
            if ln is not m
            and ln["box"][0] > mx + mw * 0.5
            and ln["box"][0] - (mx + mw) < 4 * mh
            and min(my + mh, ln["box"][1] + ln["box"][3]) - max(my, ln["box"][1]) > 0.5 * min(mh, ln["box"][3])
        ]
        if right:
            tgt = min(right, key=lambda ln: ln["box"][0])
            prepend(tgt, (m.get("text") or "").strip(), m["box"])
            lines.remove(m)
    ocr["lines"] = [ln for ln in ocr.get("lines", []) if ln in lines or not ln.get("box")]

    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    covered = np.zeros(g.shape, dtype=bool)
    for ln in ocr.get("lines", []) + ocr.get("figure_lines", []):
        if ln.get("box"):
            x, y, w, h = ln["box"]
            covered[
                max(0, int((y - 2) * sy)) : int((y + h + 2) * sy), max(0, int((x - 3) * sx)) : int((x + w + 3) * sx)
            ] = True
    with tempfile.TemporaryDirectory() as td:
        for k, line in enumerate(lines):
            first = (line.get("text") or "").split(" ")[0]
            if _MARKER.match(first) and not first.startswith("_"):
                continue  # already has its number or bullet
            x, y, w, h = line["box"]
            y0, y1 = int(y * sy), int((y + h) * sy)
            xa, xb = max(0, int((x - 4.5 * h) * sx)), int((x - 2) * sx)
            if xb - xa < 4 or y1 <= y0:
                continue
            ink = (g[y0:y1, xa:xb] < 140) & ~covered[y0:y1, xa:xb]
            cols = np.where(ink.any(axis=0))[0]
            if not len(cols):
                continue
            # the blob nearest the line: columns back from its right end until a gap of half a line height
            right, left = cols[-1], cols[-1]
            for c in cols[::-1]:
                if left - c > 0.5 * h * sx:
                    break
                left = c
            blob = ink[:, left : right + 1]
            if ink[:, :left].any() and left - np.where(ink[:, :left].any(axis=0))[0][-1] < 0.5 * h * sx:
                continue
            rows = np.where(blob.any(axis=1))[0]
            top_px = y0
            if rows[0] == 0 and rows[-1] - rows[0] >= 0.4 * blob.shape[0]:
                # the mark reaches past the line's box (a check box set a little higher than its text):
                # take it whole, from a band a third of a line taller each way
                ext = int(0.35 * h * sy)
                ya0, ya1 = max(0, y0 - ext), min(g.shape[0], y1 + ext)
                full = (g[ya0:ya1, xa + left : xa + right + 1] < 140) & ~covered[ya0:ya1, xa + left : xa + right + 1]
                fr = np.where(full.any(axis=1))[0]
                if len(fr):
                    # only the run of rows connected to the line's own band
                    runs, st = [], fr[0]
                    for a_, b_ in zip(fr, fr[1:], strict=False):
                        if b_ - a_ > 1:
                            runs.append((st, a_))
                            st = b_
                    runs.append((st, fr[-1]))
                    r0, r1 = next(((a_, b_) for a_, b_ in runs if a_ <= (y1 - ya0) and b_ >= (y0 - ya0)), (None, None))
                    if r0 is not None and (r1 - r0 + 1) <= 1.2 * (y1 - y0):
                        blob = full[r0 : r1 + 1]
                        rows = np.arange(blob.shape[0])
                        top_px = ya0 + r0  # the mark's own top (used for its box below)
            bh, bw = rows[-1] - rows[0] + 1, right - left + 1
            if bw > 4 * h * sx:
                continue
            box = [(xa + left) / sx, (top_px + rows[0]) / sy, bw / sx, bh / sy]
            fill = blob[rows[0] : rows[-1] + 1].mean()
            text = None
            if bh <= 0.15 * (y1 - y0) and bw >= 1.2 * bh * 4 and rows[-1] >= 0.7 * (y1 - y0):
                text = "_" * max(
                    2, int(round(bw / (0.5 * (y1 - y0))))
                )  # a blank to fill in (on the baseline; a dash sits higher)
            elif fill > 0.6 and 0.6 < bw / max(1, bh) < 1.7 and bh < 0.6 * (y1 - y0):
                text = "\u2022"  # a bullet
            elif (
                0.7 < bw / max(1, bh) < 1.4
                and bh < 1.15 * (y1 - y0)
                and bh >= max(6, 0.3 * (y1 - y0))
                and not blob[rows[0] : rows[-1] + 1][bh // 3 : bh - bh // 3, bw // 3 : bw - bw // 3].any()
                and blob[rows[0] : rows[-1] + 1][:, 0].mean() > 0.6
                and blob[rows[0] : rows[-1] + 1][:, -1].mean() > 0.6
            ):
                text = "\u25a1"  # a check box to tick
            else:
                # the crop takes a margin above and below (an italic f reaches past the line's box) and
                # only this mark's columns, with a little white either side
                my = int(0.25 * (y1 - y0))
                ya, yb = max(0, y0 - my), min(g.shape[0], y1 + my)
                band = np.full((yb - ya, bw + 16), 255, dtype=g.dtype)
                band[:, 8 : 8 + bw] = g[ya:yb, xa + left : xa + right + 1]
                got = _read_band(band, td, f"m{k}")
                t = got[0][0].strip() if got else ""
                if re.fullmatch(r"\d{1,3}[.)]|[a-zA-Z][.)]", t):
                    text = t
                elif (line.get("words") or [{}])[0].get("text", "").startswith("_") and re.fullmatch(
                    r"[A-Za-z][A-Za-z'\u2019-]{0,15}[.,;:!?]?", t
                ):
                    text = t  # "If ______ happens": the word before a blank
            if text:
                prepend(line, text, box)
    # a bullet OCR did read is named by its shape too, so one list's markers all read the same
    for line in lines:
        w0 = (line.get("words") or [None])[0]
        if not w0 or w0.get("text") not in (
            "\u2022",
            "\u25a0",
            "\u25aa",
            "\u25cf",
            "\u25a1",
            "\u25cb",
            "\u2610",
            "\u53e3",
        ):
            continue
        x, y, w, h = w0["box"]
        m = 0.3 * h  # OCR's box can clip the marker's sides
        reg = (
            g[max(0, int((y - m) * sy)) : int((y + h + m) * sy), max(0, int((x - m) * sx)) : int((x + w + m) * sx)]
            < 140
        )
        if not reg.any():
            continue
        # the shape at the marker's own place (not a sliver of the next letter): flood fill from the
        # ink pixel nearest the marker's centre
        cy, cx = reg.shape[0] // 2, int(round((m + w / 2) * sx))
        ys, xs = np.nonzero(reg)
        j = int(np.argmin((ys - cy) ** 2 + (xs - cx) ** 2))
        part = np.zeros_like(reg)
        stack = [(int(ys[j]), int(xs[j]))]
        while stack:
            a, c = stack.pop()
            if part[a, c]:
                continue
            part[a, c] = True
            for da in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    na, nc = a + da, c + dc
                    if 0 <= na < reg.shape[0] and 0 <= nc < reg.shape[1] and reg[na, nc] and not part[na, nc]:
                        stack.append((na, nc))
        rr, cc = np.where(part.any(axis=1))[0], np.where(part.any(axis=0))[0]
        b = part[rr[0] : rr[-1] + 1, cc[0] : cc[-1] + 1]
        bh, bw = b.shape
        if not 0.7 < bw / max(1, bh) < 1.4 or bh < 6:
            continue
        if bh < 0.3 * line["box"][3] * sy:  # a small dot is a solid bullet whatever OCR saw
            hollow = False
        else:
            hollow = None
        if hollow is None:
            hollow = not b[bh // 3 : bh - bh // 3, bw // 3 : bw - bw // 3].any()
        new = ("\u25a1" if b[:, 0].mean() > 0.6 and b[:, -1].mean() > 0.6 else "\u25cb") if hollow else "\u2022"
        if new != w0["text"]:
            line["text"] = new + (line.get("text") or "")[len(w0["text"]) :]
            w0["text"] = new
            changed += 1
    return changed


def split_merged_lines(ocr: dict, image_path, book_h: float | None = None) -> int:
    """Two printed lines OCR read as one (it returns a garbled line twice the usual height, e.g. "g in
    stadent pas parenthe stud" for two lines about a student's parents): a line about twice the page's
    usual height whose ink shows two bodies of small letters, one above the other at about a line's
    spacing, is cut between them and each half read on its own. A large heading or a first line with a
    drop cap has one body of small letters and is left alone. Returns the number of lines split."""
    import tempfile

    import numpy as np
    from PIL import Image

    lines = [ln for ln in ocr.get("lines", []) if ln.get("box")]
    if not lines or (len(lines) < 5 and not book_h):
        return 0
    widest = max(ln["box"][2] for ln in lines)
    sparse = len(lines) < 5
    if sparse:
        # a page with a line or two (a footnote carried over onto a page of its own): too few lines for a usual height of its own, so the book's; the ink test below decides
        med = book_h
        tall = [ln for ln in lines if 1.5 * med <= ln["box"][3] <= 3.0 * med]
    else:
        # the usual height of the page's running text (wide lines: a picture's small labels don't count)
        hs = sorted(ln["box"][3] for ln in lines if ln["box"][2] >= 0.5 * widest) or sorted(
            ln["box"][3] for ln in lines
        )
        med = hs[len(hs) // 2]
        # (up to three printed lines: OCR also runs three together, often beside a drop cap)
        tall = [ln for ln in lines if 1.6 * med <= ln["box"][3] <= 3.6 * med]
    # also in smaller type (notes at a page's foot): a line about twice the height of the lines around it
    by_y = sorted(lines, key=lambda ln: ln["box"][1])
    local: dict = {}
    for i, ln in enumerate(by_y):
        if ln in tall:
            continue
        near = [o["box"][3] for o in by_y[max(0, i - 3) : i] + by_y[i + 1 : i + 4] if o["box"][2] >= 0.3 * widest]
        if len(near) >= 3:
            loc = sorted(near)[len(near) // 2]
            if loc < 0.85 * med and 1.6 * loc <= ln["box"][3] <= 2.6 * loc:
                tall.append(ln)
                local[id(ln)] = loc
    if not tall:
        return 0
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    n = 0
    with tempfile.TemporaryDirectory() as td:
        for k, line in enumerate(tall):
            x, y, w, h = line["box"]
            m_ = local.get(id(line), med)
            r0, r1 = max(0, int(y * sy)), min(g.shape[0], int((y + h) * sy))
            c0, c1 = max(0, int(x * sx)), min(g.shape[1], int((x + w) * sx))
            if not sparse:
                # OCR's box for a merged line can start a few letters in ("alls" for "pitfalls"): read from
                # the text column's left edge, unless something big sits there (a drop cap)
                col = [ln["box"][0] for ln in lines if ln["box"][2] >= 0.6 * widest and ln is not line]
                if col:
                    left = int(sorted(col)[len(col) // 4] * sx)
                    gap = g[r0:r1, max(0, left - 2) : c0]
                    if left < c0 and gap.size and not ((gap < 150).sum(axis=0) > 0.6 * (r1 - r0)).any():
                        c0 = max(0, left - 4)
            reg = g[r0:r1, c0:c1]
            cnt = (reg < 150).sum(axis=1)
            if cnt.max() < 5:
                continue
            if not sparse and ((cnt[:3] >= 0.45 * cnt.max()).any() or (cnt[-3:] >= 0.45 * cnt.max()).any()):
                # the box starts or ends inside a row of letters (OCR cut a line short): take in the rest of it
                # (unless that row is a line OCR read on its own, overlapping this box: then leave it out)
                others = [
                    o["box"]
                    for o in lines
                    if o is not line
                    and min(o["box"][0] + o["box"][2], x + w) - max(o["box"][0], x) > 0.5 * min(w, o["box"][2])
                ]
                if (cnt[:3] >= 0.45 * cnt.max()).any():
                    above = [o for o in others if o[1] < y < o[1] + o[3] < y + h]
                    r0 = int(max(o[1] + o[3] for o in above) * sy) if above else max(0, r0 - int(0.4 * m_ * sy))
                if (cnt[-3:] >= 0.45 * cnt.max()).any():
                    below = [o for o in others if y < o[1] < y + h < o[1] + o[3]]
                    r1 = int(min(o[1] for o in below) * sy) if below else min(g.shape[0], r1 + int(0.4 * m_ * sy))
                reg = g[r0:r1, c0:c1]
                if reg.shape[0] < 4 or reg.shape[1] < 4:
                    continue  # (nothing left once a neighbour's line is left out)
                cnt = (reg < 150).sum(axis=1)

            def rows(level):
                hot = cnt >= level * cnt.max()
                out, st = [], None
                for i, v in enumerate(hot):
                    if v and st is None:
                        st = i
                    elif not v and st is not None:
                        out.append((st, i))
                        st = None
                if st is not None:
                    out.append((st, len(hot)))
                return out

            def sparse_body(level):
                # (smaller type than the book's text, often in a light face: a row of letters can show a
                # one- to three-pixel break; it is still one row, and its size is judged against the other)
                runs = rows(level)
                if not runs:
                    return []
                joined = [runs[0]]
                for r in runs[1:]:
                    if r[0] - joined[-1][1] <= 3:
                        joined[-1] = (joined[-1][0], r[1])
                    else:
                        joined.append(r)
                big = max(r[1] - r[0] for r in joined)
                return [r for r in joined if (r[1] - r[0]) >= 0.5 * big]

            if sparse:
                # (a short second line, a footnote's "ter on, she led the ...", has half the ink of a full one and only shows at a lower level)
                body = sparse_body(0.45)
                for level in (0.3, 0.2):
                    if len(body) == 2:
                        break
                    body = sparse_body(level)
            else:
                body = [r for r in rows(0.45) if (r[1] - r[0]) >= 0.25 * m_ * sy]

            def rows_ok(bd):
                # bodies of small letters a line's spacing apart, of about one size
                if not 2 <= len(bd) <= 3:
                    return False
                return all(
                    0.6 * m_ * sy <= q[1] - p[1] <= 1.6 * m_ * sy
                    and abs((p[1] - p[0]) - (q[1] - q[0])) <= 0.35 * max(p[1] - p[0], q[1] - q[0])
                    for p, q in zip(bd, bd[1:], strict=False)
                )

            # the usual case: two lines, read as before
            plain = (
                len(body) == 2
                and (sparse or line["box"][3] <= 2.6 * m_)
                and 0.6 * m_ * sy <= body[1][1] - body[0][1] <= 1.6 * m_ * sy
                and abs((body[0][1] - body[0][0]) - (body[1][1] - body[1][0])) <= 0.35 * (body[1][1] - body[1][0])
            )
            if not plain:
                if sparse:
                    continue
                # three lines, or a short line whose letters hardly reach the threshold: look again lower
                # (the level that finds the most lines: a paragraph's short last line, "right.", only shows lower)
                found = [
                    b
                    for b in (
                        [r for r in rows(level) if (r[1] - r[0]) >= 0.25 * m_ * sy] for level in (0.45, 0.3, 0.2, 0.1)
                    )
                    if rows_ok(b)
                ]
                if not found:
                    continue
                body = max(found, key=len)
            cuts = (
                [0]
                + [(p[1] + q[0]) // 2 + int(0.15 * (q[1] - q[0])) for p, q in zip(body, body[1:], strict=False)]
                + [reg.shape[0]]
            )
            halves = []
            names = ("t", "b") if len(cuts) == 3 else tuple(str(t) for t in range(len(cuts) - 1))
            for ti, (tag, (h0, h1)) in enumerate((names[t], (cuts[t], cuts[t + 1])) for t in range(len(cuts) - 1)):
                got = _read_band(reg[h0:h1], td, f"s{k}{tag}")
                # (two words at least; a paragraph's last line can be one word, "right.")
                last = ti == len(cuts) - 2 and not plain
                if not got or len(re.findall(r"[A-Za-z]{2,}", got[0][0])) < (1 if last else 2):
                    halves = []
                    break
                text, box, words = got[0]

                def to_page(b, h0=h0):
                    return [(c0 + b[0]) / sx, (r0 + h0 + b[1]) / sy, b[2] / sx, b[3] / sy]

                # (OCR's own confidence in the re-read half; 0.5 where it gave none)
                conf = getattr(got[0], "confidence", 0.5)
                halves.append(
                    {
                        "text": text,
                        "box": to_page(box),
                        "confidence": conf,
                        "split_from_merged_line": True,
                        "words": [{"text": wd["text"], "box": to_page(wd["box"])} for wd in words],
                    }
                )
            if halves and not plain and not sparse:
                # (the wider search must read better than the line it replaces: a garbled merged line is
                # often made of short real words, "cue be cold at would not with", so it is judged by how
                # many real words it gives, most of what it reads being real)
                vocab = dictionary()

                def ws(t):
                    return re.findall(r"[A-Za-z]{2,}", t or "")

                def real(t):
                    return sum(1 for x in ws(t) if known_word(x, vocab))

                got_t = " ".join(hf["text"] for hf in halves)

                def odd(t):
                    return len(ws(t)) - real(t)

                was = line.get("text")
                better = real(got_t) >= real(was) + 3 or (real(got_t) > real(was) and odd(got_t) < odd(was))
                if not better or real(got_t) < 0.75 * len(ws(got_t)):
                    halves = []
            if len(halves) == 2 and sparse:
                # (with no usual height of the page's own to go by, the re-read must read better than the
                # line it replaces: more of its words real words; a clean display line such as a
                # document's classification banner is left as OCR read it)
                vocab = dictionary()

                def share(t):
                    return (lambda w: sum(1 for x in w if x.lower() in vocab) / max(1, len(w)))(
                        re.findall(r"[A-Za-z]{2,}", t or "")
                    )

                if share(" ".join(hf["text"] for hf in halves)) <= share(line.get("text")):
                    halves = []
            if len(halves) >= 2:
                # OCR often also returned one of the two printed lines on its own (a chapter's first lines
                # beside a drop cap: one tall garbled line, plus the second line read cleanly). That half is
                # a second, worse copy of a line already there: keep the clean one only.
                others = [o for o in ocr["lines"] if o is not line and o.get("box")]
                halves = [hf for hf in halves if not any(_same_line(hf, o) for o in others)]
                i = ocr["lines"].index(line)
                ocr["lines"][i : i + 1] = halves
                n += 1
    return n


def reread_marked_lines(ocr: dict, image_path) -> int:
    """A line where OCR put its "can't read this" mark (¿) for curly quotes it lost, often with letters lost
    next to them ("sometime fatigu¿o boredo¿" for 'sometimes "fatigue" or "boredom"'): read the
    line's band again on its own and keep that reading when it has fewer marks and more real words.
    Returns the number of lines replaced."""
    import tempfile

    import numpy as np
    from PIL import Image

    marked = [ln for ln in ocr.get("lines", []) if ln.get("box") and "\u00bf" in (ln.get("text") or "")]
    if not marked:
        return 0
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])

    def ws(t):
        return re.findall(r"[A-Za-z]{2,}", t or "")

    def real(t):
        return sum(1 for x in ws(t) if known_word(x))

    n = 0
    with tempfile.TemporaryDirectory() as td:
        for k, line in enumerate(marked):
            x, y, w, h = line["box"]
            best = None
            for pad in (0.1, 0.25):
                r0, r1 = max(0, int((y - pad * h) * sy)), min(g.shape[0], int((y + h + pad * h) * sy))
                c0, c1 = max(0, int((x - 0.5 * h) * sx)), min(g.shape[1], int((x + w + 0.5 * h) * sx))
                got = _read_band(g[r0:r1, c0:c1], td, f"m{k}{pad}")
                if len(got) != 1:
                    continue  # one line in, one line out: else not this line's reading
                text, box, words = got[0]
                if best is None or (text.count("\u00bf"), -real(text)) < (best[0].count("\u00bf"), -real(best[0])):

                    def to_page(b, r0=r0, c0=c0):
                        return [(c0 + b[0]) / sx, (r0 + b[1]) / sy, b[2] / sx, b[3] / sy]

                    best = (text, to_page(box), [{"text": wd["text"], "box": to_page(wd["box"])} for wd in words])
            was = line.get("text") or ""
            if not best or best[0].count("\u00bf") >= was.count("\u00bf") or real(best[0]) <= real(was):
                continue
            line.update({"text": best[0], "box": best[1], "words": best[2], "reread_marked": True})
            n += 1
    return n


_SW = re.compile(r"^[A-Z][A-Z0-9$&]{1}[A-Z]$")


def _edits(a: str, b: str) -> int:
    """Levenshtein distance."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _dot_before_digits(g, box, sx: float, sy: float) -> bool:
    """A decimal point inside a number's box, left of its digits, that OCR left out (".45" read "45"): the
    first blob of ink from the left is small (under a third of the digits' height and width), sits on
    their baseline and stands apart from them. On paper only."""
    import numpy as np

    x, y, w, h = box
    reg = g[max(0, int(y * sy)) : int((y + h) * sy), max(0, int((x - 0.1 * h) * sx)) : int((x + w) * sx)]
    if reg.size == 0 or float(np.median(reg)) < 200:
        return False
    ink = reg < 140
    cols = np.where(ink.any(axis=0))[0]
    rows = np.where(ink.any(axis=1))[0]
    if len(cols) < 4 or len(rows) < 4:
        return False
    top, bot = rows[0], rows[-1]
    dh = bot - top + 1
    # the first run of ink columns from the left
    c0 = cols[0]
    c1 = c0
    while c1 + 1 < ink.shape[1] and ink[:, c1 + 1].any():
        c1 += 1
    blob = ink[:, c0 : c1 + 1]
    br = np.where(blob.any(axis=1))[0]
    bw, bh = c1 - c0 + 1, br[-1] - br[0] + 1
    rest = cols[cols > c1]
    if not len(rest) or rest[0] - c1 < 2:
        return False  # nothing after it, or touching the next glyph
    return bh <= dh / 3.0 and bw <= dh / 3.0 and bot - br[-1] <= 0.15 * dh and bh >= 2


def reread_suspects(
    ocr: dict, image_path, unknown: set, extra: set = frozenset(), known=None, vocab: set = frozenset()
) -> list[dict]:
    """Words OCR most likely misread, read again from the ink with their neighbours at three sizes: a word
    the spell checker doesn't know ("moder", "ner"), a two- or three-digit number before a capitalised word
    or "caliber" (a caliber whose leading dot was lost: "45 ACP"; a point seen in the ink counts as a
    reading), a three-letter pair like "SSW" (S&W), and words a
    book lists as seen misread (`extra`). A reading replaces the word only when two of the three sizes
    agree on it and it is a small change that makes sense: a known word one or two letters away ("her"
    for "ner"), the same number with its leading dot (".45"), or a letter-ampersand-letter pair ("S&W").
    Returns the changes made [{"old", "new", "line"}]."""
    import tempfile
    from pathlib import Path

    import numpy as np
    from PIL import Image

    from . import native

    known = known or (lambda w: known_word(w))

    def core(t):
        return re.sub(r"^[^\w&]+|[^\w&]+$", "", t or "")

    todo = []
    for ln in ocr.get("lines", []):
        ws = ln.get("words") or []
        for k, w in enumerate(ws):
            c = core(w.get("text"))
            if not c or not w.get("box"):
                continue
            nxt = ws[k + 1]["text"] if k + 1 < len(ws) else ""
            if (
                c in unknown
                or c in extra
                or _SW.match(c)
                and c != "S&W"
                and c[0] == "S"
                and c[-1] == "W"
                or re.fullmatch(r"\d{2,3}", c)
                and not w["text"].startswith(".")
                and (re.match(r"[A-Z]", nxt) or nxt.lower().startswith("caliber"))
            ):
                todo.append((ln, k))
    if not todo:
        return []
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    changes = []
    with tempfile.TemporaryDirectory() as td:
        for n, (ln, k) in enumerate(todo):
            ws = ln["words"]
            a, b = max(0, k - 1), min(len(ws), k + 2)
            x0 = ws[a]["box"][0] - 20
            x1 = ws[b - 1]["box"][0] + ws[b - 1]["box"][2] + 20
            y0, y1 = ln["box"][1] - 8, ln["box"][1] + ln["box"][3] + 8
            crop = g[max(0, int(y0 * sy)) : int(y1 * sy), max(0, int(x0 * sx)) : int(x1 * sx)]
            if crop.size == 0:
                continue
            old = ws[k]["text"]
            votes = []
            for sc in (1, 2, 3):
                im = Image.fromarray(crop)
                if sc != 1:
                    im = im.resize((im.width * sc, im.height * sc), Image.LANCZOS)
                cv = Image.new("L", (im.width + 120, im.height + 120), 255)
                cv.paste(im, (60, 60))
                f = Path(td) / f"s{n}_{sc}.png"
                cv.save(f)
                try:
                    got = native.call("ocr", str(f), timeout=60).get("lines", [])
                except Exception:
                    continue
                toks = [t for t in " ".join(x.get("text") or "" for x in got).split() if core(t)]
                # find the word by its neighbours: the token after the one matching the word before it
                want = [core(x["text"]).lower() for x in ws[a:b]]
                pos = k - a
                tok = None
                if len(toks) == len(want):
                    tok = toks[pos]
                elif pos > 0:
                    for i in range(len(toks) - 1):
                        if core(toks[i]).lower() == want[0]:
                            tok = toks[i + 1]
                            break
                elif len(want) > 1:
                    for i in range(1, len(toks)):
                        if core(toks[i]).lower() == want[1]:
                            tok = toks[i - 1]
                            break
                if tok is not None:
                    votes.append(tok)
            c_old = core(old)
            if (
                re.fullmatch(r"\d{2,3}", c_old)
                and not any(t.startswith("." + c_old) for t in votes)
                and _dot_before_digits(g, ws[k]["box"], sx, sy)
            ):
                votes.append("." + c_old)  # the point is there in the ink
            if not votes:
                continue

            def fits(tok) -> bool:
                c_new = core(tok)
                if re.fullmatch(r"\d{2,3}", c_old):
                    return tok.startswith("." + c_old) and c_new == c_old
                if _SW.match(c_old):
                    return bool(re.fullmatch(r"[A-Z]&[A-Z]", c_new)) and c_new[0] == c_old[0] and c_new[-1] == c_old[-1]
                return (
                    c_new.lower() != c_old.lower()
                    and bool(re.fullmatch(r"[A-Za-z][A-Za-z'-]*", c_new))
                    and _edits(c_new.lower(), c_old.lower()) <= 2
                    and all(known(p) or p.lower() in vocab for p in c_new.split("-") if p)
                )

            cands = [t for t in votes if fits(t)]
            if not cands:
                continue
            best = max(set(cands), key=cands.count)
            if re.fullmatch(r"\d{2,3}", c_old) or _SW.match(c_old):
                # a lost dot or ampersand: one size that sees it is evidence (OCR never adds them from nothing
                # here: the other sizes read the same word without it)
                pass
            elif cands.count(best) < 2:
                # one size only: take it if it is the only sensible reading and the book uses that word
                distinct = set(core(t).lower() for t in cands)
                in_book = [t for t in distinct if t in vocab]
                if len(in_book) != 1:
                    continue
                best = next(t for t in cands if core(t).lower() == in_book[0])
            c_new = core(best)
            new = best
            # keep the old word's surrounding marks where the reading lost them
            lead = re.match(r"^[^\w&.]*", old).group(0)
            trail = re.search(r"[^\w&]*$", old).group(0) or re.search(r"[^\w&]*$", best).group(0)
            # (marks the reading has after the word and OCR lost: 'grown-up."' for "grown-upi")
            new = lead + c_new + trail if not re.fullmatch(r"\d{2,3}", c_old) else lead + "." + c_old + trail
            ws[k]["text"] = new
            ln["text"] = " ".join(x["text"] for x in ws)
            changes.append({"old": old, "new": new, "line": ln["text"][:80]})
    return changes


def apply_corrections(ocr: dict, image_path, page: int, corrections: list) -> list[dict]:
    """A book's own corrections for misreads that only a reader of the page could settle (options.
    ocr_corrections), each checked against the page image when it was written down:
    - {"page", "find", "replace"}: words of a line, exactly as OCR read them, replaced word for word (the
      same number of words, so each keeps its box);
    - {"page", "below", "text"}: a line OCR missed under the line `below`: the band of ink under it is read
      again, and the line is added only when that reading is `text`; with "at" ([x, y, w, h], OCR
      coordinates) that box is read instead of the band under `below`'s own columns;
    - {"page", "drop"}: a line of picture text (exactly as read) moved out of the text layer; with "at"
      ([x, y, w, h], OCR coordinates) only a line whose middle lies in that box (two labels that read alike);
    - {"page", "find", "replace": ""}: the words found (junk read from a rule) taken out of their line; a
      line left with no words leaves the text layer like a dropped one;
    - {"page", "keep"}: a line the figure rule moved out (exactly as read; "at" as for "drop") put back in
      the text layer (a caption set close under a photo);
    - {"page", "label"}: a line of picture text (exactly as read) kept, read at the page's end (see mark_labels);
    - {"page", "at", "text"}: a short word OCR missed (a step's number in its ring): the ink inside `at` is
      read again (ink touching the box's edge, a ring round the word, left out) and the word set there with a
      box hugging that ink; a short word already read there (a misread, or a box taking in the ring) is set
      to `text` and the same box instead. Applied only when the new reading is `text`, or when the entry says
      "seen": true (checked on the page image by a reader: Vision often reads a lone figure as nothing).
    Returns what was applied."""
    done = []
    for c in corrections or []:
        if int(c.get("page", -1)) != page:
            continue
        if "drop" in c:
            # picture text checked on the image (a magazine cover's lettering, a portrait's name beside the
            # text): out of the text layer, kept with the page's picture text
            for ln in list(ocr.get("lines", [])):
                if (ln.get("text") or "").strip() == c["drop"].strip() and _middle_in(ln.get("box"), c.get("at")):
                    ocr["lines"].remove(ln)
                    ln["dropped"] = True  # still marks out the page's layout (see pdfbuild)
                    ocr.setdefault("figure_lines", []).append(ln)
                    done.append({"page": page, "old": c["drop"], "new": ""})
                    break
        elif "keep" in c:
            # a line the figure rule took for picture text that is the page's own (a caption set close under
            # a photo, a heading on an image banner): back into the text layer
            for ln in list(ocr.get("figure_lines", [])):
                if (ln.get("text") or "").strip() == c["keep"].strip() and _middle_in(ln.get("box"), c.get("at")):
                    ocr["figure_lines"].remove(ln)
                    ln.pop("in_figure", None)
                    ln["kept"] = True  # reader_text_lines: later picture-text steps leave it
                    ocr.setdefault("lines", []).append(ln)
                    ocr["lines"].sort(key=lambda ln: (ln["box"][1], ln["box"][0]))
                    done.append({"page": page, "old": "", "new": c["keep"], "keep": True})
                    break
            else:
                # still in the text layer here: a later step (figure_text_out's whole-page rule) would take
                # it out, so mark it now (reader_text_lines counts kept lines as the book's text)
                for ln in ocr.get("lines", []):
                    if (ln.get("text") or "").strip() == c["keep"].strip() and _middle_in(ln.get("box"), c.get("at")):
                        ln["kept"] = True
                        done.append({"page": page, "old": "", "new": c["keep"], "keep": True})
                        break
        elif "label" in c:
            for ln in ocr.get("lines", []):
                if (ln.get("text") or "").strip() == c["label"].strip() and not ln.get("label"):
                    ln["label"] = True
                    done.append({"page": page, "old": c["label"], "new": c["label"], "label": True})
                    break
        elif "find" in c and not c["replace"].strip():
            # junk words (a page's rule read as "____") out of their line
            f = c["find"].split()
            for ln in list(ocr.get("lines", [])):
                ws = ln.get("words") or []
                k = next((k for k in range(len(ws) - len(f) + 1) if [w["text"] for w in ws[k : k + len(f)]] == f), None)
                if k is None or not f:
                    continue
                del ws[k : k + len(f)]
                if ws:
                    ln["text"] = " ".join(w["text"] for w in ws)
                    x0 = min(w["box"][0] for w in ws)
                    x1 = max(w["box"][0] + w["box"][2] for w in ws)
                    ln["box"] = [x0, ln["box"][1], x1 - x0, ln["box"][3]]
                    ln.pop("quad", None)
                else:
                    ocr["lines"].remove(ln)
                    ocr.setdefault("figure_lines", []).append({**ln, "text": c["find"], "dropped": True})
                done.append({"page": page, "old": c["find"], "new": ""})
                break
        elif "at" in c and "text" in c:
            got = _word_at(ocr, image_path, c)
            if got:
                done.append({"page": page, **got})
        elif "find" in c:
            f, r = c["find"].split(), c["replace"].split()
            if len(f) != len(r):
                continue
            for ln in ocr.get("lines", []):
                ws = ln.get("words") or []
                for k in range(len(ws) - len(f) + 1):
                    if [w["text"] for w in ws[k : k + len(f)]] == f:
                        for w, t in zip(ws[k : k + len(f)], r, strict=False):
                            w["text"] = t
                        ln["text"] = " ".join(w["text"] for w in ws)
                        done.append({"page": page, "old": c["find"], "new": c["replace"]})
                        break
        elif "below" in c:
            import tempfile

            import numpy as np
            from PIL import Image

            base = next(
                (ln for ln in ocr.get("lines", []) if (ln.get("text") or "").strip() == c["below"].strip()), None
            )
            if not base or any((ln.get("text") or "").strip() == c["text"] for ln in ocr.get("lines", [])):
                continue
            with Image.open(image_path) as im:
                g = np.asarray(im.convert("L"))
            sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
            sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
            x, y, w, h = base["box"]
            r0, r1 = int((y + h) * sy), min(g.shape[0], int((y + 2.2 * h) * sy))
            c0, c1 = max(0, int((x - 0.3 * h) * sx)), int((x + w) * sx)
            if isinstance(c.get("at"), list) and len(c["at"]) == 4:
                # the missed line's own band, when it does not sit under `below`'s columns (a note flush left
                # under a centred heading): read there instead
                ax, ay, aw, ah = c["at"]
                r0, r1 = max(0, int(ay * sy)), min(g.shape[0], int((ay + ah) * sy))
                c0, c1 = max(0, int(ax * sx)), min(g.shape[1], int((ax + aw) * sx))
            band = g[r0:r1, c0:c1]
            rows = np.where((band < 140).any(axis=1))[0]
            if not len(rows):
                continue
            # the first run of inked rows under the line at least a third of a line high (not the line's own
            # descenders reaching into the band)
            inked = (band < 140).any(axis=1)
            runs, st_ = [], None
            for i_, v in enumerate(inked):
                if v and st_ is None:
                    st_ = i_
                elif not v and st_ is not None:
                    runs.append((st_, i_ - 1))
                    st_ = None
            if st_ is not None:
                runs.append((st_, len(inked) - 1))
            runs = [r_ for r_ in runs if (r_[1] - r_[0] + 1) / sy >= 0.33 * h]
            if not runs:
                continue
            a, b = runs[0]
            strip = band[max(0, a - 4) : b + 5]
            cols = np.where((strip < 140).any(axis=0))[0]
            if not len(cols):
                continue
            cut = strip[:, max(0, cols[0] - 8) : cols[-1] + 9]
            with tempfile.TemporaryDirectory() as td:
                got = _read_band(cut, td, "corr")
            # the reading's first line must be the expected text (an i read as l, the usual confusion, allowed)
            text = (got[0][0] if got else "").strip()
            conf = str.maketrans({"l": "i", "I": "i", "1": "i", "|": "i"})
            if text != c["text"] and text.translate(conf) != c["text"].translate(conf):
                continue
            text = c["text"]
            bx = [(c0 + cols[0]) / sx, (r0 + a) / sy, (cols[-1] - cols[0] + 1) / sx, (b - a + 1) / sy]
            ocr["lines"].append(
                {
                    "text": text,
                    "box": bx,
                    "words": [{"text": text, "box": list(bx)}],
                    "confidence": 1.0,
                    "corrected": True,
                }
            )
            ocr["lines"].sort(key=lambda ln: (ln["box"][1], ln["box"][0]))
            done.append({"page": page, "old": "", "new": text})
    return done


def _middle_in(box, at) -> bool:
    """A box's middle inside `at` ([x, y, w, h]); any box when there is no `at`."""
    if not at:
        return True
    if not box:
        return False
    mx, my = box[0] + box[2] / 2, box[1] + box[3] / 2
    return at[0] <= mx <= at[0] + at[2] and at[1] <= my <= at[1] + at[3]


def _inner_ink(cut, thr):
    """Ink of a crop with every stroke that touches the crop's edge left out (the ring round a step's number,
    a rule running through): a mask of the rest."""
    import numpy as np

    ink = cut < thr
    h, w = ink.shape
    seen = np.zeros_like(ink)
    stack = [(y, x) for y in range(h) for x in (0, w - 1) if ink[y, x]] + [
        (y, x) for x in range(w) for y in (0, h - 1) if ink[y, x]
    ]
    for y, x in stack:
        seen[y, x] = True
    while stack:
        y, x = stack.pop()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                yy, xx = y + dy, x + dx
                if 0 <= yy < h and 0 <= xx < w and ink[yy, xx] and not seen[yy, xx]:
                    seen[yy, xx] = True
                    stack.append((yy, xx))
    return ink & ~seen


def _word_at(ocr: dict, image_path, c: dict):
    """The word `c["text"]` set at `c["at"]` (see apply_corrections): {"old", "new", "box", "read"} or None."""
    import numpy as np

    text = str(c["text"]).strip()
    if not text:
        return None
    try:
        with Image.open(image_path) as im:
            g = np.asarray(im.convert("L"))
    except Exception:
        return None
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    x, y, w, h = c["at"]
    c0, r0 = max(0, int(x * sx)), max(0, int(y * sy))
    c1, r1 = min(g.shape[1], int((x + w) * sx)), min(g.shape[0], int((y + h) * sy))
    cut = g[r0:r1, c0:c1]
    if cut.size == 0:
        return None
    thr = min(200, (int(np.percentile(cut, 95)) + int(cut.min())) // 2)
    mask = _inner_ink(cut, thr)
    pts = np.argwhere(mask)
    if len(pts) < 10:
        return None
    (a, b), (a1, b1) = pts.min(0), pts.max(0)
    # read the word alone on white: its own ink, the rest of the crop blanked
    word = np.where(mask, cut, 255).astype(np.uint8)[max(0, a - 6) : a1 + 7, max(0, b - 6) : b1 + 7]
    with tempfile.TemporaryDirectory() as td:
        got = _read_band(word, td, "at")
    read = " ".join(r[0] for r in got).strip()
    conf = str.maketrans({"l": "1", "I": "1", "|": "1", "O": "0", "o": "0"})
    if read != text and read.translate(conf) != text.translate(conf) and not c.get("seen"):
        return None
    bx = [(c0 + b) / sx, (r0 + a) / sy, (b1 - b + 1) / sx, (a1 - a + 1) / sy]
    lines = ocr.setdefault("lines", [])
    # a short word already read there: set to the word, boxed on its ink (not the ring round it)
    old = next(
        (
            ln
            for ln in lines
            if len((ln.get("text") or "").strip()) <= max(2, len(text)) and _middle_in(ln.get("box"), c["at"])
        ),
        None,
    )
    if old is not None:
        before = (old.get("text") or "").strip()
        if before == text and old.get("fixed_box") and old.get("box") == bx:
            return None
        old.update(
            {
                "text": text,
                "box": list(bx),
                "words": [{"text": text, "box": list(bx)}],
                "fixed_box": True,
                "corrected": True,
            }
        )
        old.pop("quad", None)
        old.pop("label", None)
        return {"old": before, "new": text, "box": [round(v, 1) for v in bx], "read": read}
    lines.append(
        {
            "text": text,
            "box": list(bx),
            "words": [{"text": text, "box": list(bx)}],
            "confidence": 1.0,
            "corrected": True,
            "fixed_box": True,
        }
    )
    lines.sort(key=lambda ln: (ln["box"][1], ln["box"][0]))
    return {"old": "", "new": text, "box": [round(v, 1) for v in bx], "read": read}


def mark_labels(ocr: dict) -> int:
    """A picture's labels, read at the page's end where they split no sentence (they stay in the text layer):
    - a name set beside the text ("Case" pointing into a cut-away drawing, on the row of a line of the text):
      a short line (three words at most, under four line heights long) with a line of text on its row at
      least one and a half line heights away and no line stacked just above or below it;
    - a drawing's labels set on a slant ("Lead round nose" over each bullet);
    - a row of names over the photos under the text ("Slide-Mounted Decocker", "Frame-Mounted Safety"): two
      or more on one row, well apart, none with a line of text just under it;
    - the words and numbers around a diagram ("Locking", "7", "Feeding" round a wheel): on a page with
      three or more, each a word (not in capitals: a logo, a contents page's INDEX) or a digit standing
      alone, no line of text just above or below it, in type no larger than the text's.
    A step's number set large beside its caption stays where it is (read before its caption). Returns how
    many lines it marked."""
    lines = [ln for ln in ocr.get("lines", []) if ln.get("box") and (ln.get("text") or "").strip()]
    if len(lines) < 3:
        return 0
    hs = sorted(ln["box"][3] for ln in lines)
    lh = hs[len(hs) // 2]
    H = float(ocr.get("height") or 0)
    n = 0
    import math

    name = re.compile(r"[A-Z][A-Za-z'’-]+(?: \(?[A-Za-z'’-]+\)?){0,2}")

    def near(ln, o, above=True, below=True) -> bool:
        x, y, w, h = ln["box"]
        if not (o["box"][0] < x + w + 0.5 * lh and o["box"][0] + o["box"][2] > x - 0.5 * lh):
            return False
        return (below and -0.5 * lh <= o["box"][1] - (y + h) <= 1.5 * lh) or (
            above and -0.5 * lh <= y - (o["box"][1] + o["box"][3]) <= 1.5 * lh
        )

    # a drawing's labels set on a slant ("Lead round nose" over each bullet)
    for ln in lines:
        t = (ln.get("text") or "").strip()
        q = ln.get("quad")
        if q and len(q) == 8 and len(t.split()) <= 4 and abs(q[4] - q[6]) > 1e-6:
            ang = abs(math.degrees(math.atan2(q[5] - q[7], q[4] - q[6])))
            if 15 <= ang <= 165:
                ln["label"] = True
                n += 1
    free = [ln for ln in lines if not ln.get("label")]
    for ln in free:
        x, y, w, h = ln["box"]
        t = (ln.get("text") or "").strip()
        # a name for a part: capitalised words, no sentence's end, no number
        # (not the running head's logo, in the page's top or bottom tenth)
        if len(t.split()) > 3 or w >= 4 * lh or not name.fullmatch(t) or (H and not 0.1 * H < y < 0.9 * H):
            continue
        # (a line of text: not a letter set huge as a picture)
        row = [
            o
            for o in lines
            if o is not ln
            and min(y + h, o["box"][1] + o["box"][3]) - max(y, o["box"][1]) >= 0.5 * min(h, o["box"][3])
            and (o["box"][0] - (x + w) >= 1.5 * lh or x - (o["box"][0] + o["box"][2]) >= 1.5 * lh)
            and o["box"][2] >= 4 * lh
            and o["box"][3] <= 1.5 * lh
        ]
        stacked = [o for o in lines if o is not ln and near(ln, o)]
        if row and not stacked:
            ln["label"] = True
            n += 1
    # a row of names over the photos: each a name, two or more level and well apart, nothing just under them
    free = [ln for ln in lines if not ln.get("label")]
    cand = [
        ln
        for ln in free
        if len((ln.get("text") or "").split()) <= 3
        and name.fullmatch((ln.get("text") or "").strip())
        and ln["box"][3] <= 1.3 * lh
        and (not H or 0.1 * H < ln["box"][1] < 0.9 * H)
        and not any(near(ln, o, above=False) for o in lines if o is not ln)
    ]
    for ln in cand:
        x, y, w, h = ln["box"]
        mates = [
            o
            for o in cand
            if o is not ln
            and abs((o["box"][1] + o["box"][3] / 2) - (y + h / 2)) <= 0.5 * lh
            and (o["box"][0] - (x + w) >= 1.5 * lh or x - (o["box"][0] + o["box"][2]) >= 1.5 * lh)
        ]
        if mates:
            ln["label"] = True
            n += 1
    # the words and numbers round a diagram
    # (two of them stacked, a number over its word, still stand alone: only a line of text near counts)
    free = [ln for ln in lines if not ln.get("label")]
    words = [
        ln
        for ln in free
        if (
            re.fullmatch(r"[1-9]", (ln.get("text") or "").strip())
            or (
                len((ln.get("text") or "").split()) == 1
                and name.fullmatch((ln.get("text") or "").strip().rstrip(","))
                and not (ln.get("text") or "").strip().isupper()
            )
        )
        and ln["box"][3] <= 1.3 * lh
        and (not H or 0.1 * H < ln["box"][1] < 0.9 * H)
    ]
    lone = [
        ln
        for ln in words
        if not any(near(ln, o) for o in lines if o is not ln and not o.get("label") and not any(o is m for m in words))
    ]
    if len(lone) >= 3:
        for ln in lone:
            ln["label"] = True
            n += 1
    return n


def drop_rule_dots(ocr: dict, image_path) -> int:
    """Dots of a printed upright rule (a dotted line between columns or beside a caption) that OCR read as
    a bullet at the start of the lines beside it ("\u2022 the non-firing hand"): marks one above another
    at one x where the image has dots all the way down between them (no blank run as tall as half a line,
    as a list's bullets have between items; a single mark needs the dots to run on a line and a half
    above or below it) leave the text. Returns how many."""
    import numpy as np
    from PIL import Image

    dot = re.compile(r"^[\u2022\u00b7\u2219\u25cf.]$")
    lines = [
        ln
        for ln in ocr.get("lines", [])
        if ln.get("box")
        and len(ln.get("words") or []) >= 2
        and dot.match((ln["words"][0].get("text") or "").strip())
        and ln["words"][0].get("box")
    ]
    if len(lines) < 2:
        return 0
    hs = sorted(ln["box"][3] for ln in ocr.get("lines", []) if ln.get("box"))
    med = hs[len(hs) // 2]
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])

    def cx(ln):
        return ln["words"][0]["box"][0] + ln["words"][0]["box"][2] / 2.0

    n = 0
    done: set = set()
    groups = []
    for ln in sorted(lines, key=cx):
        if id(ln) in done:
            continue
        col = sorted(
            [m for m in lines if abs(cx(m) - cx(ln)) <= 0.3 * med and id(m) not in done], key=lambda m: m["box"][1]
        )
        for m in col:
            done.add(id(m))
        # a rule broken off (two sidebars one above the other) is two rules: split where marks are far apart
        run = [col[0]]
        for m in col[1:]:
            if m["box"][1] - (run[-1]["box"][1] + run[-1]["box"][3]) > 3 * med:
                groups.append(run)
                run = []
            run.append(m)
        groups.append(run)
    for grp in groups:
        x = float(np.median([cx(m) for m in grp]))
        y0 = min(m["box"][1] for m in grp)
        y1 = max(m["box"][1] + m["box"][3] for m in grp)
        a, b = max(0, int((x - 0.15 * med) * sx)), min(g.shape[1], int((x + 0.15 * med) * sx) + 1)

        def dotted(t0, t1) -> bool:
            win = g[max(0, int(t0 * sy)) : int(t1 * sy), a:b]
            if not win.size or float(np.median(win)) < 200:
                return False  # not on paper (a slide, a photograph)
            band = (win < 160).any(axis=1)
            if band.mean() > 0.75:
                return False  # a solid line or a letter's stroke, not dots
            run = longest = 0
            for v in band:
                run = 0 if v else run + 1
                longest = max(longest, run)
            return bool(band.any()) and longest / sy < 0.5 * med  # blank paper between: a list's bullets

        # one mark alone: the rule must run on above or below it for a line and a half
        spans = [(y0, y1)] if len(grp) >= 2 else [(y0 - 1.5 * med, y1), (y0, y1 + 1.5 * med)]
        if not any(dotted(t0, t1) for t0, t1 in spans):
            continue
        # the rule stays known to the page's layout (its dots no longer mark the gutter in the text)
        ocr.setdefault("rules", []).append({"x": round(x, 1), "y0": round(y0, 1), "y1": round(y1, 1)})
        for m in grp:
            m["words"] = m["words"][1:]
            m["text"] = " ".join(w["text"] for w in m["words"])
            x0 = min(w["box"][0] for w in m["words"])
            x1 = max(w["box"][0] + w["box"][2] for w in m["words"])
            m["box"] = [x0, m["box"][1], x1 - x0, m["box"][3]]
            m["rule_dot_dropped"] = True
            n += 1
    return n


def reread_clipped_starts(ocr: dict, image_path) -> int:
    """A line whose first letters OCR left off ("inted so that" for "pointed so that", "eep in mind"): Vision
    sometimes places a line on a coarse grid that starts a letter or two inside the line, and reads only
    what its box holds. Ink that runs on from the first word's left edge with no space between (letters
    a letter-gap apart, at least half a letter wide) and that no other line covers is read again, with
    the word; the reading is kept only when its first word is a known word ending in the old one
    ("pointed" for "inted"), so a separate word or mark before the line is never glued on. Returns the
    number of lines changed."""
    import tempfile

    import numpy as np
    from PIL import Image

    lines = [ln for ln in ocr.get("lines", []) if ln.get("box") and ln.get("words") and ln["box"][3] > 0]
    if len(lines) < 3:
        return 0
    hs = sorted(ln["box"][3] for ln in lines)
    med = hs[len(hs) // 2]

    def core(t):
        return re.sub(r"^[^A-Za-z]+|[^A-Za-z]+$", "", t or "")

    cand = []
    for ln in lines:
        first = ln["words"][0]
        if not re.match(r"^[A-Za-z]", first.get("text") or "") or not first.get("box"):
            continue
        cand.append(ln)
    if not cand:
        return 0
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    n = 0
    with tempfile.TemporaryDirectory() as td:
        for k, ln in enumerate(cand):
            x, y, w, h = ln["box"]
            hm = min(h, med)  # a coarse box is taller than its letters
            first = ln["words"][0]
            fx = first["box"][0]
            # the letters' middle rows (x-height), where neighbouring lines' ascenders and descenders aren't
            cy = y + h / 2.0
            r0, r1 = int((cy - 0.2 * hm) * sy), int((cy + 0.2 * hm) * sy)
            c0, c1 = max(0, int((fx - 2.5 * hm) * sx)), int(fx * sx)
            if r1 - r0 < 3 or c1 - c0 < 4:
                continue
            others = [
                o
                for o in ocr.get("lines", []) + ocr.get("figure_lines", [])
                if o is not ln
                and o.get("box")
                and o["box"][0] < fx
                and o["box"][0] + o["box"][2] > fx - 2.5 * hm
                and o["box"][1] < cy < o["box"][1] + o["box"][3]
            ]
            ink = (g[r0:r1, c0:c1] < 140).any(axis=0)
            for o in others:
                a = max(0, int(o["box"][0] * sx) - c0)
                b = min(len(ink), int((o["box"][0] + o["box"][2]) * sx) - c0 + 1)
                ink[a:b] = False
            gap_max = 0.2 * hm * sx
            c, blank, start = len(ink) - 1, 0, None
            while c >= 0 and blank <= gap_max:
                if ink[c]:
                    start, blank = c, 0
                else:
                    blank += 1
                c -= 1
            # a word that isn't one ("mportance") may have lost a single thin letter; a real word ("corporate"
            # of "incorporate") needs a little more ink before it to be worth reading again
            fw = core(first["text"])
            least = 0.08 if not known_word(fw) else 0.1
            if start is None or (len(ink) - start) / sx < least * hm:
                continue
            # the ink must touch the word: its nearest column within a letter gap of the word's edge
            near = np.nonzero(ink)[0]
            if not len(near) or (len(ink) - 1 - near[-1]) > gap_max:
                continue
            ix = (c0 + start) / sx
            # on paper: a word half under a picture, or a picture's own lettering, is not a clipped line
            pa, pb = max(0, int((ix - 0.6 * hm) * sx)), max(0, int(ix * sx) - 1)
            ra, rb = max(0, int((cy - 0.5 * hm) * sy)), min(g.shape[0], int((cy + 0.5 * hm) * sy))
            if (
                pb - pa < 3
                or float(np.median(g[ra:rb, pa:pb])) < 200
                or float(np.percentile(g[ra:rb, pa:pb], 10)) < 170
            ):
                continue
            # with the next words too: a word alone is read worse than in its line
            ws3 = ln["words"][:3]
            end = max(wd["box"][0] + wd["box"][2] for wd in ws3 if wd.get("box")) + 0.3 * hm
            rr0, rr1 = max(0, int((cy - 0.65 * hm) * sy)), min(g.shape[0], int((cy + 0.65 * hm) * sy))
            cc0, cc1 = max(0, int((ix - 0.4 * hm) * sx)), min(g.shape[1], int(end * sx))
            got = _read_band(g[rr0:rr1, cc0:cc1], td, f"c{k}")
            if not got:
                continue
            mid = (cy * sy) - rr0
            text, _box, _words = min(got, key=lambda r: abs(r[1][1] + r[1][3] / 2.0 - mid))
            tok = (text or "").split()
            old = core(first["text"])

            def known(t):
                return all(known_word(p_) for p_ in t.split("-") if p_) and bool(t.strip("-"))

            # the old first word, whole or as the end of a longer word: the reading's first word, or its
            # second after one word OCR left off whole
            j = next((j for j, t in enumerate(tok[:2]) if old and core(t).lower().endswith(old.lower())), None)
            if j is None:
                # the first letter half outside the box and misread ("lake" for "Take", "lou" for "You"):
                # the reading has the same word but for its first letter, and that word is a real one
                t0 = core(tok[0]) if tok else ""
                if (
                    old
                    and len(t0) == len(old) >= 2
                    and t0[1:].lower() == old[1:].lower()
                    and t0[0] != old[0]
                    and t0.isalpha()
                    and known(t0)
                    and first["text"].startswith(old[0])
                    and not old.isupper()  # an acronym or a logo's letters: leave them
                    and (not known_word(old) or (old[0].islower() and t0[0].isupper()))
                ):
                    fb = first["box"]
                    first["text"] = t0[0] + first["text"][1:]
                    first["box"] = [min(ix, fb[0]), fb[1], fb[0] + fb[2] - min(ix, fb[0]), fb[3]]
                    ln["text"] = t0[0] + (ln.get("text") or "")[1:]
                    ln["box"] = [min(x, ix), y, x + w - min(x, ix), h]
                    ln["start_reread"] = t0[0] + "/" + old[0]
                    n += 1
                continue
            new = core(tok[j])
            prefix = new[: len(new) - len(old)]
            # words the reading has before it (a whole word left off: "as" of "as the trigger")
            before = [core(t) for t in tok[:j]]
            if any(not b or not b.isalpha() or b.isupper() or not known_word(b) for b in before):
                continue
            if prefix and (not prefix.isalpha() or len(prefix) > 4 or not known(new)):
                continue
            if not prefix and not before:
                continue
            lost = " ".join(before)
            # keep the old word's own casing and marks; only the lost letters (and words) are added
            if re.match(r"^[^A-Za-z]+", first["text"]):
                continue  # a mark before the letters: not a clipped start
            fb = first["box"]
            if lost:
                # the lost words take the ink before the word's own (split at the reading's proportions)
                share = len(lost) / float(len(lost) + 1 + len(prefix) + len(old))
                cut = ix + share * (fb[0] + fb[2] - ix)
                ln["words"].insert(0, {"text": lost, "box": [ix, fb[1], max(1.0, cut - ix - 0.15 * hm), fb[3]]})
                first["box"] = [cut, fb[1], fb[0] + fb[2] - cut, fb[3]]
            else:
                first["box"] = [ix, fb[1], fb[0] + fb[2] - ix, fb[3]]
            first["text"] = prefix + first["text"]
            ln["text"] = (lost + " " if lost else "") + prefix + (ln.get("text") or "")
            ln["box"] = [min(x, ix), y, x + w - min(x, ix), h]
            q = ln.get("quad")
            if q and len(q) == 8:
                q[0] = min(q[0], ix)
                q[6] = min(q[6], ix)
            prefix = (lost + " " if lost else "") + prefix
            ln["start_reread"] = prefix
            n += 1
    return n


def drop_reread_duplicates(ocr: dict) -> int:
    """One printed line read twice and both kept: OCR's own reading and our re-read of a tall merged
    line (`split_from_merged_line`), one of them garbled or partial. When the two sit on the same line:
    - one covers only part of the other and reads as that part ("We had kept the Mill for six
      years" under "would not sell it that spring. We had kept the Mill for six years"): the partial one goes;
    - both span the line and read alike ("• 1 rarden is so fuli wth red clvor" over "arden is so
      full with red clover"): the one with fewer dictionary words
      goes (ours on a tie).
    Different lines that merely overlap (a tall re-read reaching into the next line) are left alone.
    Returns the number dropped."""
    from difflib import SequenceMatcher

    vocab = dictionary()

    def words_ok(t):
        w = re.findall(r"[A-Za-z]+", t or "")
        return sum(1 for x in w if x.lower() in vocab) / max(1, len(w))

    lines = [ln for ln in ocr.get("lines", []) if ln.get("box")]
    drop = set()
    for a in lines:
        if not a.get("split_from_merged_line"):
            continue
        for b in lines:
            if b is a or b.get("split_from_merged_line") or id(a) in drop or id(b) in drop:
                continue
            (_, ay, aw, ah), (_, by, bw, bh) = a["box"], b["box"]
            if min(ay + ah, by + bh) - max(ay, by) < 0.5 * min(ah, bh):
                continue
            narrow, wide = (a, b) if aw <= bw else (b, a)
            nx, _, nw, _ = narrow["box"]
            wx, _, ww, _ = wide["box"]
            if min(nx + nw, wx + ww) - max(nx, wx) < 0.85 * nw:
                continue
            if nw < 0.9 * ww:
                # (only a part that lies inside the whole line: one that runs past its end holds words the
                # whole line lacks, "she set her basket on the" beyond "...she set her basket on")
                if nx + nw <= wx + ww + 0.5 * narrow["box"][3] and _same_line(narrow, wide):
                    drop.add(id(narrow))
            elif SequenceMatcher(None, (a.get("text") or "").lower(), (b.get("text") or "").lower()).ratio() >= 0.4:
                drop.add(id(a) if words_ok(a.get("text")) <= words_ok(b.get("text")) else id(b))
    if drop:
        ocr["lines"] = [ln for ln in ocr["lines"] if id(ln) not in drop]
    return len(drop)


def _same_line(a: dict, b: dict) -> bool:
    """Line a is a second reading of line b: in the same place, b spanning nearly all of a, and reading
    nearly the same. (A b that holds only the end of the printed line, OCR having read its start as part
    of a merged line, doesn't count: a holds words b lacks.)"""
    from difflib import SequenceMatcher

    ax, ay, aw, ah = a["box"]
    bx, by, bw, bh = b["box"]
    v = min(ay + ah, by + bh) - max(ay, by)
    h = min(ax + aw, bx + bw) - max(ax, bx)
    if v < 0.5 * min(ah, bh) or h < 0.85 * aw:
        return False
    ta, tb = (a.get("text") or "").lower(), (b.get("text") or "").lower()
    if SequenceMatcher(None, ta, tb).ratio() >= 0.75:
        return True
    # a reading of part of b's line ("I had lived in Rorna for nine years..." under the whole "could stay
    # for one more week. I had lived in Lorna for nine years..."): the stretch of b's text under a
    if bw <= 0 or aw >= 0.9 * bw:
        return False
    s, e = max(0.0, (ax - bx) / bw), min(1.0, (ax + aw - bx) / bw)
    i0, i1 = int(s * len(tb)), int(round(e * len(tb)))
    slack = max(3, len(ta) // 8)
    seg = tb[max(0, i0 - slack) : i1 + slack]
    m = SequenceMatcher(None, ta, seg)
    return sum(blk.size for blk in m.get_matching_blocks()) >= 0.8 * len(ta)


_SYMBOLS = set("=\u2260+\u2212-\u00d7\u00f7<>\u2264\u2265\u2192\u2190\u2194/:")


def _symbol_shape(crop) -> str:
    """'=' or '\u2260' from the mark's shape (Vision reads \u2260 as \u2021), else ''."""
    import numpy as np

    m = crop < 140
    if not m.any():
        return ""
    rr, cc = np.where(m.any(axis=1))[0], np.where(m.any(axis=0))[0]
    m = m[rr[0] : rr[-1] + 1, cc[0] : cc[-1] + 1]
    h, w = m.shape
    long_rows = m.sum(axis=1) >= 0.6 * w
    bars, st = [], None
    for i, v in enumerate(long_rows):
        if v and st is None:
            st = i
        elif not v and st is not None:
            bars.append((st, i))
            st = None
    if st is not None:
        bars.append((st, h))
    if len(bars) != 2:
        return ""
    between = m[bars[0][1] : bars[1][0]]
    above, below = m[: bars[0][0]], m[bars[1][1] :]
    if between.size and between.any(axis=1).all() and (above.any() or below.any()):
        return "\u2260"  # a slash through both strokes
    if not above.any() and not below.any() and (not between.size or not between.any()):
        return "="
    return ""


def _read_symbol(crop, td, tag) -> str:
    """One short mark between blanks: '=' or '\u2260' by shape, else OCR on a white margin, kept only
    when it is a known symbol."""
    from pathlib import Path

    from PIL import Image

    from . import native

    sh = _symbol_shape(crop)
    if sh:
        return sh
    im = Image.fromarray(crop)
    im = im.resize((max(1, im.width * 3), max(1, im.height * 3)), Image.LANCZOS)
    cv = Image.new("L", (im.width + 120, im.height + 120), 255)
    cv.paste(im, (60, 60))
    f = Path(td) / f"{tag}.png"
    cv.save(f)
    try:
        got = native.call("ocr", str(f), timeout=60).get("lines", [])
    except Exception:
        return ""
    t = " ".join((ln.get("text") or "").strip() for ln in got).strip()
    return t if t in _SYMBOLS else ""


def _bars(mask, min_len: int, max_thick: int) -> list[tuple[int, int, int, int]]:
    """Thin horizontal bars in a boolean mask: (x0, x1, y0, y1) of each run of columns whose ink is a
    stroke no thicker than max_thick and that runs at least min_len columns."""
    import numpy as np

    if not mask.any():
        return []
    rows_any = mask.any(axis=0).copy()
    # underscores set side by side leave hairline gaps between glyphs: one bar
    gap = max(2, min_len // 8)
    xs = np.where(rows_any)[0]
    for a, b in zip(xs, xs[1:], strict=False):
        if 1 < b - a <= gap:
            rows_any[a:b] = True
    out, x = [], 0
    W = mask.shape[1]
    while x < W:
        if not rows_any[x]:
            x += 1
            continue
        x0 = x
        while x < W and rows_any[x]:
            x += 1
        seg = mask[:, x0:x]
        # the rows the bar runs along (a letter touching one end, like an italic f's tail, doesn't count)
        rr = np.where(seg.sum(axis=1) >= 0.5 * (x - x0))[0]
        cols = seg.sum(axis=0)
        thick = np.median(cols[cols > 0]) if (cols > 0).any() else 0
        flat = len(rr) > 0 and (rr[-1] - rr[0] + 1) <= 2 * max_thick  # a level stroke, not a diagonal line
        if x - x0 >= min_len and thick <= max_thick and flat:
            out.append((x0, x, int(rr[0]), int(rr[-1]) + 1))
    return out


def _trim_left_fragment(words, px0, med, rebuild) -> None:
    """The word just left of a placed blank that OCR glued the blank's first stroke onto ("is_."): back to
    its letters."""
    left = [(ln, w) for ln, w in words if -0.3 * med <= px0 - (w["box"][0] + w["box"][2]) <= 0.4 * med]
    for ln, w in left:
        mm = re.match(r"^(.*[A-Za-z0-9])_+[^\w]*$", w.get("text") or "")
        if mm:
            w["text"] = mm.group(1)
            rebuild(ln)


def attach_blanks(ocr: dict, image_path) -> int:
    """Fill-in blanks ("It is OK to ________", "If ______ happens", "is__________,") that OCR left out or
    read as one underscore: thin bars on a line's baseline that no word with letters stands over become
    underscores in their place in the line. A line of blanks and tick marks with no letters (a rating
    scale "_/______/_____/__") becomes a line of its own. A single long rule (a table border, a separator)
    and an underline under words are left alone. Returns the number of blanks added."""
    import numpy as np
    from PIL import Image

    if ocr.get("picture_page"):
        return 0
    lines = [ln for ln in ocr.get("lines", []) if ln.get("box")]
    if len(lines) < 3:
        return 0
    hs = sorted(ln["box"][3] for ln in lines)
    med = hs[len(hs) // 2]
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    ink = g < 140
    col0 = min(ln["box"][0] for ln in lines) - 0.5 * med
    col1 = max(ln["box"][0] + ln["box"][2] for ln in lines) + 0.5 * med
    c0, c1 = max(0, int(col0 * sx)), min(g.shape[1], int(col1 * sx))

    def lettered(t):
        return bool(re.search(r"[A-Za-z0-9]", re.sub(r"_+", "", t or "")))

    added = 0

    def rebuild(line):
        ws = sorted(line["words"], key=lambda w: w["box"][0])
        line["words"] = ws
        line["text"] = " ".join(w["text"] for w in ws)
        x0 = min(w["box"][0] for w in ws)
        x1 = max(w["box"][0] + w["box"][2] for w in ws)
        line["box"] = [
            min(line["box"][0], x0),
            line["box"][1],
            max(line["box"][0] + line["box"][2], x1) - min(line["box"][0], x0),
            line["box"][3],
        ]

    # rows of text: lines that share a baseline
    rows = []
    for ln in sorted(lines, key=lambda ln: ln["box"][1]):
        for r in rows:
            a = r[0]["box"]
            if min(a[1] + a[3], ln["box"][1] + ln["box"][3]) - max(a[1], ln["box"][1]) > 0.5 * min(a[3], ln["box"][3]):
                r.append(ln)
                break
        else:
            rows.append([ln])
    covered = np.zeros(g.shape, dtype=bool)
    for ln in ocr.get("lines", []) + ocr.get("figure_lines", []):
        if not ln.get("box"):
            continue
        for w in ln.get("words") or [{"text": ln.get("text", ""), "box": ln["box"]}]:
            if lettered(w.get("text")):
                x, y, ww, hh = w["box"]
                covered[
                    max(0, int(y * sy)) : int((y + hh) * sy), max(0, int((x - 2) * sx)) : int((x + ww + 2) * sx)
                ] = True
    for row in rows:
        if not all(ln.get("words") for ln in row):
            continue
        top = min(ln["box"][1] for ln in row)
        h = max(ln["box"][1] + ln["box"][3] for ln in row) - top
        if h > 1.6 * med or sorted(ln["box"][3] for ln in row)[len(row) // 2] > 1.3 * med:
            continue  # a display heading (a chapter opener's rule)
        base = [ln.get("baseline") for ln in row if ln.get("baseline") is not None]
        bl = (sum(base) / len(base)) if base else top + 0.75 * h
        # from a dash's height down to a write-in line drawn a little under the baseline
        z0, z1 = int((bl - 0.35 * med) * sy), int((bl + 0.5 * med) * sy)
        m = ink[z0:z1, c0:c1] & ~covered[z0:z1, c0:c1]
        pieces = _bars(m, int(0.9 * med * sx), max(2, int(0.18 * med * sy)))
        for x0, x1, y0, y1 in pieces:
            if (z0 + (y0 + y1) / 2) / sy < bl - 0.1 * med:
                continue  # above the baseline: a dash, not a blank
            # a blank is drawn on the paper; an edge of a shaded panel or tab is not a blank
            ya, yb = z0 + y0, z0 + y1
            pad = max(2, int(0.25 * med * sy))
            around = np.concatenate(
                [
                    g[max(0, ya - pad) : ya - 1, c0 + x0 : c0 + x1].ravel(),
                    g[yb + 1 : yb + pad, c0 + x0 : c0 + x1].ravel(),
                ]
            )
            if around.size and (around > 200).mean() < 0.85:
                continue
            px0, px1 = (c0 + x0) / sx, (c0 + x1) / sx
            # in running text only: a row of at least three words, one of them right beside the blank
            # (a diagram's arrow next to a one- or two-word label is not a blank)
            rw = [w for ln in row for w in ln["words"] if lettered(w.get("text"))]
            if len(rw) < 3 or not any(
                -0.3 * med <= px0 - (w["box"][0] + w["box"][2]) <= 1.0 * med
                or -0.3 * med <= w["box"][0] - px1 <= 1.0 * med
                for w in rw
            ):
                continue
            if any(
                re.fullmatch(r"[^\w_]+", w.get("text") or "")
                and (abs(px0 - (w["box"][0] + w["box"][2])) <= 0.15 * med or abs(w["box"][0] - px1) <= 0.15 * med)
                for ln in row
                for w in ln["words"]
            ):
                continue  # part of a symbol drawn with a dash ("—|")
            k = max(2, int(round((px1 - px0) / (0.5 * med))))
            box = [px0, bl - 0.75 * med, px1 - px0, 0.95 * med]
            words = [(ln, w) for ln in row for w in ln["words"]]
            over = [
                (ln, w)
                for ln, w in words
                if min(px1, w["box"][0] + w["box"][2]) - max(px0, w["box"][0]) > 0.3 * min(w["box"][2], px1 - px0)
            ]
            if over and not all("_" in w["text"] for _, w in over if not lettered(w["text"])):
                continue  # a dash or symbol OCR read as such ("—|")
            if over and all(not lettered(w["text"]) for _, w in over):
                # a blank OCR read short ("_"): the first such word becomes the whole blank
                ln, w = over[0]
                tail = re.sub(r"^[_\s]+", "", w["text"])
                w["text"] = "_" * k + tail
                w["box"] = [
                    min(px0, w["box"][0]),
                    w["box"][1],
                    max(px1, w["box"][0] + w["box"][2]) - min(px0, w["box"][0]),
                    w["box"][3],
                ]
                for l2, w2 in over[1:]:
                    l2["words"].remove(w2)
                rebuild(ln)
                _trim_left_fragment(words, px0, med, rebuild)
                added += 1
                continue
            if over:
                continue
            # a word that ends in a short blank right before this one ("is_.") takes the rest of it
            left = [(ln, w) for ln, w in words if 0 <= px0 - (w["box"][0] + w["box"][2]) <= 0.4 * med]
            if left:
                ln, w = max(left, key=lambda lw: lw[1]["box"][0])
                mm = re.match(r"^(.*?)_+([^\w]*)$", w["text"])
                if mm and mm.group(1):
                    w["text"] = mm.group(1) + "_" * k + mm.group(2)
                    w["box"] = [w["box"][0], w["box"][1], px1 - w["box"][0], w["box"][3]]
                    rebuild(ln)
                    added += 1
                    continue
            # otherwise a new word in the line it sits in (or beside)
            ln = min(
                row,
                key=lambda ln: (
                    0
                    if ln["box"][0] <= px0 <= ln["box"][0] + ln["box"][2]
                    else min(abs(px0 - (ln["box"][0] + ln["box"][2])), abs(ln["box"][0] - px1))
                ),
            )
            ln["words"].append({"text": "_" * k, "box": box})
            rebuild(ln)
            _trim_left_fragment(words, px0, med, rebuild)
            added += 1
    # a rating scale: three or more blanks in a row with tick marks between, and no letters
    occupied = np.zeros(g.shape[0], dtype=bool)
    for ln in ocr.get("lines", []) + ocr.get("figure_lines", []):
        if ln.get("box"):
            occupied[
                max(0, int((ln["box"][1] - 0.2 * med) * sy)) : int((ln["box"][1] + ln["box"][3] + 0.2 * med) * sy)
            ] = True
    free = ink[:, c0:c1] & ~occupied[:, None]
    rr = np.where(free.any(axis=1))[0]
    bands, st, pv = [], None, None
    for r in rr:
        if st is None:
            st = pv = r
        elif r - pv > 2:
            bands.append((st, pv + 1))
            st = r
        pv = r
    if st is not None:
        bands.append((st, pv + 1))
    for b0, b1 in bands:
        if (b1 - b0) > 1.2 * med * sy:
            continue
        lo = max(b0, b1 - max(3, int(0.2 * med * sy)))
        bars = _bars(free[lo:b1], int(0.4 * med * sx), max(2, int(0.18 * med * sy)))
        if len(bars) < 2:
            continue
        gaps = [bars[i + 1][0] - bars[i][1] for i in range(len(bars) - 1)]
        if max(gaps) > (0.8 if len(bars) >= 4 else 2.5) * med * sx:
            continue
        seps = None
        if len(bars) < 4:
            # two or three blanks with a symbol between them ("____ \u2260 ____"): read each symbol; an
            # ornament (no symbol between, or letters) is left alone
            import tempfile

            seps = []
            with tempfile.TemporaryDirectory() as td:
                for i in range(len(bars) - 1):
                    ga, gb = c0 + bars[i][1] + 2, c0 + bars[i + 1][0] - 2
                    ya = max(0, b0 - int(1.0 * med * sy))  # a symbol stands higher than the blanks
                    crop = g[ya : b1 + 2, ga:gb]
                    if crop.size == 0 or not (crop < 140).any():
                        seps = None
                        break
                    t = _read_symbol(crop, td, f"g{b0}_{i}")
                    if not t or len(t) > 3 or re.search(r"[A-Za-z0-9]", t):
                        seps = None
                        break
                    seps.append(t)
            if not seps:
                continue
        # among running text (a scale in a paragraph's flow), not inside a diagram
        if not any(
            len(re.findall(r"[A-Za-z]{2,}", ln.get("text") or "")) >= 5
            and abs((ln["box"][1] + ln["box"][3] / 2) - (b1 / sy)) <= 4 * med
            for ln in lines
        ):
            continue
        words = []
        for i, (x0, x1, _, _) in enumerate(bars):
            t = "_" * max(2, int(round((x1 - x0) / sx / (0.5 * med))))
            last = i == len(bars) - 1
            words.append(
                {
                    "text": t + ("" if last or seps else "/"),
                    "box": [(c0 + x0) / sx, b1 / sy - 0.8 * med, (x1 - x0) / sx, 0.95 * med],
                }
            )
            if seps and not last:
                words.append(
                    {
                        "text": f" {seps[i]} ",
                        "box": [(c0 + x1) / sx, b1 / sy - 0.8 * med, (bars[i + 1][0] - x1) / sx, 0.95 * med],
                    }
                )
        text = "".join(w["text"] for w in words)
        x0 = words[0]["box"][0]
        x1 = words[-1]["box"][0] + words[-1]["box"][2]
        ocr["lines"].append(
            {
                "text": text,
                "box": [x0, b1 / sy - 0.8 * med, x1 - x0, 0.95 * med],
                "words": [{"text": text, "box": [x0, b1 / sy - 0.8 * med, x1 - x0, 0.95 * med]}],
                "confidence": 0.5,
                "blank_scale": True,
            }
        )
        added += 1
    if added:
        ocr["lines"].sort(key=lambda ln: ((ln.get("box") or [0, 0])[1], (ln.get("box") or [0])[0]))
    return added


def book_labels(ocrs: list[dict]) -> set[str]:
    """One-word lines a book repeats (speaker labels "Kay:", "la:" in its dialogues): letters only,
    lower case, seen as a line of their own on at least three lines across the book."""
    from collections import Counter

    c = Counter()
    for o in ocrs:
        for ln in o.get("lines", []):
            t = (ln.get("text") or "").strip()
            if t and " " not in t:
                k = re.sub(r"\W", "", t.lower())
                if len(k) >= 2:
                    c[k] += 1
    return {k for k, n in c.items() if n >= 3}


def read_arrow_formula(band, td, tag):
    """A displayed chain of single letters joined by arrows ("A \u2190 B \u2192 C"), which OCR reads as
    "A< B< C>" or not at all. The arrows are found by shape (marks about half a letter tall, centred on
    the letters; the head is the end with more ink), the letters are read with the arrows whited out, and
    a letter glued to trailing punctuation is cut at its narrowest column. Returns what _read_band returns,
    or [] when the band isn't such a chain."""
    import numpy as np

    ink = band < 140
    rows = np.where(ink.any(axis=1))[0]
    if len(rows) < 4:
        return []
    cols = ink.any(axis=0)
    segs, x, W = [], 0, len(cols)
    while x < W:
        if cols[x]:
            s0 = x
            while x < W and cols[x]:
                x += 1
            segs.append([s0, x])
        else:
            x += 1
    info = []
    for s0, s1 in segs:
        ys = np.where(ink[:, s0:s1].any(axis=1))[0]
        info.append((s0, s1, int(ys[0]), int(ys[-1]) + 1))
    tall = sorted(b - a for _, _, a, b in info)
    letter_h = tall[int(0.75 * (len(tall) - 1))]
    kinds = []
    for s0, s1, a, b in info:
        h, w = b - a, s1 - s0
        mid = (a + b) / 2.0
        if h <= 0.65 * letter_h and w >= 0.4 * letter_h and abs(mid - (rows[0] + letter_h * 0.55)) <= 0.3 * letter_h:
            col = ink[a:b, s0:s1].sum(axis=0)
            kinds.append("\u2190" if col[:3].sum() > col[-3:].sum() else "\u2192")
        else:
            kinds.append("L")
    if kinds.count("\u2190") + kinds.count("\u2192") < 2:
        return []
    widths = sorted(s1 - s0 for (s0, s1, _, _), k in zip(info, kinds, strict=False) if k == "L")
    mw = widths[len(widths) // 2] if widths else 0
    clean = band.copy()
    tail = None
    for i, ((s0, s1, a, b), k) in enumerate(zip(info, kinds, strict=False)):
        if k != "L":
            clean[:, s0:s1] = 255
        elif i == len(info) - 1 and (s1 - s0 > 1.4 * mw or b - a > 1.15 * letter_h):
            prof = ink[:, s0:s1].sum(axis=0)
            lo = int(0.45 * (s1 - s0))
            hi = int(0.85 * (s1 - s0))
            cut = s0 + lo + int(np.argmin(prof[lo:hi]))
            clean[:, cut:] = 255
            tail = "?" if ink[:, cut:s1].any() else None
    got = _read_band(clean, td, tag)
    letters = "".join(ch for t, _, _ in got for ch in t if ch.isalpha())
    if len(letters) != kinds.count("L"):
        return []
    text, words, li = [], [], 0
    for (s0, s1, _, _), k in zip(info, kinds, strict=False):
        ch = letters[li] if k == "L" else k
        li += k == "L"
        text.append(ch)
        words.append({"text": ch, "box": [float(s0), float(rows[0]), float(s1 - s0), float(rows[-1] + 1 - rows[0])]})
    if tail:
        text[-1] += tail
        words[-1]["text"] += tail
    x0, x1 = words[0]["box"][0], words[-1]["box"][0] + words[-1]["box"][2]
    return [(" ".join(text), [x0, float(rows[0]), x1 - x0, float(rows[-1] + 1 - rows[0])], words)]


_CAP_FONTS = (
    "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf",
    "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
)


def cap_by_shape(crop, letters: list[str]) -> str | None:
    """Which of a few capital letters a drop cap is, by its shape: each drawn in a few serif faces at the
    cap's size and laid over its ink; the closest wins, and only by a clear margin (else None)."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    ink = np.asarray(crop) < 140
    rr, cc = np.where(ink.any(axis=1))[0], np.where(ink.any(axis=0))[0]
    if not len(rr) or not len(cc) or not letters:
        return None
    m = ink[rr[0] : rr[-1] + 1, cc[0] : cc[-1] + 1]
    H, W = 64, max(8, int(64 * m.shape[1] / m.shape[0]))
    a = np.asarray(Image.fromarray(m.astype("uint8") * 255).resize((W, H))) > 127
    scores = {}
    for L in letters:
        best = 0.0
        for f in _CAP_FONTS:
            try:
                font = ImageFont.truetype(f, 200)
            except OSError:
                continue
            im = Image.new("L", (300, 300), 0)
            ImageDraw.Draw(im).text((40, 20), L, font=font, fill=255)
            t = np.asarray(im) > 127
            r2, c2 = np.where(t.any(axis=1))[0], np.where(t.any(axis=0))[0]
            t = t[r2[0] : r2[-1] + 1, c2[0] : c2[-1] + 1]
            if abs(t.shape[1] / t.shape[0] - W / H) > 0.35 * max(W / H, 0.2):
                continue  # a letter of quite another width ("I" is not "S")
            b = np.asarray(Image.fromarray(t.astype("uint8") * 255).resize((W, H))) > 127
            best = max(best, (a & b).sum() / max(1, (a | b).sum()))
        scores[L] = best
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    if ranked[0][1] < 0.5 or (len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 0.08):
        return None
    return ranked[0][0]


def _attach_drop_cap(ocr: dict, crop, td, tag, box, got) -> bool:
    """Read a drop cap (a single large letter) and join it to the first word of the line beside it, whose
    top it shares: "O" + "NCE UPON" -> "ONCE UPON". True when attached."""
    import numpy as np
    from PIL import Image

    x, y, w, h = box

    # (the line's first word: OCR's box for the line can take in the cap's place without its letter)
    def beside(ln):
        wx = ln["words"][0]["box"][0]
        if -0.3 * h <= wx - (x + w) <= 0.6 * h:
            return True
        # or over the cap's place, its first word a lower-case fragment ("deas" where "I" stands)
        return x - 0.3 * h <= wx < x + w and bool(re.match(r"^[a-z]{2,}", ln["words"][0].get("text") or ""))

    right = [
        ln
        for ln in ocr.get("lines", [])
        if ln.get("box") and ln.get("words") and beside(ln) and abs(ln["box"][1] - y) <= 0.35 * h
    ]
    if not right:
        return False
    line = min(right, key=lambda ln: ln["box"][1])
    lh = line["box"][3]
    if any(
        o is not line
        and o.get("box")
        and 0 < line["box"][1] - o["box"][1] <= 1.3 * lh
        and o["box"][0] < line["box"][0] + line["box"][2]
        and line["box"][0] < o["box"][0] + o["box"][2]
        for o in ocr.get("lines", [])
    ):
        return False  # not a paragraph's first line: the lower half of a drop cap already read
    reads = [t for t, _, _ in got]
    for sc in (0.5, 0.35):
        im = Image.fromarray(crop)
        small = np.asarray(im.resize((max(8, int(im.width * sc)), max(8, int(im.height * sc))), Image.LANCZOS))
        padded = np.full((small.shape[0] + 40, small.shape[1] + 80), 255, dtype=small.dtype)
        padded[20:-20, 40:-40] = small
        reads += [t for t, _, _ in _read_band(padded, td, f"{tag}{sc}")]
    letter = None
    for t in reads:
        t = t.strip().replace("0", "O").replace("|", "I").replace("1", "I")
        if re.fullmatch(r"[A-Z]", t):
            letter = t
            break
    if not letter:
        # by shape, for the two letters OCR can't read on their own: a closed round ring is an O, a tall
        # solid bar an I
        ink = crop < 140
        rr, cc = np.where(ink.any(axis=1))[0], np.where(ink.any(axis=0))[0]
        if len(rr) and len(cc):
            m = ink[rr[0] : rr[-1] + 1, cc[0] : cc[-1] + 1]
            hh, ww = m.shape
            if hh >= 3 * ww and m.mean() > 0.6:
                letter = "I"
            elif (
                0.8 <= hh / max(1, ww) <= 1.25
                and not m[hh // 3 : hh - hh // 3, ww // 3 : ww - ww // 3].any()
                and m[hh // 2].sum() >= 2
                and m[:, ww // 2].sum() >= 2
                and m[0].any()
                and m[-1].any()
                and m[hh // 2, : max(1, ww // 4)].any()
                and m[hh // 2, -max(1, ww // 4) :].any()
                and m[: max(1, hh // 4), ww // 2].any()
                and m[-max(1, hh // 4) :, ww // 2].any()
            ):
                letter = "O"
    first = line["words"][0]
    ft = first.get("text") or ""
    lower = re.match(r"^([a-z]+)", ft) or re.match(r"^([A-Z]{2,})(?![a-z])", ft)
    if (
        letter
        and lower
        and not known_word(letter + lower.group(1).lower())
        and any(known_word(c + lower.group(1).lower()) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    ):
        letter = None  # a reading that makes no word where another letter would: decide below
    if not letter and lower and not known_word(lower.group(1)):
        # OCR can't read one large letter on its own: the letters that make the line's first word a word
        # ("deas": I; "ong": L, S, G, T ...), told apart by shape. The cap ends where the line's text begins.
        fits = [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if known_word(c + lower.group(1).lower())]
        if len(fits) == 1:
            letter = fits[0]
        elif fits:
            # (the cap alone: the crop stops short of the line's first word)
            px = (crop.shape[1] - 12) / max(1e-6, w)
            cut = int(6 + (first["box"][0] - x) * px - 2)
            # (only where the word starts clear of the cap: OCR's box for it can begin over the cap's place)
            clear = first["box"][0] > x + 0.5 * w
            letter = cap_by_shape(crop[:, :cut] if clear and 4 < cut < crop.shape[1] else crop, fits)
    # the rest of the word in capitals ("O" + "NCE UPON"), or in lower case when the two make a word
    # ("I" + "deas", "S" + "ix", "L" + "ong"; a word on its own already, "he" for "The", is not enough)
    if not letter or not (
        re.match(r"^[A-Z]", ft)
        or (lower and known_word(letter + lower.group(1).lower()) and not known_word(lower.group(1)))
    ):
        return False
    first["text"] = letter + first["text"]
    fx = min(first["box"][0], x)
    first["box"] = [fx, first["box"][1], first["box"][0] + first["box"][2] - fx, first["box"][3]]
    line["text"] = " ".join(w_["text"] for w_ in line["words"])
    lx = min(line["box"][0], x)
    line["box"] = [lx, line["box"][1], line["box"][0] + line["box"][2] - lx, line["box"][3]]
    line["drop_cap"] = letter
    return True


def recover_missed_lines(
    ocr: dict, image_path, labels: set | None = None, book_line: tuple | None = None
) -> tuple[int, int]:
    """A whole line of text that OCR skipped (Vision occasionally drops a line of a paragraph, e.g. one
    full of curly quotes): find bands of ink at text-line height that no OCR line covers, read just that
    band (the lines around it whited out) and add what it reads, words placed in the band.
    A page OCR read almost nothing on (a page holding only a short footnote in small type, which Vision
    can return nothing for) is measured by the book's usual line (`book_line`: height, width) instead;
    there only bands of ink shaped like a few lines of type are read, never a photograph or a display title.
    Returns (added, still_unread)."""
    import tempfile

    import numpy as np
    from PIL import Image

    lines = [lin for lin in ocr.get("lines", []) if lin.get("box")]
    sparse = len(lines) < 3
    if sparse and not book_line:
        return 0, 0
    if sparse:
        med_h, med_w = book_line
    else:
        hs = sorted(lin["box"][3] for lin in lines)
        ws = sorted(lin["box"][2] for lin in lines)
        med_h, med_w = hs[len(hs) // 2], ws[len(ws) // 2]
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L")).copy()
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    # one-word lines that occur at least twice on the page (labels, not stray marks read as letters)
    from collections import Counter

    _cnt = Counter(re.sub(r"\W", "", (ln.get("text") or "").lower()) for ln in lines)
    page_words = {t for t, c in _cnt.items() if c >= 2 and " " not in t and len(t) >= 3} | set(labels or ())
    # a list page (an index, a word list): most lines are a few words, so a short skipped entry is a real
    # one ("Harbours", "Route 9"), not a stray mark read as letters
    shorts = [ln for ln in lines if len((ln.get("text") or "").split()) <= 4]
    listy = len(lines) >= 12 and len(shorts) >= 0.6 * len(lines)
    covered = np.zeros(g.shape, dtype=bool)
    for ln in lines:
        x, y, w, h = ln["box"]
        covered[
            max(0, int((y - 3) * sy)) : int((y + h + 3) * sy), max(0, int((x - 6) * sx)) : int((x + w + 6) * sx)
        ] = True
    ink = (g < 140) & ~covered
    rows = np.where(ink.sum(axis=1) > 2)[0]
    if not len(rows):
        return 0, 0
    bands, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 4:
            bands.append((start, prev + 1))
            start = r
        prev = r
    bands.append((start, prev + 1))
    clean = g.copy()
    clean[covered] = 255
    added = unread = 0
    with tempfile.TemporaryDirectory() as td:
        for y0, y1 in bands:
            if (y1 - y0) < (0.3 if sparse else 0.5) * med_h * sy:
                continue  # specks, underlines, a stray descender
            cols = np.where(ink[y0:y1].any(axis=0))[0]
            x0, x1 = int(cols[0]), int(cols[-1]) + 1
            if sparse and (
                (y1 - y0) > 5 * med_h * sy or (x1 - x0) < 0.5 * med_w * sx or ink[y0:y1, x0:x1].mean() > 0.3
            ):
                continue  # a picture, a display title or a stray mark, not a few lines of small type
            # short items are recover_standalone's job, except a word the page already shows (a repeated
            # speaker label "Kay:" in a dialogue column)
            short = (x1 - x0) < 0.25 * med_w * sx
            pad = 6
            cy0, cx0 = max(0, y0 - pad), max(0, x0 - pad)
            got = _read_band(clean[cy0 : y1 + pad, cx0 : x1 + pad], td, f"l{y0}")
            cap_y0, cap_y1, cap_x1, cap_src = y0, y1, x1, clean
            if short and (x1 - x0) <= 3.2 * med_h * sx:
                # part of a drop cap whose rest the lines' boxes cover: how far its ink runs up and down in
                # the page itself, and how far right (an L's foot under the next line's box) short of the
                # text beside it
                reach = int(4 * med_h * sy)
                col = (g[max(0, y0 - reach) : min(g.shape[0], y1 + reach), x0:x1] < 140).any(axis=1)
                base = y0 - max(0, y0 - reach)
                top, bot = base, base + (y1 - y0)
                while top > 0 and col[top - 1]:
                    top -= 1
                while bot < len(col) and col[bot]:
                    bot += 1
                ty0, ty1 = max(0, y0 - reach) + top, max(0, y0 - reach) + bot
                if ty1 - ty0 >= 1.8 * med_h * sy:
                    # (a gap of a few pixels inside the letter, a serif's, is bridged)
                    xr, lim = x1, min(g.shape[1], x1 + int(1.5 * med_h * sx))
                    while xr < lim and (g[ty0:ty1, xr : min(lim, xr + 4)] < 140).any():
                        xr += 1
                    if (ty0, ty1, xr) != (y0, y1, x1):  # (a cap already whole is read as before)
                        cap_y0, cap_y1, cap_x1, cap_src = ty0, ty1, xr, g
            if short and (cap_y1 - cap_y0) >= 1.8 * med_h * sy and (cap_x1 - x0) <= 3.2 * med_h * sx:
                # a drop cap: one large letter beside the first lines of a paragraph ("O" + "NCE UPON")
                dy0 = max(0, cap_y0 - pad)
                if _attach_drop_cap(
                    ocr,
                    cap_src[dy0 : cap_y1 + pad, cx0 : cap_x1 + pad],
                    td,
                    f"d{y0}",
                    [x0 / sx, cap_y0 / sy, (cap_x1 - x0) / sx, (cap_y1 - cap_y0) / sy],
                    got if cap_src is clean else [],
                ):
                    added += 1
                    continue
            if not got:
                unread += 1
                continue
            # a stray mark beside a short item ("- 3"): the item is what counts
            got = (
                [(re.sub(r"^[\-\u2013\u2014\u2022\u00b7.,'\s]+", "", t_) or t_, b_, w_) for t_, b_, w_ in got]
                if short
                else got
            )

            def to_page(b):
                return [(cx0 + b[0]) / sx, (cy0 + b[1]) / sy, b[2] / sx, b[3] / sy]

            # a line of text, not a logo or ornament read as characters ("0002")
            # a short item is kept when the page or book repeats it (a speaker label) or it is a number on
            # its own: a chapter's display numeral, the "9)." that wrapped onto its own line
            def num(t):
                return re.fullmatch(r"\(?\d{1,4}[a-z]?\)?[.,;:)]{0,2}", t.strip()) is not None

            def entry(t):
                return listy and re.fullmatch(r"[A-Z][A-Za-z'\u2019.-]+(?: [A-Za-z0-9'\u2019.,-]+){0,3}", t.strip())

            # the short last line of a paragraph ("do.\u201d", "upon.") under a full line, at its left edge: a
            # word or two of real words
            tail = short and _paragraph_end(lines, x0 / sx, y0 / sy, med_h, med_w)
            if tail:
                # an italic word read in Cyrillic look-alikes ("ироп." for "upon."): kept only if it then
                # reads as real words
                got = [
                    (
                        t_.translate(_ITALIC_LOOKALIKE),
                        b_,
                        [{**w, "text": w["text"].translate(_ITALIC_LOOKALIKE)} for w in w_],
                    )
                    if re.search(r"[\u0400-\u04FF]", t_) and _real_words(t_.translate(_ITALIC_LOOKALIKE))
                    else (t_, b_, w_)
                    for t_, b_, w_ in got
                ]
            got = [
                g
                for g in got
                if (
                    (
                        re.sub(r"\W", "", g[0].lower()) in page_words
                        or num(g[0])
                        or entry(g[0])
                        or (tail and _real_words(g[0]))
                    )
                    if short
                    else len(re.findall(r"[A-Za-z]{2,}", g[0])) >= 2 or entry(g[0])
                )
            ]
            if not got and not short:
                # a displayed formula: single letters joined by arrows
                got = read_arrow_formula(clean[cy0 : y1 + pad, cx0 : x1 + pad], td, f"f{y0}")
            if not got:
                unread += 1
                continue
            for text, box, words in got:
                # a re-read line often closes a double quote with a single one ("fuzzy' -> "fuzzy")
                def fixq(t):
                    return re.sub(r'("[^"\'\s][^"\']{0,40})\'(?=[\s,.;:!?]|$)', r'\1"', t)

                text = fixq(text)
                words = [{**w, "text": fixq(w["text"])} for w in words]
                ocr["lines"].append(
                    {
                        "text": text,
                        "box": to_page(box),
                        "confidence": 0.5,
                        "recovered_missed_line": True,
                        "words": [{"text": w["text"], "box": to_page(w["box"])} for w in words],
                    }
                )
                added += 1
    if added:
        ocr["lines"].sort(key=lambda lin: (lin["box"][1], lin["box"][0]))
    return added, unread


def _paragraph_end(lines: list, x: float, y: float, med_h: float, med_w: float) -> bool:
    """Ink at (x, y) (page units) starts where a full-width line just above it starts: the last, short line
    of that paragraph."""
    for ln in lines:
        lx, ly, lw, lh = ln["box"]
        if lw >= 0.8 * med_w and 0 <= y - (ly + lh) <= 1.2 * med_h and abs(x - lx) <= 0.6 * med_h:
            return True
    return False


def _real_words(t: str) -> bool:
    """One to three words, each a dictionary word or a number, with ordinary punctuation around them."""
    toks = (t or "").split()
    if not 1 <= len(toks) <= 3:
        return False
    vocab = dictionary()
    for tok in toks:
        core = re.sub(r"^[\"'\u201c\u2018(\[]+|[\"'\u201d\u2019)\].,;:!?\u2026\u2013\u2014-]+$", "", tok)
        if not core or (len(core) == 1 and core not in ("I", "a", "A") and not core.isdigit()):
            return False
        if not (core.lower() in vocab or core.lower().rstrip("s") in vocab or re.fullmatch(r"[1-9]\d{0,3}", core)):
            return False
    return True


def edge_softness(gray, box, sx: float = 1.0, sy: float = 1.0):
    """How soft a line's letter edges are: mid-tone pixels per edge pixel of the dark strokes. Type the
    reader draws is crisp (0.5-0.85); words that are part of a picture scaled into the page (a cover, a
    title-page image, a logo, an advertisement) are blurred (1.4 and up). None when the box has no
    contrast."""
    import numpy as np

    x, y, w, h = box
    r = gray[max(0, int(y * sy)) : int((y + h) * sy), max(0, int(x * sx)) : int((x + w) * sx)].astype(np.int32)
    if r.size == 0:
        return None
    lo, hi = int(r.min()), int(r.max())
    if hi - lo < 60:
        return None
    t1, t2 = lo + 0.2 * (hi - lo), lo + 0.8 * (hi - lo)
    dark = r <= t1
    mid = (r > t1) & (r < t2)
    core = dark.copy()
    core[1:, :] &= dark[:-1, :]
    core[:-1, :] &= dark[1:, :]
    core[:, 1:] &= dark[:, :-1]
    core[:, :-1] &= dark[:, 1:]
    return float(mid.sum()) / max(1, int((dark & ~core).sum()))


SOFT_EDGES = 1.3


def ink_softness(rgb, box, sx: float = 1.0, sy: float = 1.0):
    """edge_softness for a line that may mix black type with coloured type (an index's blue page-number
    links, "Zajonc, Robert, 77, 159"): measured on the whole line, the blue letters read as mid-tones of the
    black and the crisp line as soft. Each ink is measured on its own levels (the black with the coloured
    letters taken out, the coloured letters alone) and the crisper one counts, when it is a real share of
    the line's ink. A line in one ink measures as edge_softness does. `rgb` is an H x W x 3 int array."""
    import numpy as np

    x, y, w, h = box
    r = rgb[max(0, int(y * sy)) : int((y + h) * sy), max(0, int(x * sx)) : int((x + w) * sx)].astype(np.int32)
    if r.size == 0:
        return None
    gray = (r[..., 0] * 19595 + r[..., 1] * 38470 + r[..., 2] * 7471 + 0x8000) >> 16  # as PIL's "L"
    chroma = r.max(axis=2) - r.min(axis=2)
    whole = edge_softness(gray, [0, 0, gray.shape[1], gray.shape[0]])
    tinted = chroma > 12
    ink = gray < int(np.percentile(gray, 95)) - 60
    n_ink = int(ink.sum())
    if not n_ink or (ink & tinted & (chroma > 40)).sum() < 0.1 * n_ink:
        return whole  # one ink: as before
    paper = int(np.percentile(gray, 95))
    vals = []
    for part in (~tinted, tinted):
        if (ink & part).sum() < max(40, 0.15 * n_ink):
            continue
        g = np.where(part, gray, paper)
        v = edge_softness(g, [0, 0, g.shape[1], g.shape[0]])
        if v is not None:
            vals.append(v)
    return min(vals) if vals else whole


_COMMON = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "he",
        "her",
        "his",
        "i",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "she",
        "so",
        "that",
        "the",
        "their",
        "them",
        "they",
        "this",
        "to",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    ]
)


def drop_ghost_lines(ocr: dict, reader_text) -> int:
    """A ghost: OCR sometimes reads a slanted band across several real lines ("84. theme eat sectorie one
    mementon ..."): a low-confidence line at least 1.8 times the page's line height, lying over two or more
    confident lines, whose words the reader's own text mostly lacks. It is dropped (the real lines under it
    carry the text). Returns the number dropped."""
    lines = ocr.get("lines", [])
    if not reader_text or not lines:
        return 0
    hs = sorted(ln["box"][3] for ln in lines if ln.get("box"))
    if not hs:
        return 0
    mh = hs[len(hs) // 2]

    def flat(t):
        return re.sub(r"[\W_]", "", _rt_style(t)).lower()

    joined = " ".join(str(x) for x in (reader_text if isinstance(reader_text, list) else [reader_text]))
    rt = {flat(t) for t in _rt_tokens(joined)}

    def sure(ln):
        return (ln.get("confidence") if ln.get("confidence") is not None else 1) > 0.5

    drop = []
    for ln in lines:
        if not ln.get("box") or sure(ln):
            continue
        x, y, w, h = ln["box"]
        if h < 1.8 * mh:
            continue
        toks = [flat(t) for t in _rt_tokens(ln.get("text", "")) if len(flat(t)) >= 2]
        if len(toks) < 3 or sum(t in rt for t in toks) / len(toks) >= 0.7:
            continue
        under = [
            m
            for m in lines
            if m is not ln
            and m.get("box")
            and sure(m)
            and min(x + w, m["box"][0] + m["box"][2]) > max(x, m["box"][0])
            and min(y + h, m["box"][1] + m["box"][3]) > max(y, m["box"][1])
        ]
        if len(under) >= 2:
            drop.append(ln)
    if drop:
        ids = {id(ln) for ln in drop}
        ocr["lines"] = [ln for ln in lines if id(ln) not in ids]
    return len(drop)


def reader_typography(ocr: dict, page_text) -> int:
    """The book's own dashes: OCR reads an em or en dash as a hyphen ("level-listen", "-ALBERT POPE"); the
    reader's text has the printed character ("level\u2014listen"). Where an OCR word matches the reader's but
    for its dashes (one for one, so the word's box still fits), it takes the reader's dashes. Quotes and
    apostrophes stay straight: Preview's search matches what a keyboard types ("I've"), and a curly
    "I\u2019ve" in the text layer is not found. Words and the line's text both. Returns the words changed."""
    import difflib

    if not page_text:
        return 0
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s))]
    slots, A = [], []
    for line in ocr.get("lines", []):
        words = line.get("words") or []
        toks = _rt_tokens(line.get("text", ""))
        if (
            words
            and len(words) == len(toks)
            and all(_rt_style(w.get("text", "")) == _rt_style(t) for w, t in zip(words, toks, strict=False))
        ):
            for k, w in enumerate(words):
                slots.append((line, k))
                A.append(w.get("text", ""))
    if not A or not B:
        return 0
    sm = difflib.SequenceMatcher(None, [_rt_style(a) for a in A], [_rt_style(b) for b in B], autojunk=False)
    changed, lines = 0, {}
    for op, a0, a1, b0, _b1 in sm.get_opcodes():
        if op != "equal":
            continue
        for d in range(a1 - a0):
            a, b = A[a0 + d], B[b0 + d]
            if a != b and len(a) == len(b) and _rt_style(a) == _rt_style(b):
                new = "".join(y if y in "\u2014\u2013" else x for x, y in zip(a, b, strict=False))
                if new == a:
                    continue
                line, k = slots[a0 + d]
                line["words"][k]["text"] = new
                lines[id(line)] = line
                changed += 1
    for line in lines.values():
        line["text"] = " ".join(w.get("text", "") for w in line["words"])
    return changed


def reader_text_lines(lines: list, reader_text, short: bool = True) -> set:
    """ids of the lines the reader's own text (Apple Books' page text) has: the book's text however it is
    drawn, so they stay in the text layer. A line it has word for word in order (a table set in a light face:
    team rosters, company tables and sidebar boxes), or whose words sit close together in
    it in whatever order (a table read across its columns, a diagram's labels the book also sets as text:
    "No Plan / Weary / Hopeful ..."). A picture's words are not in the reader's text.
    A line an ocr_corrections "keep" entry put back (marked `kept`) counts as the book's text too, so the
    later picture-text steps (figure_text_out's whole-page rule, facing_figure_out) leave it in place.
    With `short` (the default) a short line counts too when it sits as a table's text (see below)."""
    kept = {id(ln) for ln in (lines or []) if ln.get("kept")}
    if not reader_text or not lines:
        return kept

    def flat(t):
        return re.sub(r"[\W_]", "", _rt_style(t)).lower()

    joined = " ".join(str(x) for x in (reader_text if isinstance(reader_text, list) else [reader_text]))
    rt = flat(joined)
    keep = {id(ln) for ln in lines if len(flat(ln.get("text", ""))) >= 8 and flat(ln.get("text", "")) in rt}
    rtoks = [flat(t) for t in _rt_tokens(joined)]
    where: dict = {}
    for k_, t in enumerate(rtoks):
        if t:
            where.setdefault(t, []).append(k_)
    for ln in lines:
        if id(ln) in keep:
            continue
        toks = [flat(t) for t in _rt_tokens(ln.get("text", "")) if len(flat(t)) >= 2]
        if len(toks) < 2 or not all(t in where for t in toks):
            continue
        # some window of the reader's text, no more than three times the line's length, holds them all
        span = 3 * len(toks) + 2
        for s0 in where[toks[0]]:
            if all(any(abs(k_ - s0) <= span for k_ in where[t]) for t in toks[1:]):
                keep.add(id(ln))
                break
    # a short line (a word or two, a number) is too short to match on its own. It is a table's text when
    # it sits like a table's text by lines already found, and the reader's text has it right there:
    # - a cell's wrapped last line ("gages.", "ucts." of "prod-"): under its line, starting at its left
    #   edge, and next after that line's last word in the reader's text;
    # - a cell of a table (_table_cells: rows of cells whose columns line up, "Player", "MF", "2.67"): the
    #   reader's text has it within a few words of a cell of its row or the cell above it.
    # A diagram's labels (no grid, no line they continue) stay out.
    if not short:
        return keep | kept
    anchors = [a for a in lines if id(a) in keep and a.get("box")]
    # a cell "found" for the grid test: all its words are in the reader's text (a number "2.67" too)
    seen = {
        id(a)
        for a in lines
        if (ts := [flat(t) for t in _rt_tokens(a.get("text", "")) if flat(t)]) and all(t in where for t in ts)
    }
    grid = _table_cells(lines, keep | seen)
    for ln in lines:
        if id(ln) in keep or not ln.get("box") or not anchors:
            continue
        toks = [flat(t) for t in _rt_tokens(ln.get("text", "")) if flat(t)]
        if not toks or len(toks) > 2:
            continue
        x, y, w, h = ln["box"]

        def at(t, hyph=False):
            return where.get(t) or (
                [k_ for k_, r in enumerate(rtoks) if hyph and len(t) >= 3 and len(r) > len(t) and r.endswith(t)]
            )

        def last(a):
            ts = [flat(t) for t in _rt_tokens(a.get("text", "")) if flat(t)]
            return ts[-1] if ts else ""

        ok = False
        for a in anchors:  # the wrapped last line of a cell
            ax, ay, aw, ah = a["box"]
            m = max(h, ah)
            if abs(x - ax) <= m and -0.5 * m <= y - (ay + ah) <= 0.8 * m:
                hyph = bool(re.search(r"[-\u00ad\u2010]\s*$", a.get("text") or ""))
                end = last(a)
                ends = where.get(end) or (
                    [k_ for k_, r in enumerate(rtoks) if hyph and r.startswith(end) and len(end) >= 2]
                )
                starts = at(toks[0], hyph)
                if any(0 <= s_ - e_ <= 1 for e_ in ends for s_ in starts):
                    ok = True
                    break
        if not ok and id(ln) in grid:  # a cell of a table
            near = [a for a in grid[id(ln)] if id(a) != id(ln)]
            pos = [k_ for a in near for t in _rt_tokens(a.get("text", "")) if flat(t) in where for k_ in where[flat(t)]]
            ok = all(at(t) for t in toks) and any(
                all(any(abs(k_ - q) <= 15 for k_ in at(t)) for t in toks) for q in pos
            )
        if ok:
            keep.add(id(ln))
    return keep | kept


def _table_cells(lines: list, found: set = frozenset()) -> dict:
    """The lines of the page set as a table: three or more consecutive rows of two or more cells whose
    left edges line up in two or more columns (a diagram's labels are scattered: no grid). Returns, for
    each such line id, its neighbours in the table: the other cells of its row and the cell above it.
    A cell's wrapped second line (under a cell, at its left edge) belongs to the table too. With `found`
    (the ids of lines whose words the reader's text has), a grid counts only when at least half its cells are:
    a bar chart's labels line up like a table's, but the reader's text has none of them."""
    ls = sorted((ln for ln in lines if ln.get("box")), key=lambda ln: ln["box"][1] + ln["box"][3] / 2.0)
    if len(ls) < 6:
        return {}
    hs = sorted(ln["box"][3] for ln in ls)
    mh = hs[len(hs) // 2]
    rows: list = []
    for ln in ls:
        cy = ln["box"][1] + ln["box"][3] / 2.0
        if rows and abs(cy - rows[-1][0]) <= 0.5 * mh:
            rows[-1][1].append(ln)
        else:
            rows.append([cy, [ln]])
    out: dict = {}
    i = 0
    while i < len(rows):
        j = i  # a run of rows of 2+ cells, each close below the last
        while j < len(rows) and len(rows[j][1]) >= 2 and (j == i or rows[j][0] - rows[j - 1][0] <= 4 * mh):
            j += 1
        block = rows[i:j]
        if len(block) >= 3:
            xs = [sorted(ln["box"][0] for ln in r[1]) for r in block]
            cols = []  # left edges shared by half the rows or more
            for x in sorted({x for r in xs for x in r}):
                if any(abs(x - c) <= mh for c in cols):
                    continue
                if sum(1 for r in xs if any(abs(x - y) <= mh for y in r)) >= max(2, len(block) / 2):
                    cols.append(x)
            cells = [ln for r in block for ln in r[1]]
            if len(cols) >= 2 and (not found or 2 * sum(1 for c in cells if id(c) in found) >= len(cells)):
                for k, r in enumerate(block):
                    for ln in r[1]:
                        above = [a for a in (block[k - 1][1] if k else []) if abs(a["box"][0] - ln["box"][0]) <= mh]
                        out[id(ln)] = [a for a in r[1] if a is not ln] + above
                top, bot = block[0][0] - 2 * mh, block[-1][0] + 3 * mh
                for ln in ls:  # wrapped lines between and under the rows
                    cy = ln["box"][1] + ln["box"][3] / 2.0
                    if id(ln) in out or not top <= cy <= bot:
                        continue
                    up = [
                        c
                        for c in cells
                        if abs(c["box"][0] - ln["box"][0]) <= mh
                        and 0 < cy - (c["box"][1] + c["box"][3] / 2.0) <= 3.5 * mh
                    ]
                    if up:
                        out[id(ln)] = up
        i = max(j, i + 1)
    return out


def separate_figure_text(ocr: dict, reader_text: list[str] | None, image_path) -> int:
    """Words that are part of a picture (a book cover, a worksheet or diagram stored as an image, a logo,
    an advertisement) are not the book's text. On a reader capture the reader draws its own text crisp,
    while words inside a picture scaled into the page have soft edges (edge_softness): a line whose letters
    are soft moves from `lines` to `figure_lines`, so the PDF's text layer, the source text and links
    leave it out (the picture keeps it, and its write-up stands in for it). A crisp line on the paper stays,
    even on a page that is mostly a picture (a figure's caption, a heading in a shaded box). A page where
    most lines are soft is marked `picture_page`. Only for reader captures: a scanned page is soft
    everywhere. A line the reader's own text has (`reader_text`) stays: it is the book's text. Returns the
    number moved."""
    import numpy as np
    from PIL import Image

    lines = ocr.get("lines", [])
    with Image.open(image_path) as im:
        gray = np.asarray(im.convert("L")).astype(np.int32)
        rgb = np.asarray(im.convert("RGB")).astype(np.int32)
    W, H = float(ocr.get("width") or gray.shape[1]), float(ocr.get("height") or gray.shape[0])
    sx, sy = gray.shape[1] / W, gray.shape[0] / H
    soft = {id(ln): ink_softness(rgb, ln["box"], sx, sy) for ln in lines if ln.get("box")}
    measured = [v for v in soft.values() if v is not None]
    picture_page = bool(measured) and sorted(measured)[len(measured) // 2] >= SOFT_EDGES
    if picture_page:
        ocr["picture_page"] = True
    # on a picture page, crisp words that don't sit on the page's paper are printed inside the picture
    # (a cover's subtitle on its coloured panel); captions and text beside the picture sit on the paper
    paper = int(np.percentile(gray, 99))

    def off_paper(ln) -> bool:
        x, y, w, h = ln["box"]
        r = gray[max(0, int(y * sy)) : int((y + h) * sy), max(0, int(x * sx)) : int((x + w) * sx)]
        return r.size > 0 and float(np.percentile(r, 90)) < paper - 25

    moved = [
        ln
        for ln in lines
        if ln.get("box")
        and ((soft.get(id(ln)) or 0) >= SOFT_EDGES or (picture_page and (soft.get(id(ln)) is None or off_paper(ln))))
    ]
    if moved and reader_text:
        mids = {id(ln) for ln in moved}  # the whole page, so a short line can lean on its neighbours
        keep = reader_text_lines([ln for ln in lines if ln.get("box")], reader_text) & mids
        moved = [ln for ln in moved if id(ln) not in keep]
        if picture_page and len(keep) > len(moved):
            ocr.pop("picture_page", None)
    if moved:
        ids = {id(ln) for ln in moved}
        ocr["lines"] = [ln for ln in lines if id(ln) not in ids]
        ocr.setdefault("figure_lines", []).extend(moved)
    return len(moved)


_CAPTION = re.compile(r"^\s*\(?(figure|table)\s+[\dIVX]", re.I)


def _body_lines(lines: list, body_w: float) -> set:
    """ids of the page's running text: a line at least three quarters of the text block's width, or the
    short last line of a paragraph (it starts at the left edge of the full line just above it)."""
    body = set()
    for ln in sorted((ln for ln in lines if ln.get("box")), key=lambda ln: ln["box"][1]):
        x, y, w, h = ln["box"]
        if _CAPTION.match(ln.get("text") or ""):
            continue
        if w >= 0.75 * body_w and len(re.findall(r"[A-Za-z]{2,}", ln.get("text") or "")) >= 6:
            body.add(id(ln))  # (a display title set wide, "FIELD GUIDE TO BIRDS", is not)
            continue
        above = [
            a
            for a in lines
            if id(a) in body and -0.5 * h <= y - (a["box"][1] + a["box"][3]) <= 0.8 * h and a["box"][1] < y - 0.5 * h
        ]
        if any(a["box"][0] - 3 * h <= x <= a["box"][0] + 0.6 * h for a in above):
            body.add(id(ln))
    return body


def caption_regions(ocr: dict, body_w: float) -> list[tuple[str, float, float]]:
    """The area of each captioned figure or table on the page, as (kind, top, bottom) in page units. A
    figure's caption sits below it: the figure runs up from the caption to the last line of running text
    above (or the top of the page). A table's caption sits above it: the table runs down to the next line
    of running text (or the page's end)."""
    lines = [ln for ln in ocr.get("lines", []) if ln.get("box")]
    body = _body_lines(lines, body_w)
    H = float(ocr.get("height") or 0) or max((ln["box"][1] + ln["box"][3] for ln in lines), default=0)
    out = []
    for c in lines:
        m = _CAPTION.match(c.get("text") or "")
        if not m:
            continue
        cy0, cy1 = c["box"][1], c["box"][1] + c["box"][3]
        if m.group(1).lower() == "figure":
            above = [
                ln["box"][1] + ln["box"][3] for ln in lines if id(ln) in body and ln["box"][1] + ln["box"][3] <= cy0 + 2
            ]
            out.append(("figure", max(above, default=0.0), cy0))
        else:
            below = [ln["box"][1] for ln in lines if id(ln) in body and ln["box"][1] >= cy1 - 2]
            out.append(("table", cy1, min(below, default=H)))
    return out


def figure_text_out(ocr: dict, figures: list, image_path, body_w: float = 0.0, reader_text=None) -> int:
    """Words printed inside a figure (a diagram's labels, an infographic's numbers, a facsimile of an old
    page) are part of the picture, crisp or not: they move to `figure_lines`.
    - A captioned figure: every line in its area (caption_regions) except the caption. A table is typeset
      text, captioned or not: its cells stay selectable (decided 2026-12-06).
    - Other figures: lines lying mostly inside a figure's box; kept are full lines of running text and the
      short last line of a paragraph, and type on a flat tinted panel (a chapter opener's tab).
    - A one- or two-letter label (a diagram's node) below or between paragraphs on a page with a figure.
    A line the reader's own text has (`reader_text`, reader_text_lines) stays wherever it sits: it is the
    book's text (a sidebar box, a table set as text). Returns the number moved."""
    import numpy as np
    from PIL import Image

    lines = ocr.get("lines", [])
    if not lines:
        return 0
    widest = max((ln["box"][2] for ln in lines if ln.get("box")), default=0)
    body_w = body_w or widest
    rkeep = reader_text_lines(lines, reader_text)
    rkeep_long = reader_text_lines(lines, reader_text, short=False)  # in a captioned figure's area
    regions = [r for r in caption_regions(ocr, body_w) if r[0] == "figure"]
    if not figures and not regions and len(ocr.get("figure_lines", [])) < 3:
        return 0
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L")).astype(np.int16)
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    body = _body_lines(lines, body_w)
    running = [ln for ln in lines if id(ln) in body]
    hs_ = sorted(ln["box"][3] for ln in lines if ln.get("box"))
    med_h = hs_[len(hs_) // 2] if hs_ else 0
    giant = [
        ln
        for ln in lines
        if id(ln) not in rkeep
        and ln.get("box")
        and med_h
        and ln["box"][3] > 4 * med_h
        and len((ln.get("text") or "").split()) <= 2
    ]
    if giant and not running:
        ids_ = {id(ln) for ln in giant}  # a logo's huge letters ("XY") over a title page: picture
        ocr["lines"] = [ln for ln in lines if id(ln) not in ids_]
        ocr.setdefault("figure_lines", []).extend(giant)
        lines = ocr["lines"]
    # an illustrated page with no running text (a page of drawings with their headings and captions):
    # the whole page is the picture, its title and headings included
    if not running and (len(ocr.get("figure_lines", [])) >= 3 or len(figures) >= 2):
        keep = [ln for ln in lines if not ln.get("box") or _CAPTION.match(ln.get("text") or "") or id(ln) in rkeep]
        moved_all = [ln for ln in lines if ln not in keep]
        if moved_all:
            ocr["lines"] = keep
            ocr.setdefault("figure_lines", []).extend(moved_all)
            return len(moved_all)
    moved = []
    for ln in lines:
        if not ln.get("box") or id(ln) in body or id(ln) in rkeep_long or _CAPTION.match(ln.get("text") or ""):
            continue
        x, y, w, h = ln["box"]
        cy = y + h / 2.0
        if any(top - 1 <= cy <= bot + 1 for _, top, bot in regions):
            moved.append(ln)  # a captioned figure: a table-like short line goes too
            continue
        if id(ln) in rkeep:
            continue
        if not figures and not ocr.get("figure_lines"):
            continue
        if re.fullmatch(r"[•·]?\s*[A-Za-z]{1,2}\d?", (ln.get("text") or "").strip()) and not any(
            abs((r["box"][1] + r["box"][3] / 2) - cy) <= 0.6 * h for r in running
        ):
            moved.append(ln)  # a lone node letter of a diagram
            continue
        inside = 0.0
        for fx, fy, fw, fh in figures:
            ix = min(x + w, fx + fw) - max(x, fx)
            iy = min(y + h, fy + fh) - max(y, fy)
            if ix > 0 and iy > 0:
                inside = max(inside, ix * iy / max(1.0, w * h))
        if inside < 0.6:
            continue
        reg = g[max(0, int(y * sy)) : int((y + h) * sy), max(0, int(x * sx)) : int((x + w) * sx)]
        if reg.size:
            bg = float(np.median(reg))
            rest = reg[np.abs(reg - bg) <= 30]
            if 40 <= bg <= 225 and rest.size and np.percentile(rest, 90) - np.percentile(rest, 10) <= 20:
                continue  # type on a flat grey panel (a black node isn't one)
        moved.append(ln)
    if moved:
        ids = {id(ln) for ln in moved}
        ocr["lines"] = [ln for ln in lines if id(ln) not in ids]
        ocr.setdefault("figure_lines", []).extend(moved)
    return len(moved)


def mark_running_heads(ocrs) -> list[int]:
    """A printed book's running heads ("RIVERS AND TIDES 47", "148 A SAMPLE TITLE"): the top line of a page,
    a few words with a page number at one end, whose words recur at the top of other pages. Like the page
    footer they stay on the page but leave the text layer (they would break into sentences when copied).
    Returns the indexes of pages changed."""
    from collections import Counter

    tops = {}
    for i, o in enumerate(ocrs):
        ls = [ln for ln in o.get("lines", []) if ln.get("box")]
        if len(ls) < 4:
            continue
        H = float(o.get("height") or 0) or max(ln["box"][1] + ln["box"][3] for ln in ls)
        t = min(ls, key=lambda ln: ln["box"][1])
        c = t["box"][1] + t["box"][3] / 2.0
        row = sorted(
            [ln for ln in ls if abs(ln["box"][1] + ln["box"][3] / 2.0 - c) <= 0.5 * t["box"][3]],
            key=lambda ln: ln["box"][0],
        )  # the number and the title can be read apart
        txt = " ".join((ln.get("text") or "").strip() for ln in row)
        if t["box"][1] > 0.1 * H or len(txt.split()) > 8 or not re.search(r"(^\d{1,4}\b|\b\d{1,4}$)", txt):
            continue
        rest = sorted((ln for ln in ls if ln not in row), key=lambda ln: ln["box"][1])
        bottom = max(ln["box"][1] + ln["box"][3] for ln in row)
        if rest and rest[0]["box"][1] - bottom < 0.8 * t["box"][3]:
            continue  # the first line of the text, not a head set apart above it
        tops[i] = (row, re.sub(r"[^a-z ]", "", txt.lower()).strip())
    seen = Counter(k for _, k in tops.values() if k)
    # a running head recurs on pages close together (a chapter's run of pages); a chapter opener's
    # "CHAPTER 2" recurs once per chapter, far apart, and is the chapter's heading, not a running head
    pages_of: dict = {}
    for i, (_, k) in tops.items():
        pages_of.setdefault(k, []).append(i)
    near = {k for k, ps in pages_of.items() if sum(1 for a, b in zip(ps, ps[1:], strict=False) if b - a <= 2) >= 2}
    generic = re.compile(r"^(chapter|part|section|book|lesson|step|day|week)( [a-z]+)?$")
    out = []
    for i, (row, k) in tops.items():
        if (
            k
            and seen[k] >= 3
            and k in near
            and not generic.match(k)
            and not any(ln.get("exclude_from_text_layer") for ln in row)
        ):
            for ln in row:
                ln["exclude_from_text_layer"] = True
                ln["running_head"] = True
            out.append(i)
    return out


def body_width(ocrs) -> float:
    """The width of a full line of running text in this book: the median of each text page's widest line."""
    ws = sorted(
        max(ln["box"][2] for ln in o["lines"] if ln.get("box"))
        for o in ocrs
        if sum(1 for ln in o.get("lines", []) if ln.get("box")) >= 8
    )
    return ws[len(ws) // 2] if ws else 0.0


def facing_figure_out(ocr: dict, next_ocr: dict | None, body_w: float, reader_text=None) -> int:
    """The left half of a two-page figure (a facsimile spread): a page with no running text whose next
    page's captioned figure starts at the top of that page. Every line moves to `figure_lines`."""
    lines = [ln for ln in ocr.get("lines", []) if ln.get("box")]
    if len(lines) < 6 or not next_ocr or _body_lines(lines, body_w):
        return 0
    if any(_CAPTION.match(ln.get("text") or "") for ln in lines):
        return 0
    regs = caption_regions(next_ocr, body_w)
    nxt = next_ocr.get("lines", []) + next_ocr.get("figure_lines", [])
    if not any(k == "figure" and top == 0.0 for k, top, _ in regs) and not next_ocr.get("picture_page"):
        return 0
    if not any(_CAPTION.match(ln.get("text") or "") for ln in nxt):
        return 0
    rkeep = reader_text_lines(lines, reader_text)  # the book's own text stays (reader_text_lines)
    lines = [ln for ln in lines if id(ln) not in rkeep]
    ocr["lines"] = [ln for ln in ocr.get("lines", []) if not ln.get("box") or id(ln) in rkeep]
    ocr.setdefault("figure_lines", []).extend(lines)
    return len(lines)


def separate_figure_regions(ocr: dict, image_path) -> int:
    """The words of a figure the softness test left in the text (labels drawn crisp), found from the figures
    on the page image (see bookcap/figures.py): moved from `lines` to `figure_lines` like soft ones, marked
    "in_figure". Returns the number moved."""
    from PIL import Image

    from . import figures

    with Image.open(image_path) as im:
        moved = figures.figure_lines_to_move(ocr, im)
    if moved:
        ids = {id(ln) for ln in moved}
        ocr["lines"] = [ln for ln in ocr.get("lines", []) if id(ln) not in ids]
        for ln in moved:
            ln["in_figure"] = True
        ocr.setdefault("figure_lines", []).extend(moved)
    return len(moved)


def cover_meta(ocr: dict, known_title: str = "", known_author: str = "") -> dict:
    """Title and author as printed on a cover page (a picture with no reader text), read from its OCR.
    The title is the cover's lines whose words all belong to the known title (in top-to-bottom order),
    the author is the line that matches the known author. With nothing on record it lists the cover's
    lines, largest type first. Also says whether the cover agrees with the title and author on record."""
    from difflib import SequenceMatcher

    def norm(t):
        return " ".join(re.findall(r"[a-z0-9]+", (t or "").replace("&", " and ").translate(_LOOKALIKE).lower()))

    title = re.sub(r"\s*\([^)]*\)\s*$", "", known_title or "")  # "(links v3)": a workspace label
    lines = sorted([ln for ln in ocr.get("lines", []) if (ln.get("text") or "").strip()], key=lambda ln: ln["box"][1])
    if not lines:
        return {}
    out: dict = {}
    author_line = None
    if known_author:
        best = max(lines, key=lambda ln: SequenceMatcher(None, norm(ln["text"]), norm(known_author)).ratio())
        if SequenceMatcher(None, norm(best["text"]), norm(known_author)).ratio() >= 0.8:
            author_line = best
    if author_line:
        out["author"] = author_line["text"].strip()
    rest = [ln for ln in lines if ln is not author_line]
    tw = set(norm(title).split())
    if not tw:
        # nothing on record to recognise: keep the cover's lines, largest type first, for a person to read
        out["lines"] = [ln["text"].strip() for ln in sorted(lines, key=lambda ln: -ln["box"][3])[:8]]
        return out
    t_lines = [ln for ln in rest if norm(ln["text"]) and set(norm(ln["text"]).split()) <= tw]
    if t_lines:
        out["title"] = " ".join(ln["text"].strip() for ln in t_lines)
        last = max(rest.index(ln) for ln in t_lines)
        nxt = rest[last + 1] if last + 1 < len(rest) else None
        if nxt is not None and len(norm(nxt["text"]).split()) >= 3 and not set(norm(nxt["text"]).split()) <= tw:
            out["subtitle"] = nxt["text"].strip()
    if title:
        out["title_matches_record"] = bool(t_lines) and set(norm(out.get("title", "")).split()) >= tw
    if known_author:
        out["author_matches_record"] = (
            author_line is not None
            and SequenceMatcher(None, norm(out.get("author", "")), norm(known_author)).ratio() >= 0.8
        )
    return out


def _is_check_mark(ink) -> bool:
    """A tick, not a slash: the lowest ink sits inside the mark (a V), and both arms rise from it."""
    import numpy as np

    cols = [np.where(ink[:, c])[0] for c in range(ink.shape[1])]
    low = [int(c[-1]) if len(c) else -1 for c in cols]
    xs = [i for i, v in enumerate(low) if v >= 0]
    if len(xs) < 5:
        return False
    i_min = max(xs, key=lambda i: low[i])
    span = xs[-1] - xs[0]
    pos = (i_min - xs[0]) / max(1, span)
    return (
        0.12 <= pos <= 0.6
        and low[xs[0]] <= low[i_min] - max(3, 0.1 * ink.shape[0])
        and low[xs[-1]] < low[i_min] - 0.4 * ink.shape[0]
    )


def fix_line_edges(ocr: dict, image_path) -> int:
    """Marks at the ends of a line that OCR drops or misreads:
    - a tick at the start of a line read as "/" ("\u2713 TREATMENTS THAT WORK");
    - a comma or full stop right after the last word, against the margin ("For example,");
    - the dash before a quotation's source, dropped ("\u2014CHOICE") or read as a hyphen ("- Nature");
    - a stray one-pixel bullet. Returns the number of lines changed."""
    import numpy as np
    from PIL import Image

    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L")).astype(np.int16)
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    lines = [ln for ln in ocr.get("lines", []) if ln.get("box") and ln.get("words")]
    n = 0

    def crop(x0, y0, x1, y1):
        return g[max(0, int(y0 * sy)) : max(0, int(y1 * sy)), max(0, int(x0 * sx)) : max(0, int(x1 * sx))]

    def free(x0, y0, x1, y1, me):
        return not any(
            o is not me
            and o["box"][0] < x1
            and o["box"][0] + o["box"][2] > x0
            and o["box"][1] < y1
            and o["box"][1] + o["box"][3] > y0
            for o in lines
        )

    for ln in lines:
        changed = False
        words = ln["words"]
        junk = [w for w in words if w["box"][2] * w["box"][3] < 4 and not re.search(r"\w", w["text"])]
        if junk and len(junk) < len(words):
            words[:] = [w for w in words if w not in junk]
            changed = True
        x, y, w, h = ln["box"]
        first = words[0]
        # a tick read as a slash
        if first["text"] in ("/", "V", "v", "\u221a") and len(words) > 1:
            reg = crop(*first["box"][:2], first["box"][0] + first["box"][2], first["box"][1] + first["box"][3])
            if reg.size:
                bg = int(np.median(reg))
                dark, light = reg < min(150, bg - 70), reg > bg + 70
                if _is_check_mark(dark if dark.sum() >= light.sum() else light):
                    first["text"] = "\u2713"
                    changed = True
        # the dash before a source's name, read as a hyphen
        if re.match(r"^-\s*[A-Z]", " ".join(w_["text"] for w_ in words)) and len(words) <= 7:
            if first["text"] == "-" and len(words) > 1:
                nxt = words[1]
                nxt["box"] = [
                    first["box"][0],
                    min(first["box"][1], nxt["box"][1]),
                    nxt["box"][0] + nxt["box"][2] - first["box"][0],
                    max(first["box"][3], nxt["box"][3]),
                ]
                nxt["text"] = "\u2014" + nxt["text"]
                words.pop(0)
            else:
                first["text"] = "\u2014" + first["text"][1:]
            changed = True
        xh = ln.get("x_height") or 0.45 * h
        base = ln.get("baseline") or (y + 0.8 * h)
        # a dash dropped before the first word: a thin bar at the middle of the small letters
        if not re.match(r"^[\u2014\u2013-]", words[0]["text"]):
            lx0 = x - 2.6 * xh
            if free(lx0, y, x - 1, y + h, ln):
                reg = crop(lx0, y, x - 1, y + h)
                if reg.size:
                    ink = reg < 140
                    rr = np.where(ink.any(axis=1))[0]
                    cc = np.where(ink.any(axis=0))[0]
                    if len(rr) and len(cc):
                        bh, bw = (rr[-1] + 1 - rr[0]) / sy, (cc[-1] + 1 - cc[0]) / sx
                        mid = y + (rr[0] + rr[-1] + 1) / 2.0 / sy
                        if (
                            bh <= 0.3 * xh
                            and bw >= 1.2 * xh
                            and abs(mid - (base - 0.45 * xh)) <= 0.4 * xh
                            and ink[rr[0] : rr[-1] + 1].mean() > 0.5
                        ):
                            bx0 = lx0 + cc[0] / sx
                            words.insert(0, {"text": "\u2014", "box": [bx0, y, x - bx0, h]})
                            words[0]["text"] = "\u2014" + words[1]["text"]
                            words[0]["box"][2] = words[1]["box"][0] + words[1]["box"][2] - bx0
                            words.pop(1)
                            changed = True
        # a comma or full stop dropped after the last word
        last = words[-1]
        if re.search(r"[A-Za-z]$", last["text"]):
            ex = last["box"][0] + last["box"][2]
            if free(ex + 1, y, ex + 0.8 * xh, y + h, ln):
                reg = crop(ex, y, ex + 0.8 * xh, y + 1.3 * h)
                if reg.size:
                    ink = reg < 140
                    cc = np.where(ink.any(axis=0))[0]
                    # the mark is separate from the last letter: blank columns first
                    if len(cc) and cc[0] >= 1:
                        sub = ink[:, cc[0] :]
                        rr = np.where(sub.any(axis=1))[0]
                        cc2 = np.where(sub.any(axis=0))[0]
                        top, bot = y + rr[0] / sy, y + (rr[-1] + 1) / sy
                        bw = (cc2[-1] + 1) / sx
                        if bw <= 0.45 * xh and top >= base - 0.5 * xh and bot - top <= 1.0 * xh:
                            mark = "," if bot > base + 0.2 * xh else "."
                            last["text"] += mark
                            last["box"][2] = ex + (cc[0] + cc2[-1] + 1) / sx - last["box"][0]
                            changed = True
        if changed:
            ln["text"] = " ".join(w_["text"] for w_ in words)
            x0 = min(w_["box"][0] for w_ in words)
            x1 = max(w_["box"][0] + w_["box"][2] for w_ in words)
            ln["box"] = [x0, y, x1 - x0, h]
            n += 1
    return n


def measure_baselines(ocr: dict, image_path) -> int:
    """Each line's baseline and x-height, read from its ink: the densest run of rows in the line's box is
    the body of its small letters, which ends on the baseline. OCR boxes move with the letters (a line
    with descenders reaches lower, a box can take in the next line's ascenders), so a selection band
    placed by the box sits higher or lower on the text from line to line; the baseline doesn't move.
    Stores line["baseline"] and line["x_height"] (page units). Returns the number of lines measured."""
    import numpy as np
    from PIL import Image

    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    n = 0
    hs = sorted(ln["box"][3] for ln in ocr.get("lines", []) if ln.get("box"))
    med_h = hs[len(hs) // 2] if len(hs) >= 5 else 0.0
    for ln in ocr.get("lines", []):
        if not ln.get("box"):
            continue
        x, y, w, h = ln["box"]
        r0, r1 = max(0, int((y - 0.15 * h) * sy)), min(g.shape[0], int((y + 1.1 * h) * sy))
        c0, c1 = max(0, int(x * sx)), min(g.shape[1], int((x + w) * sx))
        if r1 - r0 < 4 or c1 - c0 < 4:
            continue
        reg = g[r0:r1, c0:c1].astype(np.int16)
        bg = int(np.median(reg))
        # ink is what stands out from the line's own background: dark letters on paper, or light letters
        # on a dark panel (a heading reversed out of a grey tab)
        dark, light = reg < min(150, bg - 70), reg > bg + 70
        ink = dark if dark.sum() >= light.sum() else light
        cnt = ink.sum(axis=1)
        # a row that is mostly another background (the paper past the edge of a tab) is not letters
        cnt[(np.abs(reg - bg) <= 40).mean(axis=1) < 0.15] = 0
        pk = cnt.max()
        if pk < 3:
            continue
        hot = cnt >= 0.45 * pk
        runs, st = [], None
        for i, v in enumerate(hot):
            if v and st is None:
                st = i
            elif not v and st is not None:
                runs.append((st, i))
                st = None
        if st is not None:
            runs.append((st, len(hot)))
        # the body nearest where this line's baseline should be: a box that takes in a drop cap spans two
        # rows of text, and the row above it has a body just as long (a line "after the storm..."
        # was given the line above's baseline, and its words were laid among that line's)
        a, b = max(runs, key=lambda r: r[1] - r[0])
        if med_h and h >= 1.6 * med_h:
            top = b - a
            expect = (y + 0.75 * h) * sy - r0
            a, b = min((r for r in runs if r[1] - r[0] >= 0.7 * top), key=lambda r: abs(r[1] - expect))
        xh = (b - a) / sy
        if xh < 0.2 * h or xh > 0.8 * h:
            continue  # no clear body of small letters (a rule, digits only)
        ln["baseline"] = (r0 + b) / sy
        ln["x_height"] = xh
        n += 1
    return n


def trim_to_ink(ocr: dict, image_path) -> int:
    """Vision sometimes pads a line's box with blank space before the first letter or after the last
    (seen on centred headings: 17-26 px), so selecting the line starts in empty space. Trim the line's
    first word's left edge and last word's right edge to where its ink begins and ends. Only shrinks.
    Returns the number of lines trimmed."""
    import numpy as np
    from PIL import Image

    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L")).astype(np.int16)
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    n = 0
    for ln in ocr.get("lines", []):
        words = ln.get("words") or []
        if not ln.get("box") or not words:
            continue
        x, y, w, h = ln["box"]
        x0, x1 = max(0, int(x * sx)), min(g.shape[1], int((x + w) * sx))
        band = g[max(0, int(y * sy)) : int((y + h) * sy), x0:x1]
        if band.size == 0:
            continue
        lo, hi = int(band.min()), int(band.max())
        if hi - lo < 60:
            continue
        cols = np.where((band < lo + 0.5 * (hi - lo)).any(axis=0))[0]
        if not len(cols):
            continue
        left, right = (x0 + cols[0]) / sx, (x0 + cols[-1] + 1) / sx
        if right - left < 0.6 * w:
            continue  # most of the box is "empty": a thin glyph (a "1") or faint ink, not padding
        changed = False
        fw = words[0]["box"]
        if left - fw[0] > 2 and left < fw[0] + fw[2]:
            fw[2] -= left - fw[0]
            fw[0] = left
            changed = True
        lw = words[-1]["box"]
        if lw[0] + lw[2] - right > 2 and right > lw[0]:
            lw[2] = right - lw[0]
            changed = True
        if changed:
            ln["box"] = [words[0]["box"][0], y, words[-1]["box"][0] + words[-1]["box"][2] - words[0]["box"][0], h]
            n += 1
    return n


# --- words corrected from the reader's own text -------------------------------------------------------

_RT_CLEAN = str.maketrans({"­": None, "​": None, " ": " ", " ": " ", " ": " ", " ": " "})
_RT_QUOTES = set("\"'“”‘’—–")


def _rt_tokens(s: str) -> list[str]:
    import unicodedata

    return re.findall(r"\S+", unicodedata.normalize("NFKC", (s or "").translate(_RT_CLEAN)))


def _rt_style(t: str) -> str:
    return (
        t.replace("’", "'")
        .replace("‘", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("—", "-")
        .replace("–", "-")
        .replace("′", "'")
    )


def _rt_core(s: str) -> str:
    return re.sub(r"^[^\w]+|[^\w]+$", "", s)


def _rt_lev(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def reader_word(ocr_word: str, reader: str, anchored: bool = False) -> str | None:
    """The reader's word in place of OCR's when OCR misread it ("Fabrenheit", "tound", "L" for "8",
    "18-80" for "78-80", a dash read as a hyphen, curly quotes dropped); None to leave OCR's word. Never
    drops a stop or other mark OCR read, never glues on a note number the page sets apart ("Roy" / "6Roy",
    "nature." / "nature.3"), never takes a word that differs by more than two letters."""
    x, y = ocr_word, reader
    if x == y:
        return None
    if re.search(r"[-\u00ad]$", x) and not re.search(r"[-\u2014\u2013]$", y):
        return None  # half a word broken at the line's end ("shad-" / "shadow.")
    sx, sy = _rt_style(x), _rt_style(y)
    if sx == sy:
        return y if "-" in x and ("—" in y or "–" in y) else None
    cx, cy = _rt_core(sx), _rt_core(sy)
    if not cx or not cy:
        return None
    if cx == cy:
        extra, lost = set(y) - set(x), set(x) - set(y)
        return y if extra and extra <= _RT_QUOTES and not (lost - _RT_QUOTES - {";", ":"}) else None
    words_x = bool(re.search(r"[^\W\d_]", cx))
    if words_x and (
        (cx in cy and re.fullmatch(r"\d+", cy.replace(cx, "", 1)))
        or (cy in cx and re.fullmatch(r"\d+", cx.replace(cy, "", 1)))
    ):
        return None
    if words_x and re.sub(r"\d+$", "", cx) == re.sub(r"\d+$", "", cy):
        return None

    def tail(t):
        return re.sub(r"[\W\d_]+$", "", t)

    if tail(cx) == tail(cy) and re.search(r"\d\W*$", cy) and not re.search(r"\d\W*$", cx):
        return None
    if (cy.startswith(cx) and re.match(r"[\W_]+[^\W_]", cy[len(cx) :])) or (
        cy.endswith(cx) and re.search(r"[^\W_][\W_]+$", cy[: -len(cx)])
    ):
        return None  # the next word joined on ("1." / "1.I", "losers" / "losers\u2014a"), not "(ames" / "(James"
    if (cx.isdigit() and not re.search(r"\d", cy) or cy.isdigit() and not re.search(r"\d", cx)) and len(cx) != len(cy):
        return None  # a number for a word ("3" / "To")
    if (
        cx.startswith(cy)
        and len(cx) > len(cy)
        and re.search(r"[^\W_]", cx[len(cy) :])
        and not (cx[len(cy) :] in ("i", "I", "l") and set(y) & set("\u201d\u2019\"')]"))
    ):
        # (OCR has more than the reader there: "1x2" / "1"; but its "i" for a closing quote, "talki" / "talk.\u201d",
        # or its "l" for a closing bracket, "inactivel," / "[inactive],", is a misread)
        return None  # (OCR has more than the reader there: "1x2" / "1")
    # (compared letter for letter, apostrophes aside: "Tve" / "I've")
    lx, ly = re.sub(r"['\u2019]", "", cx), re.sub(r"['\u2019]", "", cy)
    if _rt_lev(lx, ly) > 2:
        return None
    import difflib

    if len(ly) >= 4 and difflib.SequenceMatcher(None, lx, ly).ratio() < 0.6:
        return None
    if len(cx) == 1 and len(cy) == 1 and cx.isalpha() == cy.isalpha() and not anchored:
        return None  # one letter for another: only with the text either side matching
    return y


def correct_from_reader_text(ocr: dict, page_text, image_path=None) -> list[dict]:
    """Words OCR misread, corrected from the reader's own text of the same screen (Apple Books captures):
    OCR's words and the reader's are aligned in order, and a word is replaced only where the text either
    side of it matches (or it ends the page's text), and only as `reader_word` allows. Boxes are kept.
    Words OCR skipped between two lines are not put onto either when the page (`image_path`) shows a line
    of ink of their own between them: fill_gap_lines sets them there. Returns the corrections made
    ({"from", "to"})."""
    import difflib

    if not page_text:
        return []
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s))]
    # the line's text and its words say the same first: repairs made to the text (quotes, glyphs) go into
    # the words, which the PDF's text layer is drawn from; the reader's text then has the last word
    for line in ocr.get("lines", []):
        toks = _rt_tokens(line.get("text", ""))
        if line.get("words") and len(line["words"]) == len(toks):
            # (small edits only, word by word: a text that says something else altogether is a slip of an
            # earlier step, and the words, which sit where the page prints them, are kept)
            if all(
                w.get("text", "") == t or _rt_lev(_rt_style(w.get("text", "")), _rt_style(t)) <= 2
                for w, t in zip(line["words"], toks, strict=False)
            ):
                for w, t in zip(line["words"], toks, strict=False):
                    w["text"] = t
    start_words = {id(ln): [w.get("text", "") for w in ln.get("words") or []] for ln in ocr.get("lines", [])}
    slots = []  # (line, word index or None, token index in the line's text)
    A = []
    for line in ocr.get("lines", []):
        words = line.get("words") or []
        if words and len(words) == len(_rt_tokens(line.get("text", ""))):
            for k, w in enumerate(words):
                slots.append((line, k, None))
                A.append(w.get("text", ""))
        else:
            for k, t in enumerate(_rt_tokens(line.get("text", ""))):
                slots.append((line, None, k))
                A.append(t)
    if not A or not B:
        return []
    sm = difflib.SequenceMatcher(None, [_rt_style(a) for a in A], [_rt_style(b) for b in B], autojunk=False)
    ops = sm.get_opcodes()
    pairs = []
    blocks = []
    hyfix = []
    inserts = []
    figs = re.sub(r"[\W_]", "", " ".join(ln.get("text", "") for ln in ocr.get("figure_lines", []))).lower()
    for k, (op, a0, a1, b0, b1) in enumerate(ops):
        if (
            op == "insert"
            and b1 - b0 <= 3
            and 0 < k < len(ops) - 1
            and ops[k - 1][0] == "equal"
            and ops[k + 1][0] == "equal"
        ):
            # words OCR skipped with the text either side read ("the shape of" / "the of"): the reader's
            # words go in beside their neighbour, unless they are a picture's words, kept out by design
            t = " ".join(B[b0:b1])
            key = re.sub(r"[\W_]", "", t).lower()
            if re.search(r"[A-Za-z0-9]", t) and not (key and key in figs) and key != "image":
                inserts.append((a0, t))
            continue
        if op != "replace" or max(a1 - a0, b1 - b0) > 3 or not (k > 0 and ops[k - 1][0] == "equal"):
            continue
        if a1 - a0 != b1 - b0:
            after = k + 1 >= len(ops) or ops[k + 1][0] == "equal"

            def letters(ts):
                return re.sub(r"[^A-Za-z\u00c0-\u024f]", "", "".join(ts)).lower()

            ja, jb = "".join(A[a0:a1]), " ".join(B[b0:b1])
            hy = [d for d in range(a0, a1 - 1) if re.search(r"[-\u00ad]$", A[d])]
            if after and len(hy) == 1 and a1 - a0 == b1 - b0 + 1:
                # a word broken at the line's end with a misread in it ("mutu-" "ally" "belpful." / "mutually"
                # "helpful."): compare the word whole, then put the reader's spelling back across the break
                h = hy[0]
                joined = A[:h] + [A[h][:-1] + A[h + 1]] + A[h + 2 :]
                for d in range(b1 - b0):
                    ai = a0 + d if a0 + d < h else a0 + d + 1
                    x, y = (joined[a0 + d], B[b0 + d])
                    if a0 + d == h:
                        fx = reader_word(x, y, True)
                        cut = len(A[h]) - 1
                        if (
                            fx
                            and len(fx) > cut
                            and _rt_core(_rt_style(fx))[:2].lower() == _rt_core(_rt_style(x))[:2].lower()
                        ):
                            # a compound's own hyphen at the break ("all-" "nighter" / "all-nighter") stays
                            # with the first half only, not "all-" "-nighter"
                            rest = fx[cut + 1 :] if fx[cut] in "-\u2010\u2011" else fx[cut:]
                            if rest:
                                hyfix.append((h, fx[:cut] + "-", rest))
                    else:
                        pairs.append((ai, y))
                continue
            same_line = slots[a0][0] is slots[a1 - 1][0]  # (never joined across a line break)
            if (
                after
                and same_line
                and letters(A[a0:a1]) != letters(B[b0:b1])
                and not any(re.search(r"[-\u00ad]$", t) for t in A[a0:a1])
                and (
                    difflib.SequenceMatcher(None, _rt_style(ja), _rt_style(jb.replace(" ", ""))).ratio() >= 0.75
                    or _rt_lev(letters(A[a0:a1]), letters(B[b0:b1])) <= 2
                )
            ):  # ("Hater" / "I later")
                blocks.append((a0, a1, B[b0:b1]))  # OCR split or joined words wrongly ("okayiDe" / "okay.\u201d De")
            else:
                pairs.append((a0, B[b0]))  # ("Mark, L ABCDEF..." / "Mark, 8"): the first word only
            continue
        if not (k + 1 >= len(ops) or ops[k + 1][0] in ("equal", "delete", "insert")):
            continue
        pairs.extend((a0 + d, B[b0 + d], True) for d in range(a1 - a0))
    made = []
    touched = set()
    for pr in pairs:
        ai, y = pr[0], pr[1]
        new = reader_word(A[ai], y, len(pr) > 2 and pr[2])
        if not new:
            continue
        line, wi, ti = slots[ai]
        if wi is not None:
            line["words"][wi]["text"] = new
        else:
            toks = _rt_tokens(line.get("text", ""))
            toks[ti] = new
            line["text"] = " ".join(toks)
        touched.add(id(line))
        made.append({"from": A[ai], "to": new})
    # inserted words must fit on their line: a table's row is one line of the reader's text but separate
    # cells to OCR, and "Company A 5.67 10.54" was put into the 64 px cell that holds "0.69"
    per = sorted(
        ln["box"][2] / len(ln.get("text", ""))
        for ln in ocr.get("lines", [])
        if ln.get("box") and len(ln.get("text", "")) >= 10
    )
    per_char = per[len(per) // 2] if per else 0.0

    def fits(line, t) -> bool:
        if not per_char or not line.get("box"):
            return True
        n = len(" ".join(w.get("text", "") for w in line["words"]) if line.get("words") else line.get("text", ""))
        return line["box"][2] / max(1, n + 1 + len(t)) >= 0.6 * per_char

    gray = None
    if image_path is not None and inserts:
        try:
            import numpy as np

            with Image.open(image_path) as im:
                gray = np.asarray(im.convert("L"))
        except Exception:
            gray = None

    def own_line_between(a, b) -> bool:
        # an index's one-word entry ("problem") OCR skipped between two entries it read: a printed line of
        # its own sits in the room between the two lines' boxes (a line's height of room, with ink in it)
        if gray is None or not a.get("box") or not b.get("box"):
            return False
        sx_ = gray.shape[1] / float(ocr.get("width") or gray.shape[1])
        sy_ = gray.shape[0] / float(ocr.get("height") or gray.shape[0])
        ax_, bx_ = a["box"], b["box"]
        lh_ = min(ax_[3], bx_[3])
        y0_, y1_ = int((ax_[1] + ax_[3]) * sy_), int(bx_[1] * sy_)
        if y1_ - y0_ < 0.6 * lh_ * sy_ or y1_ - y0_ > 4 * lh_ * sy_:
            return False  # (no room, or a heading's or a picture's space, not a skipped line)
        if min(ax_[0] + ax_[2], bx_[0] + bx_[2]) - max(ax_[0], bx_[0]) < 0.5 * min(ax_[2], bx_[2]):
            return False  # (not one column: a folio above a chapter's first line)
        x0_, x1_ = int(min(ax_[0], bx_[0]) * sx_), int(max(ax_[0] + ax_[2], bx_[0] + bx_[2]) * sx_)
        if x1_ - x0_ < 2:
            return False
        for o_ in ocr.get("lines", []):
            ob = o_.get("box")
            if o_ is a or o_ is b or not ob:
                continue
            if (
                ob[1] < bx_[1]
                and ob[1] + ob[3] > ax_[1] + ax_[3]
                and ob[0] < max(ax_[0] + ax_[2], bx_[0] + bx_[2])
                and ob[0] + ob[2] > min(ax_[0], bx_[0]) - lh_
            ):
                return False  # (another line reaches into the room: a drop cap beside the two)
        inked_ = ((gray[y0_:y1_, x0_:x1_] < 140).sum(axis=1) > 0.02 * (x1_ - x0_)).sum()
        return inked_ >= 0.4 * lh_ * sy_

    for a0, t in inserts:
        # beside the word before, on its line; at a line's start (a paragraph's "\u201cI" beside a drop
        # cap), before the word that follows
        prev_line = slots[a0 - 1][0] if a0 > 0 else None
        nxt = slots[a0] if a0 < len(slots) else None
        host = (
            nxt[0]
            if nxt is not None and (prev_line is None or prev_line is not nxt[0])
            else (slots[a0 - 1][0] if a0 > 0 else None)
        )
        if host is None or not fits(host, t):
            continue
        # (only words fill_gap_lines can set: a page range alone, "117-29.", stays beside its neighbour)
        if (
            prev_line is not None
            and nxt is not None
            and prev_line is not nxt[0]
            and re.search(r"[A-Za-z]", t)
            and own_line_between(prev_line, nxt[0])
        ):
            continue
        if nxt is not None and (prev_line is None or prev_line is not nxt[0]):
            line, wi, ti = nxt
            if wi is not None:
                line["words"][wi]["text"] = t + " " + line["words"][wi]["text"]
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = t + " " + toks[ti]
                line["text"] = " ".join(toks)
        else:
            line, wi, ti = slots[a0 - 1]
            if wi is not None:
                line["words"][wi]["text"] = line["words"][wi]["text"] + " " + t
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = toks[ti] + " " + t
                line["text"] = " ".join(toks)
        touched.add(id(line))
        made.append({"from": "", "to": t})
    for h, first, second in hyfix:
        if (first, second) == (A[h], A[h + 1]):
            continue
        for ai, t in ((h, first), (h + 1, second)):
            if t == A[ai]:
                continue
            line, wi, ti = slots[ai]
            if wi is not None:
                line["words"][wi]["text"] = t
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = t
                line["text"] = " ".join(toks)
            touched.add(id(line))
        made.append({"from": A[h] + " " + A[h + 1], "to": first + " " + second})
    for a0, a1, bb in blocks:
        # the reader's words over OCR's: one each, the rest with the last; OCR's leftover words emptied
        n = a1 - a0
        new = bb[: n - 1] + [" ".join(bb[n - 1 :])] if len(bb) >= n else bb + [""] * (n - len(bb))
        for d, t in enumerate(new):
            line, wi, ti = slots[a0 + d]
            if wi is not None:
                line["words"][wi]["text"] = t
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = t
                line["text"] = " ".join(x for x in toks if x)
            touched.add(id(line))
        made.append({"from": " ".join(A[a0:a1]), "to": " ".join(bb)})
    for line in ocr.get("lines", []):
        if line.get("words") and any(w.get("text") == "" for w in line["words"]):
            line["words"] = [w for w in line["words"] if w.get("text") != ""]
            split_spaced_words(line)
            if id(line) in touched:
                relay_words(line)
            line["text"] = " ".join(w.get("text", "") for w in line["words"])
            continue
        if line.get("words"):
            split_spaced_words(line)
            was, now = start_words.get(id(line), []), [w.get("text", "") for w in line["words"]]
            changed_n = sum(1 for a_, b_ in zip(was, now, strict=False) if a_ != b_)
            if id(line) in touched and (len(was) != len(now) or (changed_n >= 2 and changed_n > 0.3 * len(now))):
                relay_words(line)  # mostly other words now: OCR's boxes were sized for those
            joined = " ".join(w.get("text", "") for w in line["words"])
            if joined != line.get("text"):
                line["text"] = joined
                if id(line) in touched:
                    line.setdefault("repairs", []).append({"kind": "reader_text"})
    return made


def _rows_left_to_right(lines: list[dict]) -> list[dict]:
    """OCR's lines in the order the reader's text runs: lines OCR listed one after another on the same row
    (a table's cells, read date, position, number, name) put left to right, so each cell meets its own
    words ("5", "Jan Novak", "Mar. 3, 1990", "Defense"). Only rows of three cells or more: a speaker's
    label in the margin beside its line ("Thera-" / "pist:") keeps OCR's order. Lines a row apart keep OCR's
    order."""
    hs = sorted(ln["box"][3] for ln in lines if ln.get("box"))
    if not hs:
        return lines
    mh = hs[len(hs) // 2]
    out, run = [], []

    def mid(ln):
        return ln["box"][1] + ln["box"][3] / 2

    for ln in lines:
        if run and ln.get("box") and run[0].get("box") and abs(mid(ln) - mid(run[0])) <= 0.5 * mh:
            run.append(ln)
            continue
        out += sorted(run, key=lambda q: q["box"][0]) if len(run) > 2 else run
        run = [ln]
    out += sorted(run, key=lambda q: q["box"][0]) if len(run) > 2 else run
    return out


_RT_QSTYLE = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "′": "'", "«": '"', "»": '"'})


def _rt_punctuated(x: str, y: str) -> str:
    """OCR's word `x` with the reader's punctuation round it, where the reader's word `y` is the same word
    (the same letters, capitals aside) carrying marks OCR lost: a sentence's stop ("online" / "online."),
    its question mark, a closing quote ("massacre\"" / "massacre.\""). OCR's letters stay (small capitals,
    a note number). Only marks are added, never taken away: the reader's text drops the stop of a paragraph
    carried over to the next page, and OCR's mark is the page's. Returns `x` when nothing is to be added."""
    if "\ufffc" in y:
        return x
    m_x = re.fullmatch(r"(\W*)(.*?\w)(\W*)", x)
    m_y = re.fullmatch(r"(\W*)(.*?\w)(\W*)", y)
    if not m_x or not m_y or m_x.group(2).lower() != m_y.group(2).lower():
        return x
    import collections

    for g in (1, 3):
        have = collections.Counter(m_x.group(g).translate(_RT_QSTYLE))
        want = collections.Counter(m_y.group(g).translate(_RT_QSTYLE).replace("-", ""))
        if have - want:
            return x  # OCR has a mark the reader's word lacks: the page's, kept as read
    if re.search(r"[()\[\]]", m_y.group(1) + m_y.group(3)) and not re.search(r"[()\[\]]", m_x.group(1) + m_x.group(3)):
        return x  # a bracket OCR did not see: the reader's word is another one (a label)
    lead = m_y.group(1) if len(m_y.group(1).translate(_RT_QSTYLE)) > len(m_x.group(1)) else m_x.group(1)
    trail = m_y.group(3) if len(m_y.group(3).translate(_RT_QSTYLE)) > len(m_x.group(3)) else m_x.group(3)
    if "-" in m_y.group(3) or "­" in m_y.group(3):
        trail = m_x.group(3)
    # (guillemets OCR read for the page's curly quotes, "And?»": the reader's quotes)
    if re.search("[«»]", m_x.group(1)) and m_x.group(1).translate(_RT_QSTYLE) == m_y.group(1).translate(_RT_QSTYLE):
        lead = m_y.group(1)
    if re.search("[«»]", m_x.group(3)) and m_x.group(3).translate(_RT_QSTYLE) == m_y.group(3).translate(_RT_QSTYLE):
        trail = m_y.group(3)
    return lead + m_x.group(2) + trail


def _rt_other_number(x: str, y: str) -> bool:
    """OCR read a number and the reader's word in its place is a different number: a table's rows met out
    of step (rank "29" given to the row above), not a misread, for print's digits read true. OCR's stays."""
    if x[-1:] in ".,;:" and y.startswith(x) and y[len(x) :].isdigit() and len(y) - len(x) <= 3:
        return False  # the same number with its note number, which OCR missed ("1931." / "1931.8")
    cx, cy = re.sub(r"[^\w.,]", "", x).strip(".,"), re.sub(r"[^\w.,]", "", y).strip(".,")
    # (the same count of digits: "1975-" / "19752" is the year and its note number, which the reader has)
    return (
        bool(re.fullmatch(r"[\d.,]+", cx) and re.fullmatch(r"[\d.,]+", cy))
        and cx != cy
        and len(re.sub(r"\D", "", cx)) == len(re.sub(r"\D", "", cy))
    )


def _rt_glued_note(x: str, y: str) -> str | None:
    """The note number the reader's text runs into a note's first word ("45Wikiquote," for OCR's
    "Wikiquote,"), or None."""
    g = re.fullmatch(r"(\d{1,3})(\D.*)", y)
    return g.group(1) if g and _rt_core(x) and _rt_core(g.group(2)).lower() == _rt_core(x).lower() else None


def _rt_benign(x: str, y: str) -> bool:
    """OCR's word and the reader's differ only in what the page prints otherwise: capitals (small caps,
    "SOCIAL" / "social"), a note number the page sets apart ("event." / "event.79", "world." /
    "world.V"), or quote style."""
    cx, cy = _rt_core(_rt_style(x)), _rt_core(_rt_style(y))
    if cx.lower() == cy.lower():
        return True
    m = re.fullmatch(r"(.*?\w[.,;:!?)\]”’\"']+)(\d{1,3})", x)
    if m and _rt_core(_rt_style(m.group(1))).lower() == cy.lower():
        return True  # OCR's note number after the stop, which the reader's text leaves out

    def strip(t):
        return re.sub(r"(?:\d+|[IVXivx]+)$", "", re.sub(r"[\W_]+$", "", t))

    if cx and strip(cy) and (strip(cy) == cx or strip(cy) == strip(cx)) and cy != cx:
        return bool(re.search(r"(\d+|[IVXivx]+)$", cy)) and len(cy) > len(cx)
    return False


def split_spaced_words(line: dict) -> int:
    """A word box that now holds several words (a correction put "I later" where OCR read "Hater", or a
    skipped word beside its neighbour) becomes one box per word, the box shared out by letter count, so
    each word is drawn where the page shows it. Returns the number of boxes split."""
    out, n = [], 0
    for w in line.get("words") or []:
        parts = (w.get("text") or "").split()
        if len(parts) <= 1 or not w.get("box"):
            out.append(w)
            continue
        x, y, bw, bh = w["box"]
        total = sum(len(p_) for p_ in parts) + (len(parts) - 1)
        at = x
        for _k, p_ in enumerate(parts):
            width = bw * len(p_) / max(1, total)
            out.append(
                {**{kk: vv for kk, vv in w.items() if kk not in ("text", "box")}, "text": p_, "box": [at, y, width, bh]}
            )
            at += width + bw / max(1, total)
        n += 1
    if n:
        line["words"] = out
    return n


def relay_words(line: dict) -> None:
    """The line's word boxes laid out afresh across the line, each as wide as its share of the letters
    (a line whose words were mostly replaced: OCR's boxes were for other words)."""
    ws = [w for w in line.get("words") or [] if w.get("box")]
    if not ws:
        return
    x0 = min(w["box"][0] for w in ws)
    x1 = max(w["box"][0] + w["box"][2] for w in ws)
    if line.get("box") and x1 - x0 < 0.5 * line["box"][2]:
        # words not placed yet (a line set from the reader's text, its words at the line's start): the
        # line's own box is their span
        x0, x1 = line["box"][0], line["box"][0] + line["box"][2]
    y, h = line["box"][1], line["box"][3]
    total = sum(len(w.get("text", "")) for w in ws) + (len(ws) - 1)
    unit = (x1 - x0) / max(1, total)
    at = x0
    for w in ws:
        width = unit * len(w.get("text", ""))
        w["box"] = [at, y, width, h]
        at += width + unit


def reconcile_lines(ocr: dict, page_text) -> list[dict]:
    """Each OCR line of the page's text set to the reader's own words for it (Apple Books captures): the
    reader's text is aligned to OCR's in order, a line's share of it is what lies between the last word
    matched on the lines before and the first matched on the lines after, and the line takes it where
    the two agree well enough (half its words matched, or, for a line OCR garbled whole, a line between
    two matched lines of about the same length). A word broken at the line's end keeps its break; a note
    number, small capitals and quote style stay as the page prints them; picture placeholders are
    skipped. Boxes are kept: the reader's words go into OCR's words in order. Returns the lines changed."""
    import difflib

    if not page_text:
        return []
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s)) if w not in ("Image", "￼")]
    lines = [
        ln for ln in ocr.get("lines", []) if ln.get("words") and len(ln["words"]) == len(_rt_tokens(ln.get("text", "")))
    ]
    if not lines or not B:
        return []
    lines = _rows_left_to_right(lines)
    # notes' numbers OCR read apart, in the margin, as lines of their own ("45" beside "Wikiquote, …")
    margin_nums = [
        (_rt_core(ln["text"]), ln["box"][1] + ln["box"][3] / 2, ln["box"][3])
        for ln in lines
        if ln.get("box") and re.fullmatch(r"\d{1,3}", _rt_core(ln.get("text", "")))
    ]

    def beside(num, ln):
        return (
            num is not None
            and bool(ln.get("box"))
            and any(
                n_ == num and abs(m_ - (ln["box"][1] + ln["box"][3] / 2)) <= max(h_, ln["box"][3])
                for n_, m_, h_ in margin_nums
            )
        )

    A, owner = [], []
    for li, ln in enumerate(lines):
        for w in ln["words"]:
            A.append(w.get("text", ""))
            owner.append(li)
    sm = difflib.SequenceMatcher(None, [_rt_style(a) for a in A], [_rt_style(b) for b in B], autojunk=False)
    amap = [None] * len(A)
    only_ocr = [False] * len(A)  # words on the page the reader's text doesn't have (a running head)
    for op, a0, a1, b0, _b1 in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                amap[a0 + d] = b0 + d
        elif op == "delete":
            for d in range(a1 - a0):
                only_ocr[a0 + d] = True
    hs = sorted(ln["box"][3] for ln in lines if ln.get("box"))
    med_h = hs[len(hs) // 2] if hs else 0
    starts = []
    k = 0
    for ln in lines:
        starts.append(k)
        k += len(ln["words"])
    starts.append(len(A))
    first = [
        next((amap[j] for j in range(starts[li], starts[li + 1]) if amap[j] is not None), None)
        for li in range(len(lines))
    ]
    last = [
        next((amap[j] for j in range(starts[li + 1] - 1, starts[li] - 1, -1) if amap[j] is not None), None)
        for li in range(len(lines))
    ]
    changed = []
    for li, ln in enumerate(lines):
        n = len(ln["words"])
        anch = sum(1 for j in range(starts[li], starts[li + 1]) if amap[j] is not None)
        prev = next((last[q] for q in range(li - 1, -1, -1) if last[q] is not None), None)
        nxt = next((first[q] for q in range(li + 1, len(lines)) if first[q] is not None), None)
        # (with nothing matched before the line, its share reaches back as many words as it has before its
        # first match: "Tpainted the whole ..." / "I painted the whole ..."; likewise after its last)
        lead = next((j - starts[li] for j in range(starts[li], starts[li + 1]) if amap[j] is not None), 0)
        trail = next(
            (starts[li + 1] - 1 - j for j in range(starts[li + 1] - 1, starts[li] - 1, -1) if amap[j] is not None), 0
        )

        def letters_of(ts):
            return re.sub(r"[^\w]", "", "".join(ts)).lower()

        def reach(fixed, ocr_part, back):
            # how far the share reaches past the line's last match: the reader's words whose letters best
            # match what OCR read there ("Thiked" / "I" "hiked"), at most two words more
            if not ocr_part:
                return fixed
            want = letters_of(ocr_part)
            best = None
            for extra in range(0, 3):
                k_ = len(ocr_part) + extra
                cand = B[max(0, fixed - k_) : fixed] if back else B[fixed : fixed + k_]
                cost = (
                    _rt_lev(want, letters_of(cand)) if abs(len(want) - len(letters_of(cand))) <= 2 else 9,
                    abs(len(want) - len(letters_of(cand))),
                )
                if best is None or cost < best[0]:
                    best = (cost, k_)
            k_ = best[1] if best[0][0] <= 2 else len(ocr_part)
            return max(0, fixed - k_) if back else min(len(B), fixed + k_)

        lo = (
            (prev + 1)
            if prev is not None
            else (
                reach(first[li], [A[j] for j in range(starts[li], starts[li] + lead)], True)
                if first[li] is not None
                else None
            )
        )
        hi = (
            nxt
            if nxt is not None
            else (
                reach(last[li] + 1, [A[j] for j in range(starts[li + 1] - trail, starts[li + 1])], False)
                if last[li] is not None
                else None
            )
        )
        if lo is None or hi is None or hi <= lo:
            continue
        if (
            nxt is None
            and last[li] is not None
            and trail == 0
            and hi < len(B)
            and all(re.fullmatch(r"[’”]+", t) for t in B[hi:])
        ):
            # the page's last line ending on a matched word, the reader's text ending with closing quotes
            # after it (a nested close, 'end.’ ”'): they are this line's
            hi = len(B)
        if anch:
            # the line's own matched words bound its share on their side when no neighbour does
            lo = min(lo, first[li])
            hi = max(hi, last[li] + 1)
        span = B[lo:hi]
        words = [w.get("text", "") for w in ln["words"]]
        # a word broken at the end of the line before, or of this line, keeps OCR's part of it
        head_fix = None
        if (
            li > 0
            and re.search(r"[-­]$", lines[li - 1]["words"][-1].get("text", ""))
            and span
            and amap[starts[li]] is None
        ):
            # the rest of a word broken at the line before ("quently" of "frequently"): its spelling from
            # the reader's word, after the part on the line before
            whole, part = span[0], lines[li - 1]["words"][-1].get("text", "")[:-1]
            rest = whole[len(part) :] if len(whole) > len(part) else ""
            # (a compound broken at its own hyphen, "second-lowest-" / "paid": the hyphen is the line
            # before's already, not the start of this line's part)
            if rest[:1] in ("-", "‐", "‑"):
                rest = rest[1:]
            first_w = ln["words"][0].get("text", "")
            if rest and rest != first_w and _rt_lev(rest.lower(), first_w.lower()) <= 1:
                head_fix = rest
            head_ok = bool(rest) and _rt_lev(rest.lower(), first_w.lower()) <= 1
            span = span[1:]
            words_from = 1
        else:
            words_from = 0
            head_ok = False
        words_to = n
        tail_fix = None
        if re.search(r"[-­]$", words[-1]) and amap[starts[li + 1] - 1] is None and span:
            # the reader's whole word for OCR's first part ("tre-" / "frequently"): the part is corrected
            # to the reader's spelling, the break kept
            whole, frag = span[-1], words[-1][:-1]
            cut = len(frag)
            if len(whole) > cut and _rt_lev(frag.lower(), whole[:cut].lower()) <= 1 and whole[:cut] != frag:
                tail_fix = whole[:cut] + "-"
            span = span[:-1]
            words_to = n - 1
        body = words[words_from:words_to]
        if head_fix or tail_fix:
            before = ln.get("text", "")
            if head_fix:
                ln["words"][0]["text"] = head_fix
            if tail_fix:
                ln["words"][-1]["text"] = tail_fix
            ln["text"] = " ".join(w.get("text", "") for w in ln["words"])
            changed.append({"from": before, "to": ln["text"]})
        if (
            not body
            and span
            and n == 1
            and words_from == 1
            and head_ok
            and not re.search(r"[-­]$", words[-1])
            and re.fullmatch(r"[’”]+(?: [’”]+)*", " ".join(span))
            and not (li + 1 < len(lines) and lines[li + 1]["words"][0].get("text", "")[:1] in "’”")
        ):
            # a line holding only the rest of a broken word ("resched-" / "ule.’") and the outer quote of
            # a nested close after it: the quote closes this line
            before = ln.get("text", "")
            ln["words"][0]["text"] = ln["words"][0].get("text", "") + " " + " ".join(span)
            ln["text"] = " ".join(w.get("text", "") for w in ln["words"])
            ln.setdefault("repairs", []).append({"kind": "reader_line"})
            changed.append({"from": before, "to": ln["text"]})
            continue
        if not body or not span:
            continue
        # a word OCR read without its line-end hyphen ("park" / next line "ing lot"): the reader's whole
        # word is not taken for it, or the line after would repeat its end
        if li + 1 < len(lines) and amap[starts[li + 1] - 1] is None and span:
            nxt_first = _rt_core(lines[li + 1]["words"][0].get("text", "")).lower()
            last_b, last_a = _rt_core(span[-1]).lower(), _rt_core(body[-1]).lower()
            # (a web address broken after a slash: "…/site/" then "newsweek/")
            if (
                last_a
                and nxt_first
                and last_b.startswith(last_a)
                and len(last_a) < len(last_b)
                and last_b[len(last_a) :].lstrip("/.-_").startswith(nxt_first[:3])
            ):
                span = span[:-1]
                body = body[:-1]
                words_to -= 1
                if not body or not span:
                    continue
        own = n - sum(1 for j in range(starts[li], starts[li + 1]) if only_ocr[j])
        ok = anch >= 1 and anch >= 0.5 * own and 0.5 <= len(span) / max(1, len(body)) <= 2
        if not ok and anch == 0 and prev is not None and nxt is not None:
            # a line OCR garbled whole (a script face, a dedication; a drop cap's lines read as one tall
            # line), between two matched lines: about as long as the printed lines it covers
            rows = max(1, round(ln["box"][3] / med_h)) if med_h and ln.get("box") else 1
            ca, cb = sum(len(x) for x in body), sum(len(x) for x in span)
            ok = 0.7 <= cb / max(1, ca) <= 1.4 * rows and len(span) <= (2 * len(body) + 2) * rows
        if not ok:
            continue
        sm2 = difflib.SequenceMatcher(None, [_rt_style(a) for a in body], [_rt_style(b) for b in span], autojunk=False)
        new = list(body)
        did = False
        for op, a0, a1, b0, b1 in sm2.get_opcodes():
            if op == "equal" or op == "delete":
                continue
            if op == "insert":
                # only between two of the line's words, and only words: at the line's ends they may be the
                # neighbouring line's, and dots spaced out (". . .") are OCR's "..." already
                t = " ".join(span[b0:b1])
                op_m = re.fullmatch(r"([’”]+(?: [’”]+)*)(?: [“‘]+)+", t)
                if (
                    a0 == len(body)
                    and op_m
                    and li + 1 < len(lines)
                    and amap[starts[li + 1]] is None
                    and not re.search(r"[^\W_]", lines[li + 1]["words"][0].get("text", ""))
                ):
                    # the next paragraph's opening quote after it ("’ ” “"), which OCR read as a mark of its
                    # own at the next line's start ("«"): that one is the next line's
                    t = op_m.group(1)
                if 0 < a0 < len(body) and re.search(r"[^\W_]", t):
                    new[a0 - 1] = new[a0 - 1] + " " + t
                    did = True
                elif (
                    a0 == len(body)
                    and words_to == n
                    and re.fullmatch(r"[’”]+(?: [’”]+)*", t)
                    and not (li + 1 < len(lines) and lines[li + 1]["words"][0].get("text", "")[:1] in "’”")
                ):
                    # the outer quote of a nested close ('end.’ ”', a no-break space between): a token of
                    # its own in the reader's text, it closes this line, never opens the next (a straight quote OCR
                    # read at the next line's start is that line's opening quote)
                    new[a0 - 1] = new[a0 - 1] + " " + t
                    did = True
                continue
            seg_a, seg_b = body[a0:a1], span[b0:b1]
            # (at the line's ends, no more words than OCR read there, unless the line on that side ends or
            # starts on a matched word, so the words between can only be this line's: "Thiked" / "I hiked")
            open_start = a0 == 0 and words_from == 0 and not (li == 0 or amap[starts[li] - 1] is not None)
            open_end = (
                a1 == len(body) and words_to == n and not (li + 1 >= len(lines) or amap[starts[li + 1]] is not None)
            )
            if (open_start or open_end) and len(seg_b) > len(seg_a):
                if len(seg_a) == 0:
                    continue
                seg_b = seg_b[-len(seg_a) :] if open_start and not open_end else seg_b[: len(seg_a)]
            if not re.search(r"[^\W_]", " ".join(seg_b)):
                continue
            if "\ufffc" in " ".join(seg_b):
                continue  # the reader's mark for a blank the page prints ("nothing to\ufffc; he")
            if (
                len(seg_a) != len(seg_b)
                and seg_a
                and re.search(r"\d", " ".join(seg_b))
                and all(re.fullmatch(r"[\d.,]+", _rt_core(x) or "x") for x in seg_a)
            ):
                # a table's numbers met out of step with the reader's: OCR's stay (numbers both sides; not
                # an ellipsis OCR ran into a word, "...1" for ". . . I")
                continue
            if len(seg_a) == len(seg_b) and all(_rt_benign(x, y) for x, y in zip(seg_a, seg_b, strict=False)):
                # the same words: the reader's marks OCR lost round them (a stop, a closing quote) are taken
                for d, (x, y) in enumerate(zip(seg_a, seg_b, strict=False)):
                    if new[a0 + d] == x and _rt_punctuated(x, y) != x:
                        new[a0 + d] = _rt_punctuated(x, y)
                        did = True
                continue
            # (only what fits where OCR read: about as long, so the word is drawn in its own place; a web
            # address that runs on to the next line is not put into its first part's box)
            la, lb = sum(len(_rt_core(x)) for x in seg_a), sum(len(_rt_core(y)) for y in seg_b)
            if not (0.6 <= lb / max(1, la) <= 1.6) and not (la <= 3 and lb <= 6):
                if len(seg_a) == len(seg_b):
                    # word for word, each where it fits on its own: a web address the reader has whole
                    # beside a misread word ("newsweek/" "inactivel," / "www.…/newsweek/" "[inactive],")
                    # (only a misread letter or two: not a list's number glued on, "YOUR" / "6.YOUR", nor
                    # punctuation alone)
                    for d, (x, y) in enumerate(zip(seg_a, seg_b, strict=False)):
                        ax, ay = re.sub(r"[\W_]", "", x), re.sub(r"[\W_]", "", y)
                        same_len = len(ax) == len(ay) or (
                            len(ax) == len(ay) + 1 >= 5
                            and ax.isalpha()
                            and ay.isalpha()
                            and ax.lower().startswith(ay.lower())
                        )
                        if (
                            ax
                            and ay
                            and ax != ay
                            and same_len
                            and _rt_lev(ax.lower(), ay.lower()) <= 2
                            and not _rt_benign(x, y)
                            and not _rt_other_number(x, y)
                        ):
                            new[a0 + d] = y
                            did = True
                continue
            if len(seg_a) == len(seg_b):
                repl = [
                    x
                    if _rt_other_number(x, y) or beside(_rt_glued_note(x, y), ln)
                    else y
                    if not _rt_benign(x, y)
                    else _rt_punctuated(x, y)
                    for x, y in zip(seg_a, seg_b, strict=False)
                ]
            else:
                m = len(seg_a)
                repl = (
                    seg_b[: m - 1] + [" ".join(seg_b[m - 1 :])] if len(seg_b) >= m else seg_b + [""] * (m - len(seg_b))
                )
            if a1 == len(body) and words_to == n and li + 1 < len(lines) and repl:
                # the line's last word is not given the next line's start: a web address broken after a
                # slash ("…/site/" then "newsweek/") keeps its first part here, or the next line repeats it
                nxt_first = _rt_core(lines[li + 1]["words"][0].get("text", "")).lower()
                x_, y_ = _rt_core(seg_a[-1]).lower(), _rt_core(repl[-1]).lower()
                if (
                    nxt_first
                    and x_
                    and len(x_) < len(y_)
                    and y_.startswith(x_)
                    and y_[len(x_) :].lstrip("/.-_ ").startswith(nxt_first)
                ):
                    repl[-1] = seg_a[-1]
            new[a0:a1] = repl
            did = True
        if not did:
            continue
        before = ln.get("text", "")
        old_words = [w.get("text", "") for w in ln["words"]]
        for d, t in enumerate(new):
            ln["words"][words_from + d]["text"] = t
        ln["words"] = [w for w in ln["words"] if w.get("text") != ""]
        split_spaced_words(ln)
        now = [w.get("text", "") for w in ln["words"]]
        changed_n = sum(1 for a_, b_ in zip(old_words, now, strict=False) if a_ != b_)
        if len(now) != len(old_words) or (changed_n >= 2 and changed_n > 0.3 * len(now)):
            relay_words(ln)  # mostly other words now: OCR's boxes were sized for those
        ln["text"] = " ".join(w.get("text", "") for w in ln["words"])
        if ln["text"] != before:
            ln.setdefault("repairs", []).append({"kind": "reader_line"})
            changed.append({"from": before, "to": ln["text"]})
    return changed


def fill_gap_lines(ocr: dict, page_text, image_path) -> int:
    """Lines OCR never read, from the reader's own text (Apple Books captures): where the reader's words
    between two read lines are missing from OCR's text, and the page leaves room for them (a gap of one
    or more lines' spacing between the two, with ink in it, not a picture's), they are set as lines in
    that gap, each word as wide as its share of the letters. A word or two (an index's one-word entries) is set
    only between two exactly read lines, each row boxed to its own ink. Returns the number of lines added."""
    import difflib

    import numpy as np
    from PIL import Image

    if not page_text:
        return 0
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s)) if w not in ("Image", "￼")]
    lines = sorted(
        (lin for lin in ocr.get("lines", []) if lin.get("words") and lin.get("box")), key=lambda lin: lin["box"][1]
    )
    if len(lines) < 4 or not B:
        return 0
    A, owner = [], []
    for li, lin in enumerate(lines):
        for w in lin["words"]:
            A.append(w.get("text", ""))
            owner.append(li)
    sm = difflib.SequenceMatcher(None, [_rt_style(a) for a in A], [_rt_style(b) for b in B], autojunk=False)
    amap = {}
    for op, a0, a1, b0, _b1 in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                amap[a0 + d] = b0 + d
    first_w, last_w = {}, {}
    for j, li in enumerate(owner):
        first_w.setdefault(li, j)
        last_w[li] = j
    steps = [
        b["box"][1] - a["box"][1]
        for a, b in zip(lines, lines[1:], strict=False)
        if 0 < b["box"][1] - a["box"][1] < 3 * a["box"][3]
    ]
    if len(steps) < 3:
        return 0
    step = sorted(steps)[len(steps) // 2]
    hs = sorted(lin["box"][3] for lin in lines)
    lh = hs[len(hs) // 2]
    figs = {
        re.sub(r"[\W_]", "", t).lower() for lin in ocr.get("figure_lines", []) for t in _rt_tokens(lin.get("text", ""))
    }
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])

    def flat(t):
        return re.sub(r"[\W_]", "", _rt_style(t)).lower()

    def ink_rows(y0, y1, x0, x1, wmax, left, nmax):
        # each printed line of ink in [y0, y1) (searched across the column and as far again to the right, a
        # long entry under short ones) as (x0, y, x1) in page units, at most nmax of them, each a line's
        # height and starting at the column's edge (an entry or a sub-entry's indent, not an ornament centred
        # under a heading); None for a speck, an empty gap, or anything else
        sx0, sx1 = max(0, x0 - int(0.5 * lh * sx)), min(g.shape[1], x1 + int(wmax * sx))
        region = g[max(0, y0) : y1, sx0:sx1] < 140
        on = np.where(region.sum(axis=1) > 0)[0]
        bands_ = []
        for r_ in on:
            if bands_ and r_ - bands_[-1][1] <= 2:
                bands_[-1][1] = r_
            else:
                bands_.append([r_, r_])
        bands_ = [b_ for b_ in bands_ if b_[1] + 1 - b_[0] >= 0.3 * lh * sy]
        if not bands_ or len(bands_) > nmax or any(b_[1] + 1 - b_[0] > 1.6 * lh * sy for b_ in bands_):
            return None
        out = []
        for r0_, r1_ in bands_:
            cols = np.where(region[r0_ : r1_ + 1].sum(axis=0) > 0)[0]
            mid = (max(0, y0) + (r0_ + r1_ + 1) / 2) / sy
            out.append((float((sx0 + cols[0]) / sx), float(mid - lh / 2), float((sx0 + cols[-1] + 1) / sx)))
        if any(sp[0] > left + 2 * lh for sp in out):
            return None
        return out

    # lines OCR read whose words matched none of the reader's: a line read out of the reader's order (a
    # table's first heading, level with the others but sorted after them) is not missing
    matched = {owner[j] for j in amap}
    unmatched = {
        flat(" ".join(w.get("text", "") for w in lin["words"])) for li, lin in enumerate(lines) if li not in matched
    }
    unmatched.discard("")

    def read_elsewhere(words):
        return flat(" ".join(words)) in unmatched

    def place(missing, spans):
        # one or two words over the rows found: one row each, the rest with the last
        n = len(spans)
        chunks = [[t] for t in missing[: n - 1]] + [missing[n - 1 :]]
        for (x0_, y_, x1_), ch in zip(spans, chunks, strict=False):
            ln = {
                "text": " ".join(ch),
                "box": [x0_, y_, x1_ - x0_, lh],
                "from_reader_text": True,
                "words": [{"text": t, "box": [x0_, y_, 1, lh]} for t in ch],
            }
            relay_words(ln)
            added.append(ln)

    def edge_words(words):
        return (
            1 <= len(words) <= 2
            and re.search(r"[A-Za-z]", " ".join(words))
            and not any(re.sub(r"[\W_]", "", t).lower() in figs for t in words)
        )

    added = []
    # an index's first or last entry OCR skipped, above the first line read or below the last: the reader's
    # words before or after that line's exact match, set on the lines of ink right there
    fl, ll = lines[0], lines[-1]
    cx0 = min(lin["box"][0] for lin in lines)
    cx1 = max(lin["box"][0] + lin["box"][2] for lin in lines)
    wmax = max(lin["box"][2] for lin in lines)
    k = amap.get(first_w[0])
    if k is not None and flat(A[first_w[0]]) == flat(B[k]) and edge_words(B[:k]) and not read_elsewhere(B[:k]):
        y1 = int(fl["box"][1] * sy)
        spans = ink_rows(int(y1 - (k + 0.5) * step * sy), y1, int(cx0 * sx), int(cx1 * sx), wmax, cx0, k)
        if spans:
            place(B[:k], spans)
    k = amap.get(last_w[len(lines) - 1])
    if (
        k is not None
        and flat(A[last_w[len(lines) - 1]]) == flat(B[k])
        and edge_words(B[k + 1 :])
        and not read_elsewhere(B[k + 1 :])
    ):
        y0 = int((ll["box"][1] + ll["box"][3]) * sy)
        n_ = len(B) - k - 1
        spans = ink_rows(
            y0, min(g.shape[0], int(y0 + (n_ + 0.5) * step * sy)), int(cx0 * sx), int(cx1 * sx), wmax, cx0, n_
        )
        if spans:
            place(B[k + 1 :], spans)
    for li in range(len(lines) - 1):
        a, b = lines[li], lines[li + 1]
        gap = b["box"][1] - a["box"][1]
        rows = round(gap / step) - 1
        if rows < 1 or gap > 6 * step:
            continue
        ax, bx = a["box"], b["box"]
        if (
            min(ax[0] + ax[2], bx[0] + bx[2]) - max(ax[0], bx[0]) < 0.5 * min(ax[2], bx[2])
            and abs(ax[0] - bx[0]) > 2 * lh
        ):
            continue  # (not one column; an index's short heading over an indented entry is)
        i_end, j_start = amap.get(last_w[li]), amap.get(first_w[li + 1])
        head = None
        if i_end is None:
            # the line above ends in a word broken at the line's end ("star-" / the reader's "staring"):
            # anchor on the word before it, one for one; the broken word's rest starts the missing line
            for j in range(last_w[li] - 1, max(first_w[li], last_w[li] - 2) - 1, -1):
                if j in amap:
                    i_end = amap[j] + (last_w[li] - j)
                    break
            stem = A[last_w[li]].rstrip("-\u00ad")
            if (
                i_end is not None
                and A[last_w[li]].endswith(("-", "\u00ad"))
                and i_end < len(B)
                and _rt_style(B[i_end]).lower().startswith(_rt_style(stem).lower())
                and len(B[i_end]) > len(stem)
            ):
                head = B[i_end][len(stem) :]
        if j_start is None:
            for j in range(first_w[li + 1] + 1, min(last_w[li + 1], first_w[li + 1] + 2) + 1):
                if j in amap:
                    j_start = amap[j] - (j - first_w[li + 1])
                    break
        # a one-word line whose word OCR read with a stray comma ("world," for the reader's "world"): anchored
        # by its neighbouring word on the next or previous line, when the letters agree
        if j_start is None and first_w[li + 1] + 1 in amap:
            k = amap[first_w[li + 1] + 1] - 1
            if 0 <= k < len(B) and flat(A[first_w[li + 1]]) == flat(B[k]) != "":
                j_start = k
        if i_end is None and not head and last_w[li] - 1 in amap:
            k = amap[last_w[li] - 1] + 1
            if 0 <= k < len(B) and flat(A[last_w[li]]) == flat(B[k]) != "":
                i_end = k
        if i_end is None or j_start is None or j_start - i_end - 1 < 1:
            continue
        # both anchors the very words the two lines end and start with (a comma OCR added aside)
        exact = (
            j_start < len(B)
            and flat(A[last_w[li]]) == flat(B[i_end])
            and flat(A[first_w[li + 1]]) == flat(B[j_start]) != ""
        )
        # a word or two (an index's one-word entries "problem", "sickest" under a heading) only between two
        # lines both read exactly, and no more rows than words: one or two words loosely anchored could be a
        # misread word of a neighbouring line
        short = j_start - i_end - 1 < 3
        if short and (not exact or head):
            continue
        missing = ([head] if head else []) + B[i_end + 1 : j_start]
        if not re.search(r"[A-Za-z]", " ".join(missing)):
            continue
        if read_elsewhere(missing):
            continue
        if sum(1 for t in missing if re.sub(r"[\W_]", "", t).lower() in figs) > 0.5 * len(missing):
            continue  # a picture's words, kept out by design
        # the gap has ink where the missing lines would be
        x0, x1 = int(min(ax[0], bx[0]) * sx), int(max(ax[0] + ax[2], bx[0] + bx[2]) * sx)
        y0, y1 = int((ax[1] + ax[3]) * sy), int(bx[1] * sy)
        if y1 - y0 < 0.6 * lh * sy:
            continue
        spans = None
        if short:
            # a word or two: each printed line of ink in the gap (searched across the column and as far again
            # to the right, a long entry under short ones) is a row, no more rows than words; a speck or
            # an empty gap sets nothing. Each row is boxed to its own ink.
            spans = ink_rows(y0, y1, x0, x1, max(ax[2], bx[2]), min(ax[0], bx[0]), len(missing))
            if spans is None:
                continue
            rows = len(spans)
        else:
            inked = ((g[y0:y1, x0:x1] < 140).sum(axis=1) > 0.02 * (x1 - x0)).sum()
            if inked < 0.4 * rows * lh * sy:
                continue
        # the words shared out over the missing rows by letters, each row a line of its own
        total = sum(len(t) + 1 for t in missing)
        per = total / rows
        chunks, cur, acc = [], [], 0
        for t in missing:
            if cur and acc + len(t) > per * (len(chunks) + 1) and len(chunks) < rows - 1:
                chunks.append(cur)
                cur = []
            cur.append(t)
            acc += len(t) + 1
        chunks.append(cur)
        width = max(ax[2], bx[2])
        left = min(ax[0], bx[0])
        for r, ch in enumerate(chunks):
            y = ax[1] + step * (r + 1)
            n_ = sum(len(t) for t in ch) + len(ch) - 1
            w_ = width * (n_ / max(1, per)) if r == len(chunks) - 1 else width
            box = [left, y, min(width, w_), lh]
            if spans and r < len(spans):
                y = spans[r][1]
                box = [spans[r][0], y, spans[r][2] - spans[r][0], lh]
            ln = {
                "text": " ".join(ch),
                "box": box,
                "from_reader_text": True,
                "words": [{"text": t, "box": [box[0], y, 1, lh]} for t in ch],
            }
            relay_words(ln)
            added.append(ln)
    if added:
        ocr["lines"] = sorted(ocr["lines"] + added, key=lambda lin: (lin.get("box") or [0, 0])[1])
    return len(added)


def _trim_run(run: list, prev, nxt, flat) -> list:
    """A lost run without the words its neighbouring lines already show: a word the next line starts
    with ("51.Harlow" before "51. Harlow, E."), one the line before ends with, and the part of a
    hyphen-broken word the line before already holds ("Neurol" after "Ann Neu-" becomes "rol")."""
    run = list(run)
    if nxt is not None:
        nf = flat(nxt.get("text", ""))
        while run and flat(run[-1]) and nf.startswith(flat(run[-1])):
            run.pop()
    if prev is not None:
        pt = prev.get("text", "").rstrip()
        pf = flat(pt)
        while run and flat(run[0]) and pf.endswith(flat(run[0])):
            run.pop(0)
        if run and re.search(r"\w[-\u2010\u00ad]$", pt):
            frag = flat(pt.split()[-1])
            if frag and flat(run[0]).startswith(frag) and len(flat(run[0])) > len(frag):
                n, k = 0, 0
                while k < len(run[0]) and n < len(frag):
                    if flat(run[0][k]):
                        n += 1
                    k += 1
                run[0] = run[0][k:]
    return run


def fill_lost_runs(ocr: dict, page_text, image_path, min_run: int = 4) -> int:
    """A last pass for lines OCR never read that `fill_gap_lines` leaves: a run of the reader's words (at
    least `min_run`) that OCR's text of the page doesn't have anywhere, between the words OCR read before
    and after it (or before the first line read, or after the last), set on the lines of ink in that room
    that no line read covers. This takes the cases the gap rule skips: the line beside a drop cap under a
    centred heading, a page's first or last line (a footnote's tail), a line under a short heading. Runs that
    are mostly a picture's words, or that OCR read elsewhere on the page, are left; a room with no free line of
    ink sets nothing. Returns the number of lines added."""
    import difflib

    import numpy as np
    from PIL import Image

    if not page_text:
        return 0
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s)) if w not in ("Image", "\ufffc")]
    lines = sorted(
        (
            lin
            for lin in ocr.get("lines", [])
            if lin.get("words") and lin.get("box") and not lin.get("exclude_from_text_layer")
        ),
        key=lambda lin: lin["box"][1],
    )
    if len(lines) < 2 or len(B) < min_run:
        return 0

    def flat(t):
        return re.sub(r"[\W_]", "", _rt_style(t)).lower()

    A, owner = [], []
    for li, lin in enumerate(lines):
        for w in lin["words"]:
            A.append(w.get("text", ""))
            owner.append(li)
    sm = difflib.SequenceMatcher(None, [flat(a) for a in A], [flat(b) for b in B], autojunk=False)
    bmap = {}
    for op, a0, a1, b0, _b1 in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                bmap[b0 + d] = a0 + d
    page_flat = flat(
        " ".join(A + [lin.get("text", "") for lin in ocr.get("lines", []) if lin.get("exclude_from_text_layer")])
    )
    figs = {flat(t) for lin in ocr.get("figure_lines", []) for t in _rt_tokens(lin.get("text", ""))}
    fig_flat = flat(" ".join(lin.get("text", "") for lin in ocr.get("figure_lines", [])))
    hs = sorted(lin["box"][3] for lin in lines)
    lh = hs[len(hs) // 2]
    steps = [
        b["box"][1] - a["box"][1]
        for a, b in zip(lines, lines[1:], strict=False)
        if 0.8 * lh < b["box"][1] - a["box"][1] < 2.5 * lh
    ]
    step = sorted(steps)[len(steps) // 2] if steps else 1.4 * lh
    per_line = sorted(len(lin.get("text", "")) for lin in lines)[int(0.75 * (len(lines) - 1))] or 60
    try:
        with Image.open(image_path) as im:
            g = np.asarray(im.convert("L"))
    except Exception:
        return 0
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    added = []

    def free_bands(y0, y1, x0, x1):
        y0, y1 = max(0, int(y0 * sy)), min(g.shape[0], int(y1 * sy))
        x0, x1 = max(0, int(x0 * sx)), min(g.shape[1], int(x1 * sx))
        if y1 - y0 < 0.5 * lh * sy or x1 - x0 < 4:
            return []
        reg = g[y0:y1, x0:x1] < 140
        on = np.where(reg.sum(axis=1) > 0.01 * (x1 - x0))[0]
        bands = []
        for r in on:
            if bands and r - bands[-1][1] <= 2:
                bands[-1][1] = r
            else:
                bands.append([r, r])
        out = []
        for r0, r1 in bands:
            if r1 + 1 - r0 < 0.3 * lh * sy:
                continue
            top, bot = (y0 + r0) / sy, (y0 + r1 + 1) / sy
            mid = (top + bot) / 2
            if any(
                lin["box"][1] <= mid <= lin["box"][1] + lin["box"][3]
                for lin in ocr.get("lines", []) + added
                if lin.get("box")
            ):
                continue  # a line OCR read (or one just set) already covers it
            cols = np.where(reg[r0 : r1 + 1].any(axis=0))[0]
            out.append((x0 / sx + cols[0] / sx, max(top, mid - lh / 2), x0 / sx + (cols[-1] + 1) / sx))
        return out

    i = 0
    while i < len(B):
        if i in bmap:
            i += 1
            continue
        j = i
        while j < len(B) and j not in bmap:
            j += 1
        run = B[i:j]
        i = j
        if len(run) < min_run or not re.search(r"[A-Za-z]", " ".join(run)):
            continue
        rf = flat(" ".join(run))
        if len(rf) < 12 or rf in page_flat or rf in fig_flat:
            continue  # read elsewhere on the page, or a picture's words
        if sum(1 for t in run if flat(t) in figs) > 0.5 * len(run):
            continue
        k0 = j - len(run) - 1
        prev = lines[owner[bmap[k0]]] if k0 >= 0 and k0 in bmap else None
        nxt = lines[owner[bmap[j]]] if j < len(B) and j in bmap else None
        if prev is None and nxt is None:
            continue
        run = _trim_run(run, prev, nxt, flat)
        if not run:
            continue
        rows = max(1, round(sum(len(t) + 1 for t in run) / per_line + 0.3))
        ref = [lin for lin in (prev, nxt) if lin]
        wide = max(ref, key=lambda lin: lin["box"][2])
        x0, x1 = wide["box"][0], wide["box"][0] + wide["box"][2]
        if prev is not None and nxt is not None:
            y0, y1 = prev["box"][1] + prev["box"][3], nxt["box"][1]
            if y1 - y0 > (rows + 5) * step:
                continue  # (a heading's space above a chapter's first line is allowed)
        elif nxt is not None:
            y0, y1 = nxt["box"][1] - (rows + 0.6) * step, nxt["box"][1]
        else:
            y0, y1 = prev["box"][1] + prev["box"][3], prev["box"][1] + prev["box"][3] + (rows + 0.6) * step
        spans = free_bands(y0, y1, x0, x1)
        if not spans or len(spans) > rows + 1:
            continue
        n = len(spans)
        total = sum(len(t) + 1 for t in run)
        chunks, cur, acc = [], [], 0
        for t in run:
            if cur and acc + len(t) > total / n * (len(chunks) + 1) and len(chunks) < n - 1:
                chunks.append(cur)
                cur = []
            cur.append(t)
            acc += len(t) + 1
        chunks.append(cur)
        for (sx0, y, sx1), ch in zip(spans, chunks, strict=False):
            ln = {
                "text": " ".join(ch),
                "box": [sx0, y, sx1 - sx0, lh],
                "from_reader_text": True,
                "lost_run": True,
                "words": [{"text": t, "box": [sx0, y, 1, lh]} for t in ch],
            }
            relay_words(ln)
            added.append(ln)
    if added:
        ocr["lines"] = sorted(ocr["lines"] + added, key=lambda lin: (lin.get("box") or [0, 0])[1])
    return len(added)


def _ink_columns(gray, y0: int, y1: int, x0: int, x1: int, thr: float):
    """Which columns of the band [y0, y1) x [x0, x1) hold ink (darker than thr)."""
    band = gray[max(0, y0) : max(max(0, y0) + 1, y1), max(0, x0) : max(max(0, x0) + 1, x1)]
    return (band < thr).any(axis=0)


def fit_word_boxes(ocr: dict, image_path) -> int:
    """Snap each word's box to the word's own ink, so selecting a word selects all of it and no more.
    OCR's word boxes, and words set from the reader's text over them, can sit a letter short ("in" ending
    inside the n) or slid along the line ("human resources" boxed as "an resourc"). In each level line the
    spaces between words are the gaps in the ink at least about a space wide: when there is one such gap
    per word break the boxes take them in order; otherwise each break moves to the nearest such gap close
    to where it was. The line's first word reaches left over ink that touches it (a drop cap's "I" in
    "In"), its last word right to its own last stroke. A line whose result doesn't fit its words (a gap
    count far off, a word squeezed or stretched past half or twice its width) keeps its boxes. Returns how
    many lines moved."""
    import numpy as np

    lines = [
        lin
        for lin in ocr.get("lines", [])
        if lin.get("words")
        and lin.get("box")
        and all(w.get("box") for w in lin["words"])
        and not lin.get("exclude_from_text_layer")
        and not lin.get("fixed_box")
    ]  # a word boxed by hand on its own ink (see _word_at)
    if not lines:
        return 0
    try:
        with Image.open(image_path) as im:
            g = np.asarray(im.convert("L"), dtype=np.int16)
    except Exception:
        return 0
    W, H = float(ocr.get("width") or g.shape[1]), float(ocr.get("height") or g.shape[0])
    kx, ky = g.shape[1] / W, g.shape[0] / H
    thr = float(np.percentile(g, 95)) - 60
    moved = 0
    for ln in lines:
        q = ln.get("quad")
        if q and len(q) == 8 and abs(q[5] - q[7]) > 0.03 * max(1.0, abs(q[4] - q[6])):
            continue  # a tilted line: its boxes aren't level runs of ink
        words = ln["words"]
        lx, ly, lw, lh = ln["box"]
        if lh <= 4 or lw <= 4:
            continue
        # the band: the line's middle (x-height and caps), clear of the lines above and below
        y0, y1 = int((ly + 0.2 * lh) * ky), int((ly + 0.8 * lh) * ky)
        pad = 1.2 * lh
        X0 = int(max(0, (lx - pad) * kx))
        X1 = int(min(g.shape[1], (lx + lw + pad) * kx))
        cols = _ink_columns(g, y0, y1, X0, X1, thr)
        if not cols.any():
            continue

        def to_px(x):
            return x * kx - X0

        def to_oc(c):
            return (c + X0) / kx

        # gaps in the ink: (start, end) column ranges with no ink
        gaps, c, n = [], 0, len(cols)
        while c < n:
            if not cols[c]:
                s = c
                while c < n and not cols[c]:
                    c += 1
                gaps.append((s, c))
            else:
                c += 1
        hpx = lh * ky
        space = [gp for gp in gaps if gp[1] - gp[0] >= 0.13 * hpx and gp[0] > 0 and gp[1] < n]
        starts = [to_px(w["box"][0]) for w in words]
        ends = [to_px(w["box"][0] + w["box"][2]) for w in words]
        inner = [gp for gp in space if starts[0] < (gp[0] + gp[1]) / 2 < ends[-1]]
        breaks = []
        if len(words) > 1 and len(inner) == len(words) - 1:
            breaks = inner
        elif len(words) > 1:
            prev = -1
            for k in range(len(words) - 1):
                b = (ends[k] + starts[k + 1]) / 2
                cand = [
                    gp
                    for gp in gaps
                    if gp[1] - gp[0] >= 0.08 * hpx
                    and (gp[0] + gp[1]) / 2 > prev
                    and abs((gp[0] + gp[1]) / 2 - b) <= 0.9 * hpx
                ]
                if not cand:
                    breaks = []
                    break
                gp = min(cand, key=lambda gp: abs((gp[0] + gp[1]) / 2 - b) - 0.5 * (gp[1] - gp[0]))
                breaks.append(gp)
                prev = (gp[0] + gp[1]) / 2
            if len(breaks) != len(words) - 1 or len(set(breaks)) != len(breaks):
                breaks = []
        if len(words) > 1 and not breaks:
            continue
        # each word's span of columns: from the break before it to the break after it
        lefts = [None] + [gp[1] for gp in breaks]
        rights = [gp[0] for gp in breaks] + [None]

        # the line's ends: ink touching the first word's box (gaps under a space wide), within reach
        def reach(c, step, limit, gap=0.13):
            last, blank = c, 0
            c += step
            while 0 <= c < n and blank < gap * hpx and (c - limit) * step <= 0:
                if cols[c]:
                    last, blank = c, 0
                else:
                    blank += 1
                c += step
            return last

        def ink_in(a, b):
            return np.nonzero(cols[max(0, int(a)) : max(0, int(b))])[0]

        first = ink_in(starts[0] - 0.15 * hpx, ends[0] if len(words) == 1 else lefts[1] if lefts[1] else ends[0])
        last = ink_in(starts[-1] if len(words) == 1 else rights[-2], ends[-1] + 0.15 * hpx)
        if not len(first) or not len(last):
            continue
        f0 = int(max(0, starts[0] - 0.15 * hpx)) + int(first[0])
        l1 = int(rights[-2] if len(words) > 1 else starts[-1]) + int(last[-1])
        # a drop cap sits a little apart from the rest of its word ("I" + "n a 200-year-old..."): reach it
        # when it stands taller than the line
        lefts[0] = reach(f0, -1, int(max(0, starts[0] - pad * kx)))
        if lefts[0] == f0 and words[0].get("text", "")[:1].isupper():
            # a column of ink taller than one and a half lines, unbroken: a drop cap, not the line above
            probe = int(max(0, f0 - 0.6 * hpx))
            ya, yb = int(max(0, (ly - 1.5 * lh) * ky)), int(min(g.shape[0], (ly + lh) * ky))
            blk = g[ya:yb, X0 + probe : X0 + f0] < thr
            tall = []
            for cc in range(blk.shape[1]):
                col, best, run = blk[:, cc], 0, 0
                for v in col:
                    run = run + 1 if v else 0
                    best = max(best, run)
                tall.append(best >= 1.4 * hpx)
            near = [cc for cc, t_ in enumerate(tall) if t_]
            if near and f0 - (probe + near[-1]) < 0.45 * hpx:
                lefts[0] = probe + near[0]
        rights[-1] = reach(l1, 1, int(min(n - 1, ends[-1] + 0.6 * hpx))) + 1
        new, ok = [], True
        for k in range(len(words)):
            a, b = lefts[k], rights[k]
            seg = ink_in(a, b)
            if not len(seg):
                ok = False
                break
            a2, b2 = a + int(seg[0]), a + int(seg[-1]) + 1
            ow = ends[k] - starts[k]
            if ow > 0 and not (0.5 * ow <= b2 - a2 <= 2.0 * ow + 0.3 * hpx):
                ok = False
                break
            new.append((max(0, a2 - 1), min(n, b2 + 1)))
        if not ok:
            continue
        changed = False
        for w, (a, b) in zip(words, new, strict=False):
            nb = [round(to_oc(a), 1), w["box"][1], round(to_oc(b) - to_oc(a), 1), w["box"][3]]
            if abs(nb[0] - w["box"][0]) > 0.5 or abs(nb[2] - w["box"][2]) > 0.5:
                w["box"] = nb
                changed = True
        if changed:
            xs = [w["box"][0] for w in words]
            xe = [w["box"][0] + w["box"][2] for w in words]
            ln["box"] = [min(xs), ly, max(xe) - min(xs), lh]
            moved += 1
    return moved
