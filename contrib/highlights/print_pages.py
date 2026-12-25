"""The printed page Apple Books saved with each highlight, for the library build (contrib/library/build_library.py).
Usage: python3 -I print_pages.py <AEAnnotation.sqlite> <report.json> <out.json>

Reads a WORKING COPY of the database, and the report of extract_books.py, which says which note is which book.
Writes {"notes": {note file: [{"text": the highlight's first words, "page": "41"}]}}. Only highlights Apple saved a
page with are listed (newer ones, in books with a print page map)."""

import collections
import json
import sqlite3
import sys

KEEP = 400  # characters: enough to tell one highlight from another


def collect(con, files):
    """files: the report's entries. Returns {note file: [{"text", "page"}]} in the database's order."""
    rows = collections.defaultdict(list)
    for asset, text, page in con.execute(
        "SELECT ZANNOTATIONASSETID, ZANNOTATIONSELECTEDTEXT, ZFUTUREPROOFING1 FROM ZAEANNOTATION "
        "WHERE ZANNOTATIONTYPE=2 AND ZANNOTATIONDELETED=0 AND ZFUTUREPROOFING1 IS NOT NULL ORDER BY Z_PK"
    ):
        if (text or "").strip() and str(page).strip():
            rows[asset].append({"text": text.strip()[:KEEP], "page": str(page).strip()})
    return {f["file"]: rows[f["asset_id"]] for f in files if rows.get(f.get("asset_id"))}


def main():
    if len(sys.argv) != 4:
        sys.exit("usage: print_pages.py <AEAnnotation.sqlite> <report.json> <out.json>")
    con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    try:
        notes = collect(con, json.load(open(sys.argv[2], encoding="utf-8"))["files"])
    except sqlite3.OperationalError as e:  # an Apple Books version that keeps no page with a highlight
        print(f"no printed pages saved with the highlights ({e})")
        notes = {}
    finally:
        con.close()
    with open(sys.argv[3], "w", encoding="utf-8") as f:
        json.dump({"notes": notes}, f, ensure_ascii=False, indent=1)
    print(f"printed pages: {sum(map(len, notes.values()))} highlights in {len(notes)} books")


if __name__ == "__main__":
    main()
