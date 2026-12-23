"""The pronoun "I" that OCR read as the digit "1" ("so 1 made arrangements"), in scans and photographs.

In many old typefaces the two look alike, and nothing on the page settles which it is; the words around it do. A
"1" becomes "I" only when the word after it is one that follows "I", and what stands before it can come before a
clause: a mark that ends one, or a word such as "that" or "when". A label or a number before it ("Chapter 1 was",
"No. 1 had") or a measure after it ("and 1 cup") never does. Words that also follow a number ("1 can", "1 left") need
OCR's own second reading of the line to say "I". The book must use "I" elsewhere. Each change is noted on its line.
"""

from __future__ import annotations

import re


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# what can follow "I" and hardly ever a number: verbs in the first person or the past, and the adverbs before them
_AFTER = _words(
    """
    am was have had will would shall should could might must do did don't didn't won't wouldn't shan't shouldn't
    couldn't mustn't can't cannot haven't hadn't wasn't ain't accept accepted acknowledge acted actually added
    admire admired admit admitted advise advised agree agreed allow allowed answer answered appeared applied
    apprehend approached arose arranged arrived ascended asked assure assured ate attempted attended awoke became
    beg began begged beheld believe believed belong bent blushed bought bowed broke brought built called came care
    cared carried caught ceased changed chose climbed closed come concluded confess confessed consented consider
    considered contented continue continued contrived cried crossed dare dared dealt decided declare declared
    decline declined delight deny descended deserve desire desired destroy determined detest devoted died discovered
    dislike dismissed doubt doubted drank dread dreaded dreamed dreamt drew drove durst dwelt earned eat embraced
    encountered endeavored endeavoured enjoy enjoyed enquired entered entertained entreated escaped even ever
    exclaimed expect expected experienced explained expressed fancied fancy fear feared feel fell felt fetched
    figured finally fled flew followed forbear forget forgot formed found gained gathered gave gazed get give
    glanced gnashed go got gradually grant grew grieved guess handed happened happen hardly hastened hate hated hear
    heard held hesitated hold hope hoped hurried imagine imagined implore inferred informed inquired insisted
    instantly intend intended interviewed introduced jumped kept kissed knelt knew knock knocked know laid lamented
    laughed lay learn learned learnt leaped leapt leave led lent lie liked listened lived loathe longed looked lost
    love loved made make managed maintain married mean meant mentioned merely met mistook moved needed never noticed
    obeyed observe observed obtained offered often opened ought overheard owe owed own paid passed paused perceive
    perceived persuaded pitied placed played pleaded possess possessed pray prayed prefer preferred prepared presume
    presumed pretended proceeded procured promised pronounced propose proposed protest proved pursued quickly quite
    quitted ran rather reached read realise realised realize realized really recall received recognised recognized
    recollect recollected recommend recovered refer referred reflected refused regained regard regarded regret
    regretted rejoice rejoiced relied remain remained remarked remember remembered repeat repeated replied reply
    resolved respect retired returned rode rose rushed said sang sank sat saw say scarcely secured seem seemed
    seized seldom selected send sent shook shouted showed shrank shuddered shut simply sincerely slept slipped
    smiled snatched soon sought speak spent spoke sprang spread started stayed stepped still stole stood stooped
    stopped strode strolled struck struggled studied submitted succeeded suffered suggested supposed suppose
    surveyed suspect suspected swear swore take talked taught tell thank therefore think thought threw thrust told
    took tossed touched traced travelled traveled tremble trembled tried trust trusted try turned understand
    understood undertook used usually ventured venture verily visited waited wake walked wander wandered want wanted
    watched went were wish wished withdrew woke wonder wondered wore worked write wrote yielded
    """
)
# these follow "I" and a number alike: "1 can", "1 cut", "the 1 left"
_EITHER = _words(
    """
    also always answer call can cook count cut deal do drink drive drop either exercise fall fight find fly hit keep
    left let like live long look may move need no not now offer once only order pass place plan play point present
    press pull put quit rest returned ride run saw see set shot show sit sleep squeal stand start state stay stop
    talk then travel visit wait walk watch well work
    """
)
_CLAUSE = _words(
    """
    after although and as because before but for here how if indeed lest nor now once or perhaps since so than that
    then there though thus till unless until what whatever when whence whenever where whether which while whilst
    whom why yet am are can cannot could did do had have may might must shall should was were will would don't
    didn't
    """
)
# these go on about a number too: "5 were black and 1 was white", "of these, 1 was lost"
_COUNTS = _words("was were had have did do is will would could should might must got came went died")
_SAID = _words("answered asked cried know replied said say think thought")
# what a number follows and "I" doesn't
_BEFORE_A_NUMBER = _words(
    """
    a about act an at book box by chapter class column day each episode every exactly figure from grade group his
    her in into item just least level line my no note number of on only over page paragraph part per phase plus
    point problem question round rule scene season section session stage step table the their this times to type
    under unit version volume week with year = + x v
    """
)
_ONE = re.compile(r"^([\"'\u201c\u2018(\[\u00ab]*)1((?:['\u2019](?:m|ll|ve|d))?)$")
_COMMA = re.compile(r"^([\"'\u201c\u2018(\[\u00ab]*)1(,)$")
_LONE_I = re.compile(r"(?<![\w.])I(?![\w.])")
_LONE_1 = re.compile(r"(?<![\w.,])1(?![\w.])")
_LABEL = re.compile(  # "No. 1 had", "Fig. 1 was", "Jan. 1 found": a number follows these, full stop and all
    r"^\W*(?:[a-z]|nos?|figs?|vols?|pp|chs?|chap|secs?|sect|arts?|pts?|bks?|pls?|cols?|exs?|eqs?|cf|ca|co|st|lt|rev|"
    r"jan|feb|mar|apr|june?|july?|aug|sept?|oct|nov|dec|mon|tues?|wed|thurs?|fri|sat|sun)\.$",
    re.I,
)


