# CLAUDE.md — book-to-pdf-to-markdown

A tool for turning authorized book sources (an existing PDF or DRM-free EPUB, photos of a print book, or
an Apple Books title you may capture) into a validated, searchable PDF and its page-cited Markdown text.
Read README.md, then docs/ARCHITECTURE.md, before changing code.

Machine-specific paths and personal rules go in `CLAUDE.local.md` (gitignored), not here.

## Hard rules

- **No book content in Git, ever.** No PDFs, EPUBs, images, OCR output, manifests, summaries,
  highlight notes, Drive ids or credentials. The pre-commit and pre-push hooks
  (`tools/check_no_content.py`) enforce this; never bypass them (`--no-verify` is forbidden).
  Tests generate their fixtures at run time.
- **No uploads** unless the operator authorizes the specific upload; `uploads_enabled` stays false in
  `<workspace>/config.toml` otherwise.
- **No circumvention**: no DRM removal, no bypass of protected windows or platform controls, no
  stealth automation. A blocked title is SKIPPED with a reason.
- **Never claim completeness a check did not prove.** Heuristics flag; they never upgrade a book to
  PDF_READY. Keep `validate.py`'s rules honest.
- **Never delete captures.** Quarantine (`captures/.orphans/`) instead.
- **Summary framework.** The framework's documents live outside Git and change only with the operator's
  approval. Its checker code is canonical here and tested: the summary checker in
  `contrib/bookcap_contrib/fwtools/`, the Markdown full-text check in `bookcap/fwtools/`. Agent briefs are
  in `contrib/bookcap_contrib/briefs/` and use invented examples only.
- **No highlights in the pipeline.** No bookcap stage reads, requires or passes on a highlight note. The
  separate, optional `contrib/highlights/` scripts make those notes from the reader's own data; keep the two apart.
- **No model calls in tests.** Production tests use the fake CLI in `tests/prodfix.py`.
- **Regression gate.** Before merging a change that can alter a book's PDF or text, run `bin/bookcap
  regress` (docs/OPERATOR_GUIDE.md) and merge only with no differences; quote its summary line in the PR.

## Development

```bash
bash scripts/setup.sh --dev
.venv/bin/python -m unittest discover -b -s tests -t .
.venv/bin/ruff check . && .venv/bin/ruff format --check .
bin/bookcap doctor
```

`native/BookcapNative.swift` is rebuilt automatically when newer than the binary.
The capture engine is tested against `bookcap/capture/sim.py` (virtual clock, fault injection):
add a fault there and a test in `tests/test_capture_engine.py` for every new failure mode.
