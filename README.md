# book-to-pdf-to-markdown

Turn a book you are authorized to use (an existing PDF or DRM-free EPUB, photographs of a physical
book, or an Apple Books title you may capture) into a **validated, searchable PDF**, then
**page-cited Markdown text**. Every passage in the Markdown carries its printed page number, so any quote can be
traced back to the page it came from. Text the OCR could not read with certainty is flagged, never
guessed.

**Verified, not assumed.** No book is marked complete without independent evidence that no page is
missing. Every PDF is checked with three PDF engines, by search and against the page images. A
regression gate re-runs a reference set of books before any change that could alter a book's text
is merged. 640 automated tests; every step is resumable and nothing is ever deleted.

**Authorized sources only.** No DRM removal, no bypassing protected windows or platform controls.
A title that can't be captured within those rules is skipped with a reason.

Built for a personal library of about 80 books. Specified and QA'd by Jonathan Ferry; the code was
written with [Claude Code](https://claude.com/claude-code), with every change reviewed and approved
before merging.

Licensed under the [Apache License 2.0](LICENSE): use, fork and build on it freely; redistributions
must keep the [NOTICE](NOTICE) file. To cite it, use GitHub's "Cite this repository" button
([CITATION.cff](CITATION.cff)). Derived from
[masterleopold/book-capture](https://github.com/masterleopold/book-capture) (MIT, commit `ab057b8`;
its licence is kept in [LICENSE-UPSTREAM-MIT](LICENSE-UPSTREAM-MIT)). See
[docs/upstream-audit.md](docs/upstream-audit.md) for what changed.

## What it does

```
source ──► acquire ──► OCR ──► analyze ──► permanent PDF/EPUB ──► validate ──► structure ──► source text
          (PDF / EPUB /   (Vision,  (order, page   (searchable PDF only     (3 extractors,  (contents page  (derived,
           photos / Books) cached)   numbers, flags) for image sources)      render, search) or outline)     locked)
   ──► library-tools (outside this repo): the book's library file = full text + Jonathan's highlights
   ──► Drive upload, only with Jonathan's OK
   (on request only) bookcap produce ─► summary + checks ─► approve ─► upload
```

* **One pipeline for three routes.** Each route only produces page images or an existing PDF;
  OCR, analysis, PDF building, validation and the summary handoff are shared.
* **Capture you can trust.** Every Apple Books page turn is proven by stepping back and checking
  the previous screen, skipped screens are recovered, the end of the book needs positive evidence,
  and nothing is ever deleted. A crash or a closed lid loses nothing: `bookcap run` resumes.
* **Honest completeness.** A book is `PDF_READY` only with *independent* evidence that no page is
  missing. Otherwise it stops at `NEEDS_REVIEW` and says why.
* **Searchable PDFs that really work.** Invisible text layer per word; checked with poppler,
  pypdf and Apple PDFKit (Preview's engine), search, word positions and a visual comparison.
* **Your highlights stay out.** Reader markup in a PDF is stripped from the permanent copy; no
  stage reads highlight notes (summary-framework 3.2, decision D30). The library builder adds them
  afterwards, outside this repository.
* **One careful summary, checked (on request only, since 2026-12-10).** One writer agent, a mechanical checker (citations, exact
  quotations, copying, repetition, level lengths), one independent validator, targeted corrections
  and a recheck of the changed passages; checkpointed, with bounded retries and a cost ledger.
* **Nothing leaves the Mac.** No uploads during development; a leak guard blocks book content,
  images, PDFs, manifests and secrets from Git.

## Install (macOS)

```bash
bash scripts/setup.sh
```

Needs: macOS 14+, Xcode command-line tools (`swiftc`), Homebrew `poppler` and `qpdf`, Python 3.11+.
For Apple Books capture only: grant **Accessibility** and **Screen Recording** to the app you run
`bookcap` from (System Settings › Privacy & Security). `bin/bookcap doctor` checks everything.

## Use

```bash
bin/bookcap add-pdf ~/Books/Some.pdf --title "Some Title" --author "A. Author"
bin/bookcap add-epub ~/Books/Some.epub --title "Some Title" --author "A. Author"
bin/bookcap add-photos ~/Pictures/Book --title "Print Book" --author "B" --expected-range 1 320
bin/bookcap add-books --title "Title in Books" --author "C" --authorized "why this capture is permitted"
bin/bookcap run <book>              # source stages (resumes automatically)
bin/bookcap qa <book> --out "~/Downloads/Book capture review/QA - <title>.html"   # page-by-page check; review file of flagged pages
bin/bookcap qa <book> --accept "188 263" --note "…"   # record passed flags so later runs leave them out
bin/bookcap meta <book> --set category=Productivity read=2021-03-22
# then pull highlights and rebuild the library: docs/LIBRARY.md
# summaries only on request: bin/bookcap produce / approve (docs/PRODUCTION.md)
bin/bookcap status                  # every book; also <workspace>/status.md and status.json
```

The operator guide covers everything else: [docs/OPERATOR_GUIDE.md](docs/OPERATOR_GUIDE.md).

## Documentation

| | |
|---|---|
| [docs/OPERATOR_GUIDE.md](docs/OPERATOR_GUIDE.md) | daily use: commands, what is manual, what runs unattended |
| [docs/LIBRARY.md](docs/LIBRARY.md) | after capture: Apple Books highlights, the searchable library, the leak guard |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | stages, manifest, states, capture algorithm, completeness rules |
| [docs/TESTING.md](docs/TESTING.md) | what each test proves and what stays heuristic |
| [docs/PILOT_AND_ACCEPTANCE.md](docs/PILOT_AND_ACCEPTANCE.md) | pilot method, results, scale-up criteria |
| [docs/INTEGRATION_PLAN.md](docs/INTEGRATION_PLAN.md) | summary framework and Google Drive integration (applied in 3.0) |
| [docs/PRODUCTION.md](docs/PRODUCTION.md) | summary production: stages, runners, quality gates, uploads, batch use |
| [docs/upstream-audit.md](docs/upstream-audit.md) | upstream review, issue #2, what changed |

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -t .      # 59 tests, ~1 minute, macOS
```

## Legal and safety limits

Personal knowledge preservation only. No DRM circumvention, no bypass of protected rendering or
platform controls, no credential extraction, no stealth automation. A window that refuses capture
or captures black is reported and skipped. Apple Books jobs require a recorded authorization note;
purchase alone is not treated as permission. Encrypted PDFs are skipped, not decrypted.