def _core(token: str) -> str:
    return token.strip("\"'\u201c\u201d\u2018\u2019()[]\u00ab\u00bb.,;:!?-\u2014").replace("\u2019", "'").lower()


def _starts_clause(before: str) -> bool | None:
    """Whether a clause can start after the word `before`: True, None (it can't be told), or False."""
    if not before:
        return None
    if _core(before) in _BEFORE_A_NUMBER or before in "=+":
        return False
    if _core(before) in _CLAUSE or not re.search(r"\w", before):  # (or an opening quotation mark on its own)
        return True
    end = before.rstrip("\"'\u201d\u2019)\u00bb")[-1:]
    if any(c.isdigit() for c in before) or (end == "." and _LABEL.match(before)):
        return False
    if end and end in ".!?;:,\u2014-":
        return True
    return False if before[:1].isupper() else None


def _second_reading(line: dict) -> bool:
    """Whether another reading of the line, OCR's own, has "I" where this one has "1"."""
    text = line.get("text") or ""
    return any(
        len(_LONE_I.findall(t)) > len(_LONE_I.findall(text)) and len(_LONE_1.findall(t)) < len(_LONE_1.findall(text))
        for t in (a.get("text") or "" for a in line.get("alternatives") or [])
    )


def is_pronoun(before: str, token: str, after: str, second: bool = False) -> bool:
    """Whether the token "1" between two words is the pronoun. `second`: OCR's second reading says so too."""
    if _COMMA.match(token):  # "thought 1, did my relatives"
        return second and _core(before) in _SAID
    m = _ONE.match(token)
    if not m:
        return False
    if m[2]:
        return True  # "1'll": no number is written so
    word = _core(after)
    clause = True if re.match('["\u201c\u00ab]', token) else _starts_clause(before)  # said "1 never saw it"
    if clause is False or not after[:1].islower():
        return False
    if word == "am" and _core(before) in ("until", "till", "before", "after", "since", "about", "around", "past"):
        return False  # a time of day
    if word in _AFTER and word not in _EITHER:
        counted = word in _COUNTS and (before.endswith(",") or _core(before) in ("and", "or", "which", "whom"))
        return second or (clause is True and not counted)
    return second and (word in _EITHER or word.endswith("ed") or word.endswith("ly")) and clause is True


def _neighbour(lines: list[dict], i: int, step: int) -> str:
    """The word that text runs on from (step -1) or into (step 1) past the end of line `i`, in the same column."""
    box = lines[i].get("box")
    for j in range(i + step, i + 4 * step, step):
        if not 0 <= j < len(lines):
            break
        other, toks = lines[j].get("box"), (lines[j].get("text") or "").split()
        if not box or not other or not toks:
            continue
        apart = step * (other[1] - box[1])
        if min(box[0] + box[2], other[0] + other[2]) > max(box[0], other[0]) and 0.5 * box[3] < apart < 3 * box[3]:
            return toks[0 if step > 0 else -1]
    return ""


def fix_pronoun(ocrs: list[dict]) -> int:
    """Set "I" for "1" where it is the pronoun, over a scanned book's pages. Returns how many were changed."""
    if sum(len(_LONE_I.findall(ln.get("text") or "")) for o in ocrs for ln in o.get("lines", [])) < 3:
        return 0
    n = 0
    for o in ocrs:
        lines = o.get("lines", [])
        for i, ln in enumerate(lines):
            toks = (ln.get("text") or "").split()
            if not any(_ONE.match(t) or _COMMA.match(t) for t in toks):
                continue
            words, second, was = ln.get("words") or [], _second_reading(ln), ln["text"]
            if words and [w.get("text") for w in words] != toks:
                continue  # the text layer is drawn from the words: both or neither
            for k, tok in enumerate(toks):
                before = toks[k - 1] if k else _neighbour(lines, i, -1)
                after = toks[k + 1] if k + 1 < len(toks) else _neighbour(lines, i, 1)
                if is_pronoun(before, tok, after, second):
                    toks[k] = tok.replace("1", "I", 1)
                    if words:
                        words[k]["text"] = toks[k]
                    n += 1
            if " ".join(toks) != " ".join(was.split()):
                ln["text"] = " ".join(toks)
                ln.setdefault("repairs", []).append({"kind": "pronoun", "before": was})
    return n
