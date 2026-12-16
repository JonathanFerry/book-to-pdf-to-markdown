# book-to-pdf-to-markdown

[![checks](https://github.com/JonathanFerry/book-to-pdf-to-markdown/actions/workflows/checks.yml/badge.svg)](https://github.com/JonathanFerry/book-to-pdf-to-markdown/actions/workflows/checks.yml)
[![release](https://img.shields.io/github/v/release/JonathanFerry/book-to-pdf-to-markdown)](https://github.com/JonathanFerry/book-to-pdf-to-markdown/releases/latest)
[![license](https://img.shields.io/github/license/JonathanFerry/book-to-pdf-to-markdown)](LICENSE)
![macOS](https://img.shields.io/badge/platform-macOS-lightgrey)

A macOS command-line tool for tracing a quotation back to the page it came from. It turns a book you're
allowed to use (an existing PDF, photos of a print book, or an Apple Books title you may capture) into a
**searchable PDF** and **Markdown where every passage carries its page number**. A DRM-free EPUB is
kept as it is, and its Markdown cites printed pages when the EPUB lists them, or paragraphs otherwise.

Conversion runs on your Mac, with Apple Vision for OCR where a page has no usable text. Every repair is
counted in the book's record, uncertain text is marked in the Markdown, and a book stops for your review
when a check it needs can't be passed. Summaries and Drive uploads are optional and off by default.

| Source | You get | Citations in the Markdown | What it needs |
|---|---|---|---|
| PDF | the PDF with a checked text layer (OCR added where a page has none) + Markdown | `⟦PDF n · p. m⟧`: PDF page, printed page | nothing; encrypted PDFs are skipped |
| DRM-free EPUB | the EPUB itself, kept as is + Markdown | `⟦p. m⟧` when the EPUB has a complete print page list, else `⟦¶ c.n⟧` (chapter, paragraph) | no DRM ([tests](tests/test_epub.py)) |
| Photos of a print book | a searchable PDF + Markdown | `⟦PDF n · p. m⟧` | the photos; an expected page range is checked |
| Apple Books | a searchable PDF + Markdown | `⟦PDF n · p. m⟧` | Accessibility and Screen Recording permission, and a recorded reason the capture is permitted |

Designed, directed and verified by Jonathan Ferry; implemented with AI pair programming in [Claude Code](https://claude.com/claude-code).

## What you get

For each book, a searchable PDF plus a Markdown file like this (invented sample):

```markdown
## Chapter 3: The Long Winter

⟦PDF 41 · p. 29⟧
The river froze in the second week of December, and with it the mill. By the time the ice
broke in March, half the village had moved downstream.

⟦PDF 42 · p. 30⟧
### Counting the cost
Nobody kept a ledger that winter. ⟦issue: ocr-uncertain: PDF 42, line reads “the 1ast barge” (confidence 0.41)⟧
```

- `⟦PDF 41 · p. 29⟧` is the PDF page and the page number printed in the book.
- `## …` headings come from the book's own contents page or outline.
- `⟦issue: …⟧` marks anything uncertain: a low-confidence OCR line, a missing page, a figure without
  a description. Routine OCR repairs (look-alike letters, line edges, corrections checked against the
  reader's own text) are counted in the book's record; anything the pipeline can't settle is marked.

## Why trust the output

- **A missing page stops the book.** A book reaches `PDF_READY` only when the completeness checks
  pass (for a capture: every page turn proven, and printed page numbers in order); when a check can't
  prove it, the book stops at `NEEDS_REVIEW` and says why. An operator's acceptance covers only the
  finding they reviewed.
- **The search layer is checked three ways.** Every PDF is read back with poppler, pypdf and Apple
  PDFKit (the engine behind Preview), and compared against the page images.
- **Changes are checked against real books, too.** CI runs on generated fixtures only. Before merging
  a change that could alter a book's text, the maintainer runs a separate, manual regression check
  (`bin/bookcap regress`) that rebuilds a private reference set and compares it page by page.
- **Interrupted runs resume.** Every step is resumable from its last committed record. Crashes during
  a page turn, a screenshot, a file rename and a journal write are simulated in the tests, each resumed
  with every screen kept exactly once. Captures that can't be matched are moved aside, never deleted.
- **Over 700 automated tests**, all run by CI on macOS on every pull request (Vision OCR and PDFKit
  included), and every test that doesn't need macOS on Linux too, with lint and coverage checks. mypy
  checks 37 of the 59 modules; the other 22 are listed in `pyproject.toml` until their errors are fixed.

## Why every page turn is proven

The decision I'd defend first. When a capture finishes, the obvious check is to compare the number of
screens saved with the number of pages the book has. I rejected that as the proof, because a count can
match when the capture is wrong: one key press that turns two pages, and a later press that doesn't
register and saves the same screen twice, cancel out. The count is right, one page is missing and
another is duplicated, and nothing downstream would notice. The script this project started from had
no such proof: it waited a fixed two seconds after each press and trusted that the turn happened.

So after each turn the capture presses "previous" once and requires the screen it last saved, exactly,
then "next" to return. If "previous" shows anything else, the turn skipped pages: it walks back, saves
the skipped pages in reading order, and carries on. A jump too far to walk back (a link, a menu) stops
the capture with only the pages before the jump kept. The cost is about three key presses per page;
when the reader shows page numbers, a number that goes up by exactly one stands in for the back-step,
and anything else falls back to it.

The tests, in [tests/test_capture_engine.py](tests/test_capture_engine.py), run against a simulated
reader that makes these faults on purpose: `test_03_turn_advances_too_far` (a double and a triple turn,
recovered in order), `test_04_duplicate_screenshot_never_committed_twice`,
`test_05_missing_page_cannot_pass_silently` (a jump from screen 8 to 12 stops the capture) and
`test_double_advance_is_caught_by_the_page_number`. The demo below runs the jump case.

## How text is repaired, and where it stops

OCR output is changed only by rules that can be checked, and every change is counted in the book's
record (`bin/bookcap show <book>`):

- **Against the reader's own text.** For a captured book, the reader app's text of each screen is the
  reference: a word OCR misread is set to the reader's word where the two lines agree well enough, and
  lines OCR missed are filled from it. With no reader text there is nothing to repair against.
- **One usual confusion, one known word.** On a page with no reader text (a picture of a page), a word
  the spell checker doesn't know becomes another word only when a single common OCR confusion of its
  letters produces it, and that word is one the book itself uses (or, at seven letters or more, a word
  the spell checker knows). Never under four letters, never a word broken at a line end, never when two
  words fit ("loue" could be "love" or "lone", so it stays).
- **Quotes.** The mark before a closing quote, or an opening quote, that OCR dropped is restored only
  where the page image shows it; quote characters OCR garbled are repaired and counted.

Anything these rules can't settle is left as read and marked `⟦issue: …⟧`.

## Install (macOS)

Needs macOS 14+, Xcode command-line tools (`swiftc`), Homebrew `poppler` and `qpdf`, and Python 3.12+ (CI tests 3.12 on Linux and 3.13 on macOS).

```bash
git clone https://github.com/JonathanFerry/book-to-pdf-to-markdown.git
cd book-to-pdf-to-markdown
bash scripts/setup.sh
bin/bookcap doctor        # checks every prerequisite and permission
```

`setup.sh` installs into `.venv`, and `bin/bookcap` runs from it. To put a `bookcap` command on your
PATH instead, install the checkout in editable mode (`pip install -e .`, or `pip install -e ".[dev]"`
for the linters and test tools). Without a `.venv`, `bin/bookcap` uses `$BOOKCAP_PYTHON`, the active
virtualenv or `python3`, whichever can import bookcap, and says how to set one up if none can. The native helper and workspace are found relative to the checkout,
so a non-editable install isn't supported. The package holds the converter only: the optional `contrib/`
workflow runs from the checkout through `bin/bookcap` (or `contrib/bin/bookcap-contrib`).

For Apple Books capture only: give **Accessibility** and **Screen Recording** permission to the app
you run `bookcap` from (System Settings › Privacy & Security). The capture clicks menu items by their
English names, so it needs macOS set to English.

Your books and all output live in a workspace folder next to the repository (or wherever
`BOOKCAP_HOME` points), never inside it.

## Try it first

```bash
.venv/bin/python examples/demo.py
```

In a few seconds, in a temporary folder, with nothing of yours involved:
1. it makes a three-page PDF (one page with a text layer, two scanned pages without one);
2. it converts it with the real command line;
3. it finds a phrase from scanned page 3 under its `⟦PDF 3⟧` marker in the Markdown, and on page 3 of
   the PDF's text layer;
4. it checks every page with `bookcap qa`, then runs again to show finished work is reused.

It also shows, in the capture simulator, an interrupted capture resuming with every screen exactly once,
and a skipped page stopping the capture. A recorded run is in [docs/DEMO.md](docs/DEMO.md).

## Use

```bash
bin/bookcap add-pdf ~/Books/Some.pdf --title "Some Title" --author "A. Author"
bin/bookcap add-epub ~/Books/Some.epub --title "Some Title" --author "A. Author"
bin/bookcap add-photos ~/Pictures/Book --title "Print Book" --author "B. Author" --expected-range 1 320
bin/bookcap add-books --title "Title in Books" --author "C. Author" --authorized "why this capture is permitted"

bin/bookcap run <book>        # processes the book; re-run to resume after any interruption
bin/bookcap qa <book>         # page-by-page review of anything flagged
bin/bookcap status            # every book and its state
```

The [operator guide](docs/OPERATOR_GUIDE.md) covers the rest: review, structure fixes, batch runs.

## How it works

```
source ─► acquire ─► OCR ─► analyze ─► searchable PDF ─► validate ─► structure ─► page-cited Markdown
         (PDF, EPUB,  (Apple   (page order,  (text layer for     (3 PDF       (contents
          photos,      Vision)  page numbers, image sources)       engines,     page or
          Books)                flags)                              search)      outline)
```

Each source route only has to produce page images or an existing PDF; OCR, analysis, PDF building
and validation are shared. Details: [architecture](docs/ARCHITECTURE.md), [testing](docs/TESTING.md).

Optional extras live in `contrib/`, apart from the converter (which never imports them): a searchable
library across all your books with your Apple Books highlights pinned to their pages
([docs/LIBRARY.md](docs/LIBRARY.md)), and an LLM summary stage with citation checks and Drive upload
planning ([docs/PRODUCTION.md](docs/PRODUCTION.md)). `bin/bookcap produce|approve|upload|upload-plan|index`
runs them.

## Limits

- **Authorized sources only.** No DRM removal, no bypassing protected windows or platform controls,
  no credential extraction, no stealth automation. A window that refuses capture is reported and
  skipped. Apple Books jobs need a recorded reason the capture is permitted; owning the book isn't
  treated as permission. Encrypted PDFs are skipped, not decrypted.
- **macOS only** (Apple Vision OCR, PDFKit, Apple Books capture).
- Built and tested on a personal library of about 80 books. Expect to read the operator guide.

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
