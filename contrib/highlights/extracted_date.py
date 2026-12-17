"""The `extracted:` date a highlight note carries.

A note is stamped with the day its content was extracted. A note whose content did not change keeps the date of
the installed copy, so it stays byte-identical to it: refresh_highlights.py tells unchanged notes from changed
ones by SHA-256.
"""

import datetime
import pathlib
import re

LINE = re.compile(r"^extracted: *(.*)$", re.M)


def stamp(text: str, installed: pathlib.Path, today: str | None = None) -> str:
    """`text` (a note whose front matter has an `extracted:` line) with that line's date filled in: the date of
    `installed` when the two notes differ only in that date, else today."""
    date = today or datetime.date.today().isoformat()
    if installed.is_file():
        old = installed.read_text(encoding="utf-8")
        m = LINE.search(old)
        if m and LINE.sub("extracted:", old, count=1) == LINE.sub("extracted:", text, count=1):
            date = m.group(1)
    return LINE.sub(f"extracted: {date}", text, count=1)
