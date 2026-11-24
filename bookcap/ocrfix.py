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
    """The system word list (macOS /usr/share/dict/words); empty where absent. Used only to
    decide that a token is NOT an English word, never to replace one word by another."""
    global _DICT
    if _DICT is None:
        try:
            _DICT = {w.strip().lower() for w in open("/usr/share/dict/words", encoding="utf-8", errors="ignore")}
        except OSError:
            _DICT = set()
    return _DICT


GLUED_I = re.compile(r"\b([A-Za-z]{3,})i\b(?!-)")


def strip_glued_i(text: str, vocab: dict[str, int], quote_open: bool) -> tuple[str, list[dict]]:
    """'Reporti Weekly' -> 'Report" Weekly' — only where a quotation is open at that point (so the
    i can only be its closing quote), the word with the i is not an English word, and the book
    uses the word without it. Never on a word that continues on the next line ("capabili-")."""
    reps: list[dict] = []
    d = dictionary()
    out, pos = [], 0
    for m in GLUED_I.finditer(text):
        before = text[pos:m.start()]
        quote_open ^= before.count('"') % 2 == 1
        base, whole = m.group(1), m.group(0)
        if (quote_open and d and whole.lower() not in d and vocab.get(base.lower(), 0) >= 2
                and vocab.get(whole.lower(), 0) <= 2):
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
        for l in o.get("lines", []):
            clean = re.sub(r"[A-Za-z]*(?:" + GARBAGE.pattern + r")[A-Za-z]*", " ", l.get("text", ""))   # skip garbled words
            for w in re.findall(r"[A-Za-z]+", clean):
                vocab[w.lower()] = vocab.get(w.lower(), 0) + 1
    return vocab


def _fix_text(text: str, quote_open: bool, vocab: dict[str, int]) -> tuple[str, bool, list[dict]]:
    """Repair one string; returns (new text, quote_open after it, repairs)."""
    out, pos, reps = [], 0, []
    for m in GARBAGE.finditer(text):
        seg = text[pos:m.start()]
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
        nxt = text[end:end + 1]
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


def _folio_token(tok: str) -> str | None:
    if 1 <= len(tok) <= 4 and re.fullmatch(r"[0-9IliO|o]+", tok) and re.search(r"[0-9]", tok + ("1" if len(tok) >= 2 else "")):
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
    for l in ocr.get("lines", []):
        y = l["box"][1]
        if y < H * 0.12 or y > H * 0.88:
            toks = [w["text"] for w in l.get("words") or []] or l.get("text", "").split()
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
            for l in res.get("lines", []):
                for w in (l.get("words") or [{"text": l["text"], "box": l["box"]}]):
                    fixed = _folio_token(w["text"]) or (w["text"] if w["text"].isdigit() else None)
                    if fixed == str(expected):
                        bx = w["box"]
                        x = bx[0] / 3 / sx
                        y = (bx[1] / 3 + box[1]) / sy
                        line = {"text": fixed, "confidence": round(float(l.get("confidence", 0)), 3),
                                "box": [x, y, bx[2] / 3 / sx, bx[3] / 3 / sy],
                                "words": [{"text": fixed, "box": [x, y, bx[2] / 3 / sx, bx[3] / 3 / sy]}],
                                "repairs": [{"kind": "folio_recovered", "from": w["text"], "to": fixed,
                                             "how": "magnified margin re-read matched the page sequence"}]}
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
DIGIT_SUFFIX = re.compile(r"(?<=[a-z])(?=[0-9IlO]*[0-9])[0-9IlO]{2,}\b")   # "pubI53" (a URL or code)
J_AS_F = re.compile(r"\bF([a-z]{2,})\b")


def repair_glyphs(ocrs: list[dict]) -> int:
    """Fix digit/letter and J/F confusions in place (line text). Returns the number of tokens changed."""
    words = dictionary()
    vocab = book_vocabulary(ocrs)
    known = lambda w: w.lower() in words or vocab.get(w, 0) >= 2
    n = 0
    for o in ocrs:
        for ln in o.get("lines", []):
            t = ln.get("text", "")
            t2 = DIGIT_TOKEN.sub(lambda m: m.group(0).translate(str.maketrans({"I": "1", "l": "1", "O": "0"})), t)
            t2 = DIGIT_SUFFIX.sub(lambda m: m.group(0).translate(str.maketrans({"I": "1", "l": "1", "O": "0"})), t2)
            t2 = J_AS_F.sub(lambda m: ("J" + m.group(1)) if not known("F" + m.group(1)) and known("J" + m.group(1)) else m.group(0), t2)
            if t2 != t:
                n += sum(1 for a, b in zip(t.split(), t2.split()) if a != b) or 1
                ln.setdefault("repairs", []).append({"kind": "glyph", "before": t})
                ln["text"] = t2
    return n


