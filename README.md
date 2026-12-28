# book-to-pdf-to-markdown

[![checks](https://github.com/JonathanFerry/book-to-pdf-to-markdown/actions/workflows/checks.yml/badge.svg)](https://github.com/JonathanFerry/book-to-pdf-to-markdown/actions/workflows/checks.yml)
[![release](https://img.shields.io/github/v/release/JonathanFerry/book-to-pdf-to-markdown)](https://github.com/JonathanFerry/book-to-pdf-to-markdown/releases/latest)
[![license](https://img.shields.io/github/license/JonathanFerry/book-to-pdf-to-markdown)](LICENSE)
![macOS](https://img.shields.io/badge/platform-macOS-lightgrey)

A macOS command-line tool that turns a book into a **searchable PDF** and **Markdown where every passage
cites its page**, and checks its own work before calling it done.

## At a glance

- **Checked output.** On the Mac, every PDF it builds is read back with three independent PDF engines (Poppler, pypdf
  and Apple PDFKit). A book ends as `PDF_READY` only when every check passes. Otherwise it stops at `NEEDS_REVIEW` with the
  reason, until you've looked and accepted it with `bookcap accept` (your note is recorded).
- **Measured accuracy.** 42 public-domain books, drawn at random (printed 1819 to 1928) and compared with proofread
  text ([benchmark, method and known problems](docs/BENCHMARK.md), measured on macOS 27.3):

  | Wrong, over all pages (95% interval) | Characters | Words |
  |---|---|---|
  | All 42 books | 1.19% (0.64% to 1.79%) | 2.67% (1.57% to 3.71%) |
  | The 12 books not used to develop or check the rules | 1.58% (0.48% to 3.26%) | 2.81% (1.15% to 5.45%) |

  That includes dense columns and maps. Half of the 42 books have at least 99.75% of characters correct; the worst has
  10.34% wrong.
- **Safe to interrupt, and it asks when in doubt.** An interrupted run or capture resumes where it stopped. Pages the
  checks doubt are flagged for a person to look at; no heuristic can pass a book.
- **Tests.** 1,549, covering 85% of the `bookcap` package on macOS and 82% on Linux, where the macOS-only tests can't
  run (lines and branches). They include interrupted runs and damaged files.
- **Sources.** PDFs, DRM-free EPUBs, photos of a print book, and Apple Books titles, for books you're allowed to
  use. Text recognition runs on the Mac (Apple Vision).

![A scanned page with no text layer; the same page after conversion, with a phrase selected in its new text layer; and the Markdown that cites the phrase under the marker PDF 3](docs/img/before-after.png)

<sub>Generated from the invented demo book in [examples/demo.py](examples/demo.py) by
[scripts/readme_figure.py](scripts/readme_figure.py). Page 3 starts as an image with no text; after
conversion the phrase is selectable in the PDF and sits under `⟦PDF 3⟧` in the Markdown.</sub>

Jonathan Ferry designed, directed and verified this project. [Claude Code](https://claude.com/claude-code)
(Anthropic's Claude) wrote most of the code as his co-author. Commits from 18 December 2026 on credit it by
name; it worked on earlier ones too.

## Quick start

Needs macOS 14+, Xcode command-line tools, `brew install poppler qpdf` and Python 3.12+.

```bash
git clone https://github.com/JonathanFerry/book-to-pdf-to-markdown.git && cd book-to-pdf-to-markdown
bash scripts/setup.sh                 # 1. .venv, native Swift helper, git hooks
bin/bookcap doctor                    # 2. checks every tool and macOS permission
.venv/bin/python examples/demo.py     # 3. converts a generated 3-page book in a temporary folder
```

The demo builds a PDF whose pages 2 and 3 are scans with no text, converts it with the real command line,
finds a phrase from page 3 under `⟦PDF 3⟧` in the Markdown and on page 3 of the PDF's text layer, then
kills and resumes a simulated capture. It takes a few seconds; a recorded run is in
[docs/DEMO.md](docs/DEMO.md). Then, with a book of your own:

```bash
bin/bookcap add-pdf ~/Books/Some.pdf --title "Some Title" --author "A. Author"
bin/bookcap run <book>        # re-run the same command to resume after any interruption
bin/bookcap qa <book> --out ~/review.html   # page-by-page review of anything flagged
```

A converted book ends at `PDF_READY`; `run` prints where its searchable PDF and Markdown are (the
book's `output/` folder in the workspace). `qa` writes its report to the book's `qa/report.json`, and
with `--out` an HTML page of the flagged pages. `add-epub`, `add-photos` and `add-books` register the
other sources. The [operator guide](docs/OPERATOR_GUIDE.md) covers every command and setting.

## Features

- **Four sources, one output.** PDFs, DRM-free EPUBs, photos of a print book and Apple Books titles all
  end as a searchable PDF (an EPUB is kept as it is) plus page-cited Markdown.
- **Page citations.** `⟦PDF 41 · p. 29⟧` gives the PDF page and the number printed on it; headings come
  from the book's contents page or outline. [Formats per source](docs/DESIGN.md#sources-and-citation-formats).
- **Local OCR.** Apple Vision runs on the Mac, cached by image hash. Nothing is uploaded unless you turn
  it on.
- **Verified, resumable capture.** Apple Books pages are captured screen by screen; every page turn is
  proven, and a crash resumes from the journal with each page kept exactly once.
- **Checked output.** A completeness gate, a text layer read back by three PDF engines, and `bookcap qa`
  for a page-by-page review. Uncertain text is marked `⟦issue: …⟧` instead of guessed.
- **Scripts.** Tuned mostly on Latin-script books. Cyrillic and Simplified Chinese are tested end to end
  (EPUB, text PDF, scan); Chinese scans need `ocr_languages = "zh-Hans,en-US"` in config.toml. Greek is not
  supported for scans (Apple Vision can't read it); a Greek PDF's text layer is kept without an OCR check.
  Right-to-left text (Arabic, Hebrew) is supported only in EPUBs, whose text is kept in its logical order: a
  PDF, scan or photo book written in it stops at `NEEDS_REVIEW` and says so.
  [What is tested](docs/OPERATOR_GUIDE.md#scripts-and-languages).

## How it works

```mermaid
flowchart LR
    A[PDF / photos] --> P[page images<br/>or existing PDF]
    E[DRM-free EPUB] -->|kept as is| M
    B[Apple Books capture] -->|journal: resume<br/>after a crash| P
    P --> O[Apple Vision OCR<br/>+ counted repairs]
    O --> N[analyze: order,<br/>printed page numbers]
    N --> F[searchable PDF]
    F --> V{validate}
    V -->|all checks pass| R[PDF_READY]
    V -->|a check fails| Q[NEEDS_REVIEW<br/>with the reason]
    R --> M[structure +<br/>page-cited Markdown]
```

- **`bookcap/` (the converter).** Each source route only has to produce page images or an existing PDF;
  OCR, analysis, PDF building and validation are shared. Every stage writes its result to a per-book
  manifest with atomic writes, so `run` skips finished stages and picks up where it stopped.
- **Capture journal.** The Apple Books route appends each verified screen to an fsync'd journal before
  moving on. A new process replays the journal and continues; screens it can't match are moved aside,
  never deleted.
- **QA.** `validate.py` decides `PDF_READY` or `NEEDS_REVIEW`; `pdfverify.py` reads every PDF back with
  poppler, pypdf and Apple PDFKit; `bookcap qa` flags pages for a human look.
- **`contrib/` (optional).** A searchable library with Apple Books highlights pinned to their pages, and
  the owner's LLM summary workflow, off unless config.toml sets `summary_handoff = true`. It imports
  `bookcap`; `bookcap` loads it only for that opt-in hand-off. See [contrib/README.md](contrib/README.md).
- **Leak guard.** `tools/check_no_content.py` runs in the pre-commit, commit-msg and pre-push hooks and
  in CI, there over the whole history. It refuses book files (renamed ones too), images outside `docs/img/`,
  exported book text, titles from a local list, secrets and private paths, to keep book content out of the
  repository.

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Design choices

- **Prove each page turn instead of counting pages.** A page count can match when one press turned two
  pages and another turned none. After each turn the capture steps back once and requires the screen
  it last saved. [Why, and the tests](docs/DESIGN.md#why-every-page-turn-is-proven).
- **Stop rather than guess.** Heuristics can flag a page but never promote a book to `PDF_READY`; a
  failed check stops the book with its reason.
- **Resumable by construction.** Append-only journals and atomic manifest writes. Tests simulate crashes
  during a page turn, a screenshot, a file rename and a journal write.
- **Repairs only by checkable rules.** An OCR word changes only against the reader's own text or by a
  single known confusion to a word the book uses, and every change is counted.
  [The rules](docs/DESIGN.md#how-text-is-repaired-and-where-it-stops).
- **Test UI automation without the UI.** A reader simulator with a virtual clock injects double turns,
  skipped pages and crashes, so the capture engine is tested in CI with no app or screen.
- **Keep the converter small and the repo clean.** Optional workflows live in `contrib/`, tests generate
  their fixtures at run time, and the leak guard checks every commit for book content.

## Requirements

- macOS 14 or newer (Apple Vision, PDFKit and Apple Books capture are macOS-only).
- Xcode command-line tools (`swiftc` builds the native helper), Homebrew `poppler` and `qpdf`.
- Python 3.12+ (CI tests 3.12 on Linux and 3.13 on macOS).
- Apple Books capture only: Accessibility and Screen Recording permission for the app you run
  `bookcap` from, and macOS set to English.

Books and output live in a workspace folder outside the repository (`$BOOKCAP_HOME`, or a `workspace`
folder next to it). Install from the checkout (`scripts/setup.sh`, or `pip install -e .`); a plain
`pip install .` can't find the native helper and says so. [Install details](docs/DESIGN.md#install-details).

## Testing and CI

```bash
bash scripts/setup.sh --dev
.venv/bin/python -m unittest discover -b -s tests -t .
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

- 1,549 tests. GitHub Actions runs three jobs on every pull request: Linux (leak guard, Ruff, mypy,
  every test that doesn't need macOS, a package build), macOS (the full suite, including Vision OCR and
  PDFKit) and safeguards (the leak guard over the whole history, a vulnerability audit of the dependencies).
- Coverage, lines and branches: 82% on Linux, where the macOS-only tests skip, and 85% on macOS.
- A release is published only from the commit of `main` that all three jobs passed on.
- All fixtures are generated at run time; no book content is needed.
- On Linux the tests need `poppler-utils`, `qpdf` and a system word list (`wamerican` on Debian and Ubuntu). Tests
  that need the word list are skipped without it.
- Before merging a change that could alter a book's text, `bin/bookcap regress` rebuilds a private
  reference set and compares it page by page.

What the tests prove, and what stays heuristic: [docs/TESTING.md](docs/TESTING.md).

## Limitations

- macOS only.
- Apple Books capture drives the app's interface: the Mac must stay unlocked and awake, and it costs
  about three key presses per page.
- Built and tested on a personal library of about 80 books; the demo shows behaviour, not accuracy.
- OCR isn't perfect. On 42 public-domain books drawn at random (1819 to 1928, 15 pages each), 1.2% of characters and
  2.7% of words differ from proofread transcriptions; half the books have at least 99.75% of characters
  correct, and 30 of the 42 have more than 99%. The 12 books the rules were not developed or checked on have 1.6% of
  characters wrong (95% interval 0.5% to 3.3%) and 2.8% of words. All 42 are English works that volunteers
  proofread on Wikisource, so other books can differ. The single worst book has 10.34% wrong: a cookery book
  whose words are read nearly all correctly, but whose ingredient lists, set side by side, come out in the wrong
  order. Two books in dense columns make up 28% of the
  character errors. Dictionaries and magazines in small type and two
  columns are harder: 4% on five of them, and 6% on the last 60 magazine pages with pictures, not counting where a caption
  stands. Apple Vision is part of macOS, so the figures can change with it.
  [Benchmark, known problems and how to repeat it](docs/BENCHMARK.md).

## Legal use

Use it only on books you're allowed to copy for your own use. It does no DRM removal, no bypassing of
protected windows or platform controls, no credential extraction and no stealth automation. A window
that refuses capture is reported and skipped, and encrypted PDFs are skipped, not decrypted. Apple Books
jobs need a recorded reason the capture is permitted. The tool records the reason but can't judge it, and
owning the book isn't enough by itself.

## Documentation

| Doc | Covers |
|---|---|
| [OPERATOR_GUIDE.md](docs/OPERATOR_GUIDE.md) | every command, review, recovery, batches |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | modules, stages, state, each source route |
| [DESIGN.md](docs/DESIGN.md) | page-turn proof, text repair rules, citation formats, install details |
| [TESTING.md](docs/TESTING.md) | what the tests prove |
| [BENCHMARK.md](docs/BENCHMARK.md) | measured OCR accuracy on public-domain scans |
| [DEMO.md](docs/DEMO.md) | a recorded demo run |
| [LIBRARY.md](docs/LIBRARY.md), [PRODUCTION.md](docs/PRODUCTION.md) | the optional `contrib/` library and summary stage |

## Forking and contributions

Fork it, change it, build on it: that's what it's for. I'm not taking pull requests or issues;
this repository stays a working personal tool.

## License and credit

[Apache License 2.0](LICENSE). If you redistribute this code or a derivative, keep the
[NOTICE](NOTICE) file with it. To cite it, use GitHub's **Cite this repository** button
([CITATION.cff](CITATION.cff)).

Derived from [masterleopold/book-capture](https://github.com/masterleopold/book-capture) by Yoichiro
Hara (MIT; its licence is kept in [LICENSE-UPSTREAM-MIT](LICENSE-UPSTREAM-MIT)). The capture loop, OCR
wrapper, PDF handling, photo import and orchestration were rewritten; see
[docs/upstream-audit.md](docs/upstream-audit.md).
