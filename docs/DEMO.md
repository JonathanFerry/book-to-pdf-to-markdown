# A recorded demo run

`examples/demo.py` on a clean checkout. Everything below is generated content in a temporary folder
(shown as `$TMP`); nothing from a real book is involved. Run it yourself with
`.venv/bin/python examples/demo.py`.

- **Commit** c0bdbcf, Python 3.14.7, macOS 27.2.1 on Apple Silicon, 17 December 2026.
- **Input:** 3 pages, 2 of them scans with no text layer (OCR'd with Apple Vision).
- **Pages checked:** all 3 by `bookcap qa`. It flagged 2 for a human look: a band of ink OCR left
  unread, and an off-centre page. That is what `qa` is for, so those flags are left in.
- **Known citation:** the phrase printed on scanned page 3 is in the Markdown under `⟦PDF 3⟧`, and in
  the PDF's text layer on page 3.
- **End state:** `PDF_READY`; `run` prints where the PDF and the page-cited Markdown are.
- **Elapsed:** 2.9 s for the first conversion, 0.4 s for the same command again.

This shows behaviour on a tiny generated example; it is not an accuracy benchmark.

```text
========================================================================
Part 1: a mixed PDF through the real command line
========================================================================
made demo.pdf: page 1 has a text layer; pages 2-3 are scans with no text

$ bin/bookcap add-pdf $TMP/work/demo.pdf --title Demo Book --author A. Author
  registered demo-book-55ed8c6c
    folder: $TMP/workspace/books/demo-book-55ed8c6c
    next:   bin/bookcap run demo-book-55ed8c6c

$ bin/bookcap run demo-book-55ed8c6c
  PDF route: 3 pages, mode repair, 2 page(s) need OCR, text layer checked on 1 page(s), 1 agree
  OCR: 2 page(s) via Vision, 1 from the text layer; 0 garbled quote(s) repaired; 0 skipped line(s) re-read; 1 band(s) of ink still unread
  PDF: Demo Book by A. Author.pdf (0.1 MB)
  demo-book-55ed8c6c: PDF_READY
    converted: nothing more is needed
      PDF: $TMP/workspace/books/demo-book-55ed8c6c/output/Demo Book by A. Author.pdf
      page-cited text: $TMP/workspace/books/demo-book-55ed8c6c/output/Full Text draft - Demo Book by A. Author.md
    optional: check every page with `bin/bookcap qa demo-book-55ed8c6c`

the Markdown (Full Text draft - Demo Book by A. Author.md) has 'seventeen lanterns drifted past the granary' under ⟦PDF 3⟧

$ bin/bookcap check-pdf $TMP/workspace/books/demo-book-55ed8c6c/output/Demo Book by A. Author.pdf --find seventeen lanterns drifted past the granary
  {
    "pages": 3,
    "pages_without_text": [],
    "pdfkit_pages": 3,
    "title": "Demo Book",
    "author": "A. Author",
    "finds": [
      {
        "pages": [
          3
        ],
        "query": "seventeen lanterns drifted past the granary"
      }
    ]
  }

$ bin/bookcap qa demo-book-55ed8c6c
  3 pages, 2 flagged (missed ink 1, off-centre 1); sample [1]
  report: $TMP/workspace/books/demo-book-55ed8c6c/qa/report.json
  to look at the flagged pages side by side: `bin/bookcap qa demo-book-55ed8c6c --out review.html`

$ bin/bookcap run demo-book-55ed8c6c
  demo-book-55ed8c6c: PDF_READY
    converted: nothing more is needed
      PDF: $TMP/workspace/books/demo-book-55ed8c6c/output/Demo Book by A. Author.pdf
      page-cited text: $TMP/workspace/books/demo-book-55ed8c6c/output/Full Text draft - Demo Book by A. Author.md
    optional: check every page with `bin/bookcap qa demo-book-55ed8c6c`

first conversion 2.9 s; the same command again 0.4 s (finished stages are reused)

========================================================================
Part 2: capture faults in the reader simulator (no app, virtual clock)
========================================================================
capture killed after 2 committed screens (simulated crash)
a new process resumed from the journal: 12 of 12 screens, each once (12 distinct)
a page turn that jumped ahead stopped the capture (unexpected_navigation): 4 screens kept, all before the jump

========================================================================
Summary
========================================================================
{
 "commit": "c0bdbcf",
 "python": "3.14.7",
 "macos": "27.2.1",
 "book": "demo-book-55ed8c6c",
 "pages": 3,
 "ocr_pages": 2,
 "phrase": "seventeen lanterns drifted past the granary",
 "marker": "⟦PDF 3⟧",
 "first_run_s": 2.9,
 "second_run_s": 0.4,
 "capture": {
  "resumed_screens": 12,
  "screens": 12,
  "stopped_at_jump_after": 4
 }
}
```
