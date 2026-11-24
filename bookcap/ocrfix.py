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
