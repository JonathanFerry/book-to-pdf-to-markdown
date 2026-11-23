# CLAUDE.md — personal-book-capture

Jonathan's private tool for turning authorized book sources into validated searchable PDFs.
Personal project. Read README.md, then docs/ARCHITECTURE.md before changing code.

## Hard rules

- **No book content in Git, ever.** No PDFs, EPUBs, images, OCR output, manifests, summaries,
  highlight notes, Drive ids or credentials. The pre-commit and pre-push hooks
  (`tools/check_no_content.py`) enforce this; never bypass them (`--no-verify` is forbidden).
  Tests generate their fixtures at run time.
- **No uploads** to Google Drive unless Jonathan authorizes the specific upload; `uploads_enabled`
  stays false in `~/Documents/context/book-notes/book-capture/workspace/config.toml` otherwise.
- **No circumvention**: no DRM removal, no bypass of protected windows or platform controls, no
  stealth automation. A blocked title is SKIPPED with a reason.
- **Never claim completeness a check did not prove.** Heuristics flag; they never upgrade a book to
  PDF_READY. Keep `validate.py`'s rules honest.
- **Never delete captures.** Quarantine (`captures/.orphans/`) instead.
- The summary framework (`~/Documents/context/book-notes/summary-framework/`) and the book-notes
  project are read-only from here; changes need Jonathan's approval.
- Commits only for this repo, with the repo-local identity (JonathanFerry noreply address); never
  the work account.

## Development

```bash
bash scripts/setup.sh
.venv/bin/python -m unittest discover -s tests -t .
bin/bookcap doctor
```

`native/BookcapNative.swift` is rebuilt automatically when newer than the binary.
The capture engine is tested against `bookcap/capture/sim.py` (virtual clock, fault injection):
add a fault there and a test in `tests/test_capture_engine.py` for every new failure mode.
