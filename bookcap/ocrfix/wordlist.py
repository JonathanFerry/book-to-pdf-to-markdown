"""The system word list, used to tell an English word from a misreading."""

from __future__ import annotations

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