_LOOKALIKE_SRC = "АВЕЗКМНОРСТУХаеорсухіІЗ"
_LOOKALIKE = str.maketrans(_LOOKALIKE_SRC, "ABE3KMHOPCTYXaeopcyxiI3")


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
    import numpy as np
    import tempfile
    from pathlib import Path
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
        ink[max(0, int((y - 6) * sy)):int((y + h + 6) * sy), max(0, int((x - 6) * sx)):int((x + w + 6) * sx)] = False
    rows = np.where(ink.sum(axis=1) > 2)[0]
    if not len(rows):
        return 0
    bands, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 8:
            bands.append((start, prev + 1)); start = r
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
                    segs.append((s0, pv + 1)); s0 = c
                pv = c
            segs.append((s0, pv + 1))
            for x0, x1 in segs:
                pad = 30
                base = Image.fromarray(g[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad])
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
                        reads |= {(a.get("text") or "").strip().translate(_LOOKALIKE) for a in ln.get("alternatives", [])}
                    hit = next((w for w in wanted if w in reads), None)
                    if hit:
                        got = hit
                        break
                if got:
                    box = [x0 / sx, y0 / sy, (x1 - x0) / sx, (y1 - y0) / sy]
                    ocr["lines"].append({"text": got, "box": box, "confidence": 1.0, "recovered_from_reader_text": True,
                                         "words": [{"text": got, "box": box}]})
                    wanted.remove(got)
                    added += 1
                    if not wanted:
                        break
            if not wanted:
                break
    ocr["lines"].sort(key=lambda l: (l["box"][1], l["box"][0]))
    return added


def _read_band(band, td, tag):
    """OCR one strip of a page (2-D grey array) on a white margin; Vision's latest model sometimes returns
    nothing for a line it would read at another size, or in pieces, so try those in turn. Returns
    [(text, [x, y, w, h] in the strip's pixels, words)] or []."""
    import numpy as np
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
        back = lambda b: [x_off + (b[0] - m) / scale, (b[1] - m) / scale, b[2] / scale, b[3] / scale]
        return [(l["text"], back(l["box"]), [{"text": w["text"], "box": back(w["box"])} for w in l.get("words", [])])
                for l in got if len((l.get("text") or "").strip()) >= 2]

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
        for a, b in zip(edges, edges[1:]):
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
            x0 = min(b[0] for _, b, _ in parts); y0 = min(b[1] for _, b, _ in parts)
            x1 = max(b[0] + b[2] for _, b, _ in parts); y1 = max(b[1] + b[3] for _, b, _ in parts)
            return [(text, [x0, y0, x1 - x0, y1 - y0], [w for _, _, ws in parts for w in ws])]
    return []


