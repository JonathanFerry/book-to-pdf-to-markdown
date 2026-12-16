"""Garbled closing quotes in OCR text, and the book's own vocabulary."""

from __future__ import annotations

import re

from . import wordlist

# A run of Vietnamese-block letters, with i/l between them (never a trailing i/l that
# starts the next word: "ạẠạIf" keeps its "If"; see _fix_text for the vocabulary check);
# underscores touching the run belong to it ("_ằ_"). Also an i/l glued right after sentence
# punctuation ("strange?i"): in the pilot that was always a misread closing quote.
GARBAGE = re.compile(r"_?(?:[\u1E00-\u1EFF](?:[iIl](?![A-Za-z]))?)+_?|(?<=[.?!,;:])[iIl](?=[\s_\"']|$)")
WORD_AFTER = re.compile(r"^([iIl])([A-Za-z]+)")
WORD_BEFORE = re.compile(r"([A-Za-z]+)([iIl])$")
CONFUSABLE = str.maketrans({"I": "1", "l": "1", "i": "1", "|": "1", "O": "0", "o": "0"})


GLUED_I = re.compile(r"\b([A-Za-z]{3,})i\b(?!-)")


def strip_glued_i(text: str, vocab: dict[str, int], quote_open: bool) -> tuple[str, list[dict]]:
    """'Reporti Weekly' -> 'Report" Weekly' — only where a quotation is open at that point (so the
    i can only be its closing quote), the word with the i is not an English word, and the book
    uses the word without it. Never on a word that continues on the next line ("capabili-")."""
    reps: list[dict] = []
    d = wordlist.dictionary()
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
