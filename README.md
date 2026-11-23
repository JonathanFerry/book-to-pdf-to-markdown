# personal-book-capture

Turn an authorized book source — an existing PDF, photographs of a physical book, or an Apple
Books title you may capture — into a **validated, searchable PDF**, with every step resumable and
every uncertainty reported instead of hidden. Built for a personal library of about 80 books.

Derived from [masterleopold/book-capture](https://github.com/masterleopold/book-capture) (MIT),
commit `ab057b8`. See [NOTICE.md](NOTICE.md) and [docs/upstream-audit.md](docs/upstream-audit.md).

## What it does

```
source ──► acquire ──► OCR ──► analyze ──► searchable PDF ──► validate ──► derived text ──► summary handoff
          (PDF / photos /        (Vision,    (order, page        (3 extractors,     (framework     (summary-framework
           Apple Books)          cached)      numbers, flags)     render, search)    part A draft)   does the summary)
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
* **Your highlights stay out.** Reader markup in a PDF is stripped from the permanent copy; the
  summary handoff never uses highlight notes.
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
bin/bookcap run <book>              # process (resumes automatically)
bin/bookcap status                  # every book; also ~/Documents/context/book-notes/book-capture/workspace/status.md and status.json
```

The operator guide covers everything else: [docs/OPERATOR_GUIDE.md](docs/OPERATOR_GUIDE.md).

## Documentation

| | |
|---|---|
| [docs/OPERATOR_GUIDE.md](docs/OPERATOR_GUIDE.md) | daily use: commands, what is manual, what runs unattended |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | stages, manifest, states, capture algorithm, completeness rules |
| [docs/TESTING.md](docs/TESTING.md) | what each test proves and what stays heuristic |
| [docs/PILOT_AND_ACCEPTANCE.md](docs/PILOT_AND_ACCEPTANCE.md) | pilot method, results, scale-up criteria |
| [docs/INTEGRATION_PLAN.md](docs/INTEGRATION_PLAN.md) | summary framework and Google Drive integration |
| [docs/upstream-audit.md](docs/upstream-audit.md) | upstream review, issue #2, what changed |

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -t .      # 50 tests, ~1 minute, macOS
```

## Legal and safety limits

Personal knowledge preservation only. No DRM circumvention, no bypass of protected rendering or
platform controls, no credential extraction, no stealth automation. A window that refuses capture
or captures black is reported and skipped. Apple Books jobs require a recorded authorization note;
purchase alone is not treated as permission. Encrypted PDFs are skipped, not decrypted.
