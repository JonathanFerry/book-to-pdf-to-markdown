# Library and highlights

Two small tool sets that sit after capture. Both are plain Python 3.12+ (`openpyxl` for the
highlight scripts and the Book List: `pip install -r requirements-optional.txt`); neither touches Git-tracked data.

| Folder | What it does |
|---|---|
| `contrib/library/` | Builds one searchable Markdown file per captured book (full text, every page marked, your highlights pinned to their pages as ★ lines), a master file with an index, and a local search index. Then search, read pages and check quotes from the command line. |
| `contrib/highlights/` | Pulls your highlights and notes out of an Apple Books backup into one Markdown note per book, with hand-approved fixes, and verifies every highlight against the Books database. |

## Your data stays outside the repo

Nothing personal is in this folder. Paths, Drive ids, per-book lists and every hand-approved fix
live in your workspace (the folder next to the repo, or `$BOOKCAP_HOME`), which Git never sees:

```toml
# <workspace>/library.toml  (every key is optional)
owner = "Alex"                                  # used in generated text: "Alex's highlights"
notes_root = "~/Books/notes"                    # source/booklist-*/Book List.xlsx, highlight-notes/, reports/
highlights_data = "~/Books/notes/highlights-data"   # books_sha.tsv and the *.json fix lists
library_meta = "~/Books/notes/library-meta"     # per-book theses and index entries (<book id>.json)
books = "~/Books/workspace/books"               # bookcap records
drive_library = "~/Library/CloudStorage/GoogleDrive-<you>/My Drive/Library"   # read-only mount
drive_pdfs = "~/Library/CloudStorage/GoogleDrive-<you>/My Drive/Book PDFs"
drive_folder_id = ""                            # optional, for upload staging
master_id = ""
supplemental_script = ""                        # optional script that writes Part C of the master file
outside_extractor = []                          # notes you made by hand (not by extract_books.py)
book_file_prefix = "Markdown: "                 # Drive names of the book files start with this
master_name = "Markdown: Book Summaries"        # Drive name of the master file
drive_pdfs_folder = ""                          # Drive folder recorded by slim.py; default: from drive_pdfs
notes_skip_dirs = []                            # folders under notes_root not searched for highlight notes
summaries_doc = ""                              # older summaries file the extractor reads; default <notes_root>/archive/source/Book Summaries.md
text_template = ""                              # wording of the generated files; default <workspace>/library-text.toml
cache = ""                                      # build output and search index (throwaway); default <workspace>/library-cache
inventory_csv = ""                              # Apple Books inventory export the highlight refresh needs; default <notes_root>/../inventory.csv
sideloaded_books = ""                           # optional: copies of side-loaded books, for the new-book contents check
image_highlight_rows = ""                       # optional: TSV of picture highlights already written up
toc_baseline = ""                               # optional: JSON of chapter headings already checked against contents

[exclude]       # bookcap record -> why it is left out of the library
[sheet_title]   # bookcap record -> its reading-list title, where the Apple Books title differs
[review_ok]     # bookcap record stopped at NEEDS_REVIEW -> why it is fine: built like a finished book
[gdoc_book]     # optional: one book whose notes were typed into a Google Doc (title, author, doc_words)
[structure_ok]  # exact CHECK line from build_library.py -> why it was checked and is fine (stops it repeating)
[keep_front]    # bookcap record -> PDF pages before its first section to put in its file anyway, as [2, 3]
```

Pages are cited by their printed number where the book has them: `[p. 105 · PDF 93]` starts PDF page 93, cited as
p. 105. One PDF page can hold several printed ones (`[p. 1-2 · PDF 10]`), and one printed page can spread over
several PDF pages. A captured book's PDF page often starts part way through a
printed one, which the reader app doesn't name; the label then takes in that page too (`[p. 41-42 · PDF 37]`, where the
reader says 42). `[PDF 5]` is a page of such a book with no printed number. A book without printed numbers has
`[p. N]`, its PDF page; so has a captured book whose reader app showed only its own page numbers (they follow the
window and font size, not a print edition). The numbers come from the captured book's print-edition labels, or, for
a PDF or photographed book, from the ones the converter read on its pages. `page.py` and `check.py` take the page as
cited (`105`, `xi`, `104-105`, or a label such as `cover`), or `PDF93` for a PDF page; in a file built before 1.4.0
(`[p. 93 · printed 105]`) a number is the PDF page, as that file says. `<library_meta>/<id>.json` holds PDF pages, as the briefs give them; the index converts them.

