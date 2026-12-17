# Design notes

The reasoning behind the choices listed in the [README](../README.md#design-choices). For the code layout
and state machine, see [ARCHITECTURE.md](ARCHITECTURE.md); for what the tests prove, [TESTING.md](TESTING.md).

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

The tests, in [tests/test_capture_engine.py](../tests/test_capture_engine.py), run against a simulated
reader that makes these faults on purpose: `test_03_turn_advances_too_far` (a double and a triple turn,
recovered in order), `test_04_duplicate_screenshot_never_committed_twice`,
`test_05_missing_page_cannot_pass_silently` (a jump from screen 8 to 12 stops the capture) and
`test_double_advance_is_caught_by_the_page_number`. The demo ([DEMO.md](DEMO.md)) runs the jump case.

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

## Sources and citation formats

| Source | You get | Citations in the Markdown | What it needs |
|---|---|---|---|
| PDF | the PDF with a checked text layer (OCR added where a page has none) + Markdown | `⟦PDF n · p. m⟧`: PDF page, printed page | nothing; encrypted PDFs are skipped |
| DRM-free EPUB | the EPUB itself, kept as is + Markdown | `⟦p. m⟧` when the EPUB has a complete print page list, else `⟦¶ c.n⟧` (chapter, paragraph) | no DRM ([tests](../tests/test_epub.py)) |
| Photos of a print book | a searchable PDF + Markdown | `⟦PDF n · p. m⟧` | the photos; an expected page range is checked |
| Apple Books | a searchable PDF + Markdown | `⟦PDF n · p. m⟧` | Accessibility and Screen Recording permission, and a recorded reason the capture is permitted |

A longer Markdown sample (invented):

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

## Install details

`scripts/setup.sh` installs into `.venv`, and `bin/bookcap` runs from it. To put a `bookcap` command on
your PATH instead, install the checkout in editable mode (`pip install -e .`, or `pip install -e ".[dev]"`
for the linters and test tools). Without a `.venv`, `bin/bookcap` uses `$BOOKCAP_PYTHON`, the active
virtualenv or `python3`, whichever can import bookcap, and says how to set one up if none can. The native
helper and workspace are found relative to the checkout, so a non-editable install isn't supported: a
plain `pip install .` gives a `bookcap` command that refuses to run and says to install the checkout instead. The
package holds the converter only: the optional `contrib/` workflow runs from the checkout through
`bin/bookcap` (or `contrib/bin/bookcap-contrib`).

For Apple Books capture only: give **Accessibility** and **Screen Recording** permission to the app
you run `bookcap` from (System Settings › Privacy & Security). The capture clicks menu items by their
English names, so it needs macOS set to English.

Your books and all output live in a workspace folder next to the repository (or wherever
`BOOKCAP_HOME` points), never inside it.

## The README figure

`docs/img/before-after.png` is drawn by `scripts/readme_figure.py` from the invented demo book only: it
runs part 1 of [examples/demo.py](../examples/demo.py) in a temporary folder and draws page 3 before
and after conversion, with the phrase selected where `pdftotext -bbox` finds it in the new text layer.
Regenerate it on macOS with `.venv/bin/python scripts/readme_figure.py`.