def recover_missed_lines(ocr: dict, image_path) -> tuple[int, int]:
    """A whole line of text that OCR skipped (Vision occasionally drops a line of a paragraph, e.g. one
    full of curly quotes): find bands of ink at text-line height that no OCR line covers, read just that
    band (the lines around it whited out) and add what it reads, words placed in the band.
    Returns (added, still_unread)."""
    import numpy as np
    import tempfile
    from PIL import Image
    lines = [l for l in ocr.get("lines", []) if l.get("box")]
    if len(lines) < 3:
        return 0, 0
    hs = sorted(l["box"][3] for l in lines)
    ws = sorted(l["box"][2] for l in lines)
    med_h, med_w = hs[len(hs) // 2], ws[len(ws) // 2]
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L")).copy()
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    covered = np.zeros(g.shape, dtype=bool)
    for ln in lines:
        x, y, w, h = ln["box"]
        covered[max(0, int((y - 3) * sy)):int((y + h + 3) * sy), max(0, int((x - 6) * sx)):int((x + w + 6) * sx)] = True
    ink = (g < 140) & ~covered
    rows = np.where(ink.sum(axis=1) > 2)[0]
    if not len(rows):
        return 0, 0
    bands, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 4:
            bands.append((start, prev + 1)); start = r
        prev = r
    bands.append((start, prev + 1))
    clean = g.copy()
    clean[covered] = 255
    added = unread = 0
    with tempfile.TemporaryDirectory() as td:
        for y0, y1 in bands:
            if (y1 - y0) < 0.5 * med_h * sy:
                continue                                 # specks, underlines, a stray descender
            cols = np.where(ink[y0:y1].any(axis=0))[0]
            x0, x1 = int(cols[0]), int(cols[-1]) + 1
            if (x1 - x0) < 0.25 * med_w * sx:
                continue                                 # short items are recover_standalone's job
            pad = 6
            cy0, cx0 = max(0, y0 - pad), max(0, x0 - pad)
            got = _read_band(clean[cy0:y1 + pad, cx0:x1 + pad], td, f"l{y0}")
            if not got:
                unread += 1
                continue
            to_page = lambda b: [(cx0 + b[0]) / sx, (cy0 + b[1]) / sy, b[2] / sx, b[3] / sy]
            # a line of text, not a logo or ornament read as characters ("0002")
            got = [g for g in got if len(re.findall(r"[A-Za-z]{2,}", g[0])) >= 2]
            if not got:
                unread += 1
                continue
            for text, box, words in got:
                # a re-read line often closes a double quote with a single one ("fuzzy' -> "fuzzy")
                fixq = lambda t: re.sub(r'("[^"\'\s][^"\']{0,40})\'(?=[\s,.;:!?]|$)', r'\1"', t)
                text = fixq(text)
                words = [{**w, "text": fixq(w["text"])} for w in words]
                ocr["lines"].append({"text": text, "box": to_page(box), "confidence": 0.5, "recovered_missed_line": True,
                                     "words": [{"text": w["text"], "box": to_page(w["box"])} for w in words]})
                added += 1
    if added:
        ocr["lines"].sort(key=lambda l: (l["box"][1], l["box"][0]))
    return added, unread


def edge_softness(gray, box, sx: float = 1.0, sy: float = 1.0):
    """How soft a line's letter edges are: mid-tone pixels per edge pixel of the dark strokes. Type the
    reader draws is crisp (0.5-0.85); words that are part of a picture scaled into the page (a cover, a
    title-page image, a logo, an advertisement) are blurred (1.4 and up). None when the box has no
    contrast."""
    import numpy as np
    x, y, w, h = box
    r = gray[max(0, int(y * sy)):int((y + h) * sy), max(0, int(x * sx)):int((x + w) * sx)].astype(np.int32)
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


_COMMON = set("a an and are as at be but by for from has have he her his i in is it its me my no not of on or our she so that the their them they this to us was we were what when which who will with you your".split())


def separate_figure_text(ocr: dict, reader_text: list[str], image_path) -> int:
    """Words printed inside a picture (a book cover, a diagram's labels, a logo) are not the book's text:
    the reader's own text for the page never contains them. An OCR line is moved out of `lines` into
    `figure_lines` (so the PDF's text layer, the source text and links leave it out; the picture keeps
    it) when
      - its words are not in the reader's text for the page (< 60% found), and
      - it sits on or next to non-text ink (a photo, the strokes of a diagram), or is itself drawn in
        soft greys with no solid black (words inside a scaled picture such as a logo).
    The second test keeps real text the reader's text happens to lack. Independently of the reader's
    text, a line whose letters have soft edges (edge_softness) is part of a picture, and a page where
    most lines do is a picture page (a cover, an image title page, an advertisement): all of its lines
    move. Returns the number moved."""
    import numpy as np
    from PIL import Image
    from .analysis import find_figures
    lines = ocr.get("lines", [])
    with Image.open(image_path) as im:
        rgb = np.asarray(im.convert("RGB")).astype(np.int32)
    arr = (rgb[..., 0] * 299 + rgb[..., 1] * 587 + rgb[..., 2] * 114) // 1000
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    W, H = float(ocr.get("width") or arr.shape[1]), float(ocr.get("height") or arr.shape[0])
    sx, sy = arr.shape[1] / W, arr.shape[0] / H
    # 1. words drawn as part of a picture have soft edges; a page where most lines do is a picture page
    soft = {id(l): edge_softness(arr, l["box"], sx, sy) for l in lines if l.get("box")}
    measured = [v for v in soft.values() if v is not None]
    picture_page = bool(measured) and sorted(measured)[len(measured) // 2] >= SOFT_EDGES
    moved = [l for l in lines if l.get("box") and (picture_page or (soft.get(id(l)) or 0) >= SOFT_EDGES)]
    if picture_page:
        ocr["picture_page"] = True
    if not reader_text:
        if moved:
            ids = {id(l) for l in moved}
            ocr["lines"] = [l for l in lines if id(l) not in ids]
            ocr.setdefault("figure_lines", []).extend(moved)
        return len(moved)
    joined = " ".join(reader_text).translate(_LOOKALIKE).lower()
    vocab = set(re.findall(r"[a-z0-9]{2,}", joined))
    letters = re.sub(r"[^a-z0-9]", "", joined)

    def in_reader(line) -> bool:
        toks = re.findall(r"[a-z0-9]{2,}", (line.get("text") or "").translate(_LOOKALIKE).lower())
        if not toks:
            return True                          # punctuation, single characters: not for this rule
        content = [t for t in toks if t not in _COMMON]
        toks = content or toks                   # "The Freedom Of": "the" and "of" prove nothing
        found = sum(1 for t in toks if t in vocab or t in letters)
        return found / len(toks) >= 0.6

    rwords = re.findall(r"[a-z0-9]+", joined)

    def phrase_in_reader(line) -> bool:
        """The line's words, in order, appear in the reader's text (a near match allows OCR slips)."""
        from difflib import SequenceMatcher
        lw = re.findall(r"[a-z0-9]+", (line.get("text") or "").translate(_LOOKALIKE).lower())
        if not lw:
            return True
        n = len(lw)
        for i in range(0, max(1, len(rwords) - n + 1)):
            if SequenceMatcher(None, lw, rwords[i:i + n]).ratio() >= 0.85:
                return True
        return False

    figs = None
    for l in lines:
        if not l.get("box") or any(l is m for m in moved):
            continue
        x, y, w, h = l["box"]
        win = (slice(max(0, int(y * sy)), int((y + h) * sy)), slice(max(0, int(x * sx)), int((x + w) * sx)))
        r, c = arr[win], chroma[win]
        inked = r < 215
        # type drawn by the reader has solid black in its strokes (12-28% of a line's box); words that are
        # part of a scaled picture (a logo, a photographed cover) are all soft greys. Coloured type (an
        # orange or blue link) has no black either, so only grey lines count. A soft grey line stays only
        # if the reader's text has it as a phrase (its words alone may also be in the text nearby).
        if r.size and inked.any() and (r <= 40).mean() < 0.02 and c[inked].mean() < 25:
            if not phrase_in_reader(l):
                moved.append(l)
            continue
        if in_reader(l):
            continue
        if figs is None:
            # non-text ink only: every OCR line's box is masked, so a figure is never made of the words
            figs = find_figures(arr, lines, W, H, min_frac=0.003)
        m = h * 1.5
        for f in figs:
            fx, fy, fw, fh = f["bbox"]
            if x < fx + fw + m and fx - m < x + w and y < fy + fh + m and fy - m < y + h:
                moved.append(l)
                break
    if moved:
        ids = {id(l) for l in moved}
        ocr["lines"] = [l for l in lines if id(l) not in ids]
        ocr.setdefault("figure_lines", []).extend(moved)
    return len(moved)


def cover_meta(ocr: dict, known_title: str = "", known_author: str = "") -> dict:
    """Title and author as printed on a cover page (a picture with no reader text), read from its OCR.
    The title is the cover's lines whose words all belong to the known title (in top-to-bottom order),
    the author is the line that matches the known author. With nothing on record it lists the cover's
    lines, largest type first. Also says whether the cover agrees with the title and author on record."""
    from difflib import SequenceMatcher
    norm = lambda t: " ".join(re.findall(r"[a-z0-9]+", (t or "").replace("&", " and ").translate(_LOOKALIKE).lower()))
    title = re.sub(r"\s*\([^)]*\)\s*$", "", known_title or "")        # "(links v3)": a workspace label
    lines = sorted([l for l in ocr.get("lines", []) if (l.get("text") or "").strip()], key=lambda l: l["box"][1])
    if not lines:
        return {}
    out: dict = {}
    author_line = None
    if known_author:
        best = max(lines, key=lambda l: SequenceMatcher(None, norm(l["text"]), norm(known_author)).ratio())
        if SequenceMatcher(None, norm(best["text"]), norm(known_author)).ratio() >= 0.8:
            author_line = best
    if author_line:
        out["author"] = author_line["text"].strip()
    rest = [l for l in lines if l is not author_line]
    tw = set(norm(title).split())
    if not tw:
        # nothing on record to recognise: keep the cover's lines, largest type first, for a person to read
        out["lines"] = [l["text"].strip() for l in sorted(lines, key=lambda l: -l["box"][3])[:8]]
        return out
    t_lines = [l for l in rest if norm(l["text"]) and set(norm(l["text"]).split()) <= tw]
    if t_lines:
        out["title"] = " ".join(l["text"].strip() for l in t_lines)
        last = max(rest.index(l) for l in t_lines)
        nxt = rest[last + 1] if last + 1 < len(rest) else None
        if nxt is not None and len(norm(nxt["text"]).split()) >= 3 and not set(norm(nxt["text"]).split()) <= tw:
            out["subtitle"] = nxt["text"].strip()
    if title:
        out["title_matches_record"] = bool(t_lines) and set(norm(out.get("title", "")).split()) >= tw
    if known_author:
        out["author_matches_record"] = author_line is not None and \
            SequenceMatcher(None, norm(out.get("author", "")), norm(known_author)).ratio() >= 0.8
    return out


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
        band = g[max(0, int(y * sy)):int((y + h) * sy), x0:x1]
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
            continue        # most of the box is "empty": a thin glyph (a "1") or faint ink, not padding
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
