# CLAUDE.md — personal-book-capture

Jonathan's private tool for turning authorized book sources into a searchable PDF (or the PDF/EPUB as is)
and its checked page text, which `~/Documents/context/book-notes/library-tools/` (outside this repo) turns
into the book's library file. Per-book summaries are closed (Jonathan, 2026-12-10): the summary stages run
only when he asks for one book. Personal project. Read README.md, then docs/ARCHITECTURE.md before changing code.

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
- **Never delete captures.** Quarantine (`captures/.orphans/`) instead. Exception: on 2026-12-10, with
  Jonathan's OK, every finished book's `captures/` and `ocr/` went to the Mac trash
  (workspace/TRASHED-2026-12-10.md); each book's `output/`, `pages.json` and manifest remain.
- The summary framework's documents (`~/Documents/context/book-notes/summary-framework/`) stay outside
  Git and change only with Jonathan's approval. Its checker code is canonical here, in
  `bookcap/fwtools/` (tested); the framework's `tools/` only launches it. Agent briefs are in
  `bookcap/briefs/` and use invented examples only.
- **No highlights.** No stage reads, requires or passes on a highlight note (`Markdown: …`).
- **No model calls in tests.** Production tests use the fake CLI in `tests/prodfix.py`.
- **Regression gate.** Before merging a change that can alter a book's PDF or text, run `bin/bookcap
  regress` (docs/OPERATOR_GUIDE.md) and merge only with no differences; quote its summary line in the PR.
  Since 2026-12-10 the set's saved screens are gone, so re-capture its books before the first regress.
  A book already on Drive is rebuilt only when a fix changes what its text says, not for looks.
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