An EPUB book has no PDF pages: its file is cut at the printed pages of the EPUB's print page map
(`[p. X · file page N]`, N counting from 1), or, when it has none, at its spine items (`[p. N]` is item N,
the `c` of the converter's `⟦¶ c.n⟧` markers). Only finished books (PDF_READY or later, or listed in `[review_ok]`) are built; the
build lists any other record as SKIPPED.

`contrib/library/settings.py` reads this file; every script imports it. The master file names its Drive
folder from `config.toml` (`[drive] summaries_folder_path`), else from the `drive_library` mount.

The wording of the generated files (the master's reading instructions, the note at the top of each
book file) comes from `<workspace>/library-text.toml`. Copy
[contrib/library/library-text.example.toml](../contrib/library/library-text.example.toml) there to
change it.

## Use

```bash
bash contrib/highlights/ibooks_backup.sh                      # quit Books first; copies its database to $BOOKS_BACKUP_DIR/<date>
python3 -I contrib/highlights/refresh_highlights.py <backup dir> --install none   # dry run: identical / new / changed
python3 -I contrib/highlights/refresh_highlights.py <backup dir> --install new    # install notes for newly finished books

python3 contrib/library/build_library.py      # one file per book -> <cache>/build (default <workspace>/library-cache/build)
python3 contrib/library/build_master.py       # master + index
python3 contrib/library/changed.py            # what differs from the Drive copies (via Drive for desktop)
python3 contrib/library/changed.py --remote <dir>   # same, but against direct Drive downloads in <dir> (Drive for desktop can be stale)
python3 contrib/library/search.py "habit loop" -k 5
python3 contrib/library/page.py <book id> 51
python3 contrib/library/check.py <book id> 51 "a quote to verify"
python3 contrib/library/slim.py               # dry run: trim finished books whose PDF is on Drive (same SHA-256)
python3 contrib/library/page_coverage.py -o coverage.md   # read only: pages left out, and pages whose text differs from the PDF
```

### Pages before the first section

A book's file starts at its first section (chapter, introduction, foreword...). The pages before it are left
out: the cover, title page, contents, copyright page, praise, the publisher's lists. Some books print their own
text there too, such as a preamble, a pledge or a warning before chapter 1. The build prints a `CHECK` line for
each page before the first section that has 30 words or more and does not look like front matter (contents,
copyright, praise, a publisher's page, a note on the author, a dedication or an epigraph). The line names the
`[keep_front]` entry that would keep the page, as in `"glass-orchard-0000aaaa" = [2]`; with it, the page goes
in the file before the first section. If the page is front matter after all, accept the line with
`[structure_ok]`. Nothing is added unless `[keep_front]` names it, so a build with no `[keep_front]` writes the
same files as before.

### Highlights from an older copy

`orphan_books.json` can merge an older copy of a book into the current one. Positions in two copies can't be compared,
so `extract_books.py` looks up where each of the older copy's highlights stands in the captured book's text, inside its
chapter. A highlight whose words are not there exactly once, or a book that hasn't been captured, falls back to its
place after the nearest shared highlight in the chapter. With no page text at all it prints a `CHECK` line.

### A highlight's printed page

Newer versions of Apple Books save the printed page with each highlight, in books that have print page numbers.
`refresh_highlights.py` writes those pages to `<highlights_data>/print_pages.json` when it installs notes; the build
cites that one page (p. 41) where it is among the pages on the highlight's PDF page (p. 41-42). Without the file, or for
a highlight that has no saved page, the label of the PDF page is cited. If fewer than nine in ten of a book's saved
pages fit, the highlights were made in another edition and none of its saved pages are used. To make the file by hand:

```bash
python3 -I contrib/highlights/print_pages.py <AEAnnotation.sqlite, a copy> <work>/report.json <highlights_data>/print_pages.json
```

### A highlight on the wrong page

The build finds a highlight's page by looking for its words. Where the right page's text lacks them (they stand in a
picture, or the highlight comes from another edition) it has to guess, or takes another page that has them. It prints a
`CHECK` line for each highlight whose page is:

- **out of order**: highlights are in book order, so a page that goes back is wrong, or a page near it is;
- **a guess**: the words are not in the page text. The page was picked by the words it shares, or by its neighbours.

Look at the PDF, then write the page in `<highlights_data>/highlight_pages.json`, also when the guess was right. The
`CHECK` line goes away.

```json
{"pages": [{"book": "glass-orchard-0000aaaa", "text": "The lanterns by the river", "pdf_page": 12, "approximate": true}]}
```

`text` is the highlight's whole text, or at least its first 15 letters; `pdf_page` is the page in the PDF, not the
printed number; `approximate` is optional; `occurrence` (1, 2, …) says which one, where several highlights have the same
text. The highlights after it are then looked for from that page on. A page that is only a picture gets its place in the
file when a highlight is put on it. An entry that doesn't fit exactly one highlight is not used, and the build prints a
`CHECK` line for it.

No `CHECK` line is not proof. Words printed twice close together (a heading and a mention of it) can be given the wrong
one of the two pages, which is still in order.

### Lines the reader leaves out

The text of a captured book comes from the reader app, which has the right words where OCR might misread them.
But Apple Books can leave a line out: a paragraph that meets the edge of the page may be given from its second
line on, or its only line on the page not at all. The converter's PDF is made from the picture of the page and
has every line, so the build compares the two (`contrib/library/reader_gaps.py`) and puts such a line back. It
also cuts words of the next page that ran on into this one (from inside a word, if the page breaks it), and, for
a book captured before 1.6.0, puts back a line the page prints twice and a line that is nothing but a link; since
1.6.0 the capture itself keeps those.

Apple Books also gives many a paragraph that opens a page (one carried over from the page before) without its
last character: a full stop, a closing quotation mark, the last figure of a note's number. The build puts it back
where the PDF prints the same words and then one character more. OCR reads such small marks badly, so one that can
hardly stand there (a comma with no quotation after it, a question mark after a note's number) is reported and not
used. So is a paragraph that ends without a mark, or a quotation that opens and does not close, where the PDF's
text layer has no more than the reader: look at the page.

Sometimes the reader gives, in place of a lost line, a copy of words from further down. The copy is taken out when
the lost line is put back, and only then.

It can also give text twice: a list item that holds a list or paragraphs of its own comes with their text inside it,
and then they come again as paragraphs. The build takes the text out of the item, where it all comes again right
after and the page prints it fewer times than the reader gives it.

The build prints a `RESTORED` line for each line it put back. Read it against the page: unless it is a repeat
or a link, its wording is the PDF's text layer, which is OCR. Last characters are only counted, on one `RESTORED`
line for each book; `page_coverage.py <record> --all` lists them. An `IN DOUBT` line counts the printed lines that
are not in the text and that the build could not place; `page_coverage.py <record>` lists them. Most are words
in a picture or a chart, which are left out on purpose; a table's repeated cells can be among them too.

To correct a page by hand, change its `page_text` in the record's `pages.json` (a list of paragraphs) and add
`"page_text_checked": true` beside it. The build then takes the page as it is and does not report it again.

That changes the library file only. The PDF's text layer keeps its reading, so a search in the PDF still finds the
old words.

Two limits: a line that the PDF's text layer has wrong as well can't be seen, and nothing here proves a page
is complete. A book whose PDF can't be read keeps its library file from the last build.

**A book read by OCR (a scan or photos) has only one reading.** Its library text and its PDF's text layer come from the
same pass, so comparing them says nothing about misread or missing words, and a build or a coverage report without a
complaint is no proof. To check such a book, find a second reading: the text layer the original file came with, if the
converter didn't keep it, or another OCR program. Then settle each difference on the page picture. A mistake that both
readings share stays unseen.

### Page coverage

`page_coverage.py` reads the last build and each book's PDF and reports, without changing anything:

- every PDF page that is in no library file, as **blank**, **front matter** (with its kind), **back matter**
  (the index, a publisher's sample of another book), **picture** (ink but no text), **possibly missed** (as the
  `CHECK` line above) or **unexplained**; the first three are counted, the rest listed page by page (`--all`
  lists every page);
- every library page whose words differ from the PDF's text layer for that page: a **missing passage** (12 or
  more words in a row that are on no nearby library page, not just in another order), text **on another page**
  (the page before or after), or text **repeated** at the start of the next page when the PDF has it once;
- every **restored line** and **line in doubt** (above) on a library page, and the number of **last marks** put back
  (`--all` lists them).

Words printed inside a picture are left out of the text on purpose (`bookcap/figures.py`), so the report does
not read pictures: a picture page is listed with its PDF page number, to look at. The report flags; it never
corrects. Library files are unchanged by it.

A book the script can't check (its PDF can't be read, or a slimmed book's Drive folder isn't there) is named
under **Not checked**, with the reason, and is in none of the counts. The script then exits with status 2; it
exits 0 only when every built book was checked, and 1 when there is no build or a record named is not in it.

Two finished books whose library files would have the same name (a PDF and its `--rescan`, or two books
with one title) both get a file: the one registered first keeps the plain name, the other gets its record's
source digest added, as in `Title - Author (c028d8ce-rescan).md` (and the same on its Drive name). The build
prints a `NAME CLASH` line for each; leave one out with `[exclude]` if you only want one. Names that don't
clash are unchanged.

Each book's file names its **Book id** (the record name without its source digest, as in `glass-orchard`),
which `page.py`, `check.py`, `search.py --book`, `briefs/<id>.md` and `<library_meta>/<id>.json` use. Two
finished books that would share one (two editions, or a PDF and an EPUB, of one title) are told apart the same
way: the one registered first keeps the short id, the other uses its full record name (`glass-orchard-0000bbbb`).
A PDF and its rescan already have different ids. Ids that no other book shares are unchanged.

### Slimmed books

`slim.py --apply` writes `drive_pdf.json` (the Drive PDF's name, size and SHA-256) into a finished book's
folder, then moves its working files (source copy, page images, OCR, review files, local PDF) to the Mac
Trash. The library build reads such a book from its kept JSON files and the Drive PDF. bookcap leaves a
slimmed book as it is: `bin/bookcap run` (or `resume`, `batch run`) says it was slimmed and changes nothing,
and `redo`, `redo-page`, `rebuild-pages`, `recapture`, `accept`, `strip-lines`, `meta`, `structure set|accept`,
`produce`, `summary prepare` and `regress` refuse (`summary record` still records a summary, changing only
the manifest: SUMMARY_PENDING → COMPLETE). To convert it again, put its files back from the Trash (Finder: Put Back) and delete
its `drive_pdf.json`, or move its folder out of the books folder and add the source again.

## Leak guard

The pre-commit, commit-msg and pre-push hooks refuse any change that names a book from your reading
list, in a file's contents, its name or path, a commit message, or the name of a branch or tag being
pushed. Build the list from your reading-list export once (and again
when it changes):

```bash
python3 -I tools/check_no_content.py --build-titles "<notes_root>/source/booklist-YYYY-MM-DD/Book List.xlsx"
```

Short forms and nicknames go in `<workspace>/leakguard/titles-extra.txt`, one per line. Use a neutral
label such as "Book 12" in code, tests, file and branch names, and commit messages. Data exports
(`.csv`, `.tsv`, `.xls`, `.ods`, `.json`, `.jsonl`) and plain text (`.txt`) are refused whatever they contain; the
only ones the repository may hold are the config and requirements files listed in `ALLOW_DATA_FILES` in the guard (and
un-ignored in `.gitignore`).

Commit messages are checked like files for titles, for the strings in
`<workspace>/leakguard/denylist.txt` and for secrets (API keys and tokens by pattern). A push is also refused when
a commit's author or committer is on the denylist. `--history` checks everything ever committed.
