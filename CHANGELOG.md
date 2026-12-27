# Changelog

All notable changes, newest first.

## v1.6.8 — 2026-12-28

Tests, checks and safeguards. How books are converted is unchanged, so the benchmark figures of 1.6.6 stand and no book
needs converting again.

- Tests: 112 more (1,548), for what happens when things go wrong: interrupted runs, damaged PDFs, incomplete captures,
  queues, approval, a text-recognition helper that hangs. Most run on Linux as well, with stand-ins for the Apple calls only.
  Each of 23 deliberate breakages of the code makes at least one fail ([docs/TESTING.md](docs/TESTING.md#coverage)).
- Coverage is now measured on macOS too. Lines and branches: Linux 71% to (being measured), macOS 84% to (being measured). CI fails under
  (being measured) and (being measured) (Linux 65% before, macOS nothing).
- CI audits the dependencies for known vulnerabilities. One is open, in Pillow, with no fixed version yet; nothing here
  uses the part it is in ([docs/TESTING.md](docs/TESTING.md#known-vulnerabilities)).
- Leak guard: refuses more book, archive, sound and key formats, saved web pages and plain-text files, renamed files by their
  content, exported book text under any name, more kinds of token, home-folder paths, Google Drive links and denylisted
  authors. CI checks the whole history. Fixed: a file already checked under one name wasn't checked again under another.
- Releases are published by a workflow that refuses unless CI passed on the exact commit of `main`. A newer push no longer
  cancels the run of an earlier commit on `main`.
- Type checking covers 14 more modules; 8 remain to be cleaned up.
- An EPUB whose package file lacks its manifest, spine, metadata or a file name now stops with a message that says so,
  instead of a Python error.

## v1.6.7 — 2026-12-25

The searchable library and its Apple Books highlights (`contrib/`). How books are converted is unchanged, so the
benchmark figures of 1.6.6 stand. To get the new page numbers and the highlight order, install the highlight notes again
and rebuild the library; no book needs converting again.

- Library: a highlight whose words are missing from its own page's text (they stand in a picture, or come from another
  edition) could be given a wrong page, and take its neighbours along. The build now prints a `CHECK` line for each
  highlight whose page is out of order or a guess, and the page can be corrected by hand in `highlight_pages.json`
  ([docs/LIBRARY.md](docs/LIBRARY.md#a-highlight-on-the-wrong-page)). A page that is only a picture can hold highlights.
- Highlights: those merged in from an older copy of a book were placed by chapter only, so two highlights close
  together could stand in the wrong order. Where the book has been captured, its own text now decides the order.
- Library: many printed page numbers of captured books were one too high. The reader app names only the printed pages that
  begin on a screen, so words above the first page break were cited as the next page. The label now takes in the page the
  screen starts on (`[p. 41-42 · PDF 37]`), and a highlight is cited by the exact page Apple Books saved with it, where
  there is one ([docs/LIBRARY.md](docs/LIBRARY.md#a-highlights-printed-page)).
- Library: one misread label that runs backwards ("299-297") no longer stops `page.py` and `check.py` from finding a page
  inside a range.

## v1.6.6 — 2026-12-23

Scanned PDFs and photographed books, mostly magazines in two columns with pictures:

- Fixed: a scan often shows a strip of the facing page at its edge, and the cut-off line ends in it were read as text
  and mixed into the page. Such a page is now read from a copy without the strip. The page image keeps it, and the
  words left out are recorded with the page (`facing_strip`). Words of the page itself that only the first reading had
  are kept (`first_reading_kept`).
- Fixed: the columns of a page weren't recognised where a picture fills one of them for most of its height, or reaches
  into the other and makes its lines shorter.
- Fixed: a page in two columns could be cut in two, and its text put in the wrong order, by a misread box or a photo's
  pattern across both columns, by words inside pictures, or by the last line of a paragraph above the columns.
- Fixed: a picture's caption could stand in the middle of a sentence of the column beside it, and the last line of a
  caption at the foot of a page was left out as a footer. A caption is now kept whole, and read before the paragraph
  that starts nearest its picture, never between two lines of a heading.
- Fixed: a picture's edge in one column could be read as a bullet or a blank to fill in on a line of the other.
- Benchmark, macOS 27.3, against 1.6.5: the text of the 42 books is the same to the letter. On 60 magazine pages not
  seen before, 7.5% of characters wrong goes to 6.3%, the place of a box or caption not counted (10.5% to 9.5% with
  it); 17 improve, eight get worse. The two clearly worse ones led to two more corrections: 6.0% now. On three of all
  222 pages 47 to 173 more letters are out of place than in 1.6.5; on one of them a chart's numbers and captions are
  mixed into the column beside it. On the 162 pages the rules were written on, 7.4% goes to 4.4%
  ([docs/BENCHMARK.md](docs/BENCHMARK.md#magazine-pages-with-a-box-or-a-picture)).

The notes on 1.6.5 blamed these pages' errors on pictures set into one column. The strip of the facing page did more
harm. The text of books captured from Apple Books is unchanged.

## v1.6.5 — 2026-12-23

Scanned PDFs and photographed books set in two dense columns:

- Fixed: OCR often gives one printed line in several pieces. They were put in order by their height on the page alone, so
  words changed places within a line. The pieces of a row are now read from left to right.
- Fixed: a column's first or last line could be taken for a running head or a page number when the line next to it came
  in pieces, and was left out.
- Fixed: a page with a box or a picture set into both columns, the text running round it, came out half in the wrong
  order. The columns beside it are now read in order, and the box apart from them, before the paragraph that starts
  nearest its top. The caption of a picture that fills one column and reaches into the other no longer cuts both.
- Fixed: a page whose second column OCR had mostly skipped was not looked at again for columns once its lines were
  read.
- Added: a page with such a box but too few full lines to show its columns stops the book for review
  (`columns_read_across`).
- Benchmark, macOS 27.3, against 1.6.4: character errors over the 42 books go from 1.52% to 1.19%, word errors from
  2.98% to 2.67%, and no page of any book gets worse. The five books in dense columns go from 7.05% to 4.05% of characters
  wrong, and none of their pages gets worse. On 20 magazine pages with a box, not seen before, 33.2% goes to 6.5%, and on 30
  drawn at random from another magazine 9.7% goes to 8.6%, the place of the box not counted. One of those 30 gets
  slightly worse ([docs/BENCHMARK.md](docs/BENCHMARK.md#magazine-pages-with-a-box-or-a-picture)).

A picture or box set into one column only can still put lines out of order. The text of books captured from Apple Books is
unchanged.

## v1.6.4 — 2026-12-23

Scanned PDFs and photographed books:

- Fixed: on a page set in two dense columns, a line that OCR had read across both of them could stay whole, and one
  such line puts the rest of the page in the wrong order. A line was left whole when a running head or a caption stood
  next to it, when it began in the middle of a column because OCR had broken it at a wide space, or when the line
  below it leaned a little into the space between the columns.
- Fixed: the first lines of a column could be taken for a running head on a scan that leans a little.
- Fixed: the pronoun "I" read as the number 1 ("so 1 made a fire"). It is put right only where the words around it
  settle it; a number stays ("Chapter 1 was", "and 1 cup", "of these, 1 was lost", "until 1 am"). English books only.
- Added: one line left whole in the middle of two columns now stops the book for review (`columns_read_across`). Before,
  such a page passed without a word.
- Benchmark, on macOS 27.3 against 1.6.3: character errors over the 42 books go from 1.92% to 1.52%, word errors from
  3.40% to 2.98%. No page of any book gets worse. Five more books in dense columns, picked before they were converted,
  are in `contrib/tools/benchmark-columns.toml`; their character errors go from 7.31% to 7.05%.

The text of books captured from Apple Books is unchanged.

## v1.6.3 — 2026-12-22

- Fixed: text the page prints once was in the library text twice. Apple Books gives a list item that holds a list or
  paragraphs of its own with their text inside it, and then gives them again as paragraphs. The build now takes the
  text out of the item, where all of it comes again right after and the PDF prints it fewer times than the reader
  gives it, and prints a `RESTORED … given twice` line for each.
- Fixed: words of the next page that ran on into this one were not cut when the page breaks a word at its foot.

A page marked `"page_text_checked": true` is still taken as it is. The PDFs are unchanged.

## v1.6.2 — 2026-12-22

Two more faults in the text Apple Books gives, both corrected by the library build from the book's PDF.

- Fixed: the paragraph that opens a page often came without its last character (a full stop, a closing quotation
  mark, the last figure of a note's number, a letter of a word broken at the foot of the page). The build puts it back
  where the PDF prints the same words and one character more. A character that OCR is likely to have misread is
  reported instead, and so is a paragraph that ends without a mark, or a quotation that does not close, where the
  PDF's text layer has no more than the reader.
- Fixed: a lost line was missed when the reader gave a copy of words from further down in its place, when one word
  beside it was misread, or when its letters happened to occur inside other words of the page. A copy is taken out only
  when the lost line is put back.
- Added: the build counts the last characters it put back, on one `RESTORED` line for each book, and `page_coverage.py`
  counts them as `last mark`; `--all` lists them.

A mark that is missing from the PDF's text layer too can't be put back, only suspected. The PDFs are unchanged.

## v1.6.1 — 2026-12-22

The library build puts back a few lost lines that 1.6.0 only reported, or missed. A lost line is still put back only
when it is lost alone, with its place certain.

- Fixed: a line was taken to be lost together with its neighbour when that neighbour was only a number, a link label
  printed on many pages, or words in a picture. Those no longer count beside a line that runs on into the text below
  it. Beside a line that stands alone they still do, since it may be a chart's title; it is reported, as before.
- Fixed: a line printed on many pages was always taken for a running head or a link label, and left out without a
  word if it was lost from one of them (an entry in the reading list of each chapter, say). It is now taken for one
  only when the reader's text leaves it out on most of its pages.

## v1.6.0 — 2026-12-22

Lines were missing from the library text of books captured from Apple Books, with nothing to show for it. The PDFs
were complete: they are made from the picture of each page. The text was not, for three reasons, all fixed:

- Fixed: a line the book prints twice on one page (an answer in a dialogue, the scale under each question of a form,
  a value in a table) was recorded once. The capture dropped every repeated piece of text, because the reader can list
  one piece twice. It now drops a repeat only when it lies in the same place on the page.
- Fixed: a line that is nothing but a link (a web address, a title in a list of books) was recorded only among the
  page's links. It is now in the page's text too, in its place.
- Fixed: a whole paragraph that says "page 4 of 9" or the like was taken for the page number and left out.
- Added: Apple Books itself can give a paragraph at the edge of a page without its first or last line, or run on into
  the next page. The library build now compares each page with the book's PDF, puts such lines back, cuts what ran on,
  and prints a `RESTORED` line for each, to be read against the page. In a book captured before this version it puts
  back repeats and links as well, where their place is certain.
- Added: printed lines that are not in the text and that the build could not place are counted (`IN DOUBT`), and
  `page_coverage.py` lists them, with the restored ones. A page a person has checked is marked
  `"page_text_checked": true` in `pages.json` and is then left as it is.
- Changed: the library build reads the PDF of every captured book. If it can't, the book keeps its library file
  from the last build and is named as skipped.

This does not prove a page complete: a line the PDF's text layer has wrong too can't be seen. The capture change is
tested on the simulated reader and on the accessibility helper, not yet on a new capture from Apple Books. The PDF of
a book already captured is unchanged. See [docs/LIBRARY.md](docs/LIBRARY.md#lines-the-reader-leaves-out).

## v1.5.6 — 2026-12-21

- Fixed: `bin/bookcap regress` did not report a book whose full-text check failed more often than its answer key
  says. It now does.
- Fixed: on a scanned page in two columns, ink at the end of the left column (the top of a letter just outside its
  line's box) could be taken for a bullet and joined to the line beside it in the right column, which then ran across
  both columns and put the page out of order. The step that gives lines back their bullets and numbers no longer
  looks past the gutter. macOS 27.3 brought this out: its Vision draws line boxes a little differently.
- Added: the library build flags a page before a book's first section that may be the book's own text (30 words or
  more, not contents, copyright, praise or a publisher's page), and `library.toml [keep_front]` puts such a page in
  the book's file. Without `[keep_front]` the files are the same as before.
- Added: `contrib/library/page_coverage.py`, a read-only report of the PDF pages each library file leaves out (blank,
  front or back matter, picture, possibly missed, unexplained) and of library pages whose text differs from the
  PDF's: a passage missing, text on the wrong page, or the end of a page repeated on the next. A book it can't check
  (its PDF can't be read, say) is named in the report under "Not checked", with the reason, and the run then exits
  with status 2, so an incomplete check is never taken for a clean one.
- Changed: the Russian and Chinese scan test has five chapters, so one page number that OCR misses on the contents
  page no longer leaves it with too few entries.
- Docs: the [benchmark](docs/BENCHMARK.md) says what macOS 27.3 changes: ordinary pages read as before, while the two
  works in dense columns have 5.94% and 5.29% of characters wrong instead of 3.00% and 3.65%. A contents page with
  only three entries is a new known problem.

Apart from scanned pages in two columns that had such a stray bullet, the text and PDF of every book are unchanged.

## v1.5.5 — 2026-12-19

Three faults in the source that went unnoticed now stop the book for review (`NEEDS_REVIEW`):

- Fixed: a page missing from a photographed book was not noticed when a photo without a page number (a picture, a
  blank, a cover) took its place, and the set was called complete. Photos whose number was not read are now named, to
  be checked. Most photographed books have a few, such as the first page of each chapter: look at them once and
  `accept`.
- Added: a JPEG or PNG photo that is cut off, as after an interrupted copy (`damaged_photo`).
- Added: a PDF page whose text or picture data is cut off or broken (`damaged_pages`).
- Added: a test for every check that can stop a book.
- Corrected: the character errors given for 1.5.3 (below and in the benchmark) were counted on page images made by
  1.5.1. On the images of 1.5.2, the version of the published tables, they go from 1.53% to 1.49%.

The text of a book that converted before is unchanged.

## v1.5.4 — 2026-12-19

Scanned PDFs and photographed books now stop for review (`NEEDS_REVIEW`) in two cases that gave no warning before:

- Added: a page that looks like two columns read straight across (`columns_read_across`).
- Added: a landscape scan whose images each show two facing pages (`facing_pages`). Only one of the two printed page
  numbers is cited, so the scan should be split into single pages first.

Neither check finds every case (see [known problems](docs/BENCHMARK.md#known-problems)). The text itself is unchanged,
and so are Apple Books captures.

## v1.5.3 — 2026-12-19

Scanned PDFs and photographed books:

- Fixed: the last line of a column was taken for a page foot where the text runs close to the paper's edge, as on
  landscape pages. It became a heading, and the last line of a left column came after the right column.
- Fixed: an ordinary line became a heading in mid-sentence when OCR gave it a box much taller than its letters.
- On the 42 works of the benchmark, three come out better and none worse: character errors go from 1.53% to 1.49%.

Apple Books captures and PDFs added with `--rescan` are unchanged.

Library files (`contrib/library`):

- Fixed: pages in columns could come out with the columns mixed, although the book's PDF had them in order. The
  library now reads those pages in the PDF's own order.

## v1.5.2 — 2026-12-19

- Improved: scans and photographs of pages in two dense columns with a narrow gutter are read straight across both
  columns far less often. Lines that OCR joined over the gutter are cut there, and each column is read in turn, in the
  Markdown and in the PDF's text. On the two benchmark books set this way, character errors fall from 65% and 62% to 3%
  and 4%. Not fixed in every case: where OCR skips many lines of a page, it can still be read across without a
  warning (see [known problems](docs/BENCHMARK.md#known-problems)).
- Fixed: a short caption alone on an otherwise empty page of a scanned PDF was taken for a blank page.
- Changed: the [benchmark](docs/BENCHMARK.md) has 12 more works, 42 in all, that the rules were not developed on.

Apple Books captures are unchanged.

## v1.5.1 — 2026-12-19

- Fixed: in scanned PDFs and photographed books, 1.5.0's rules for running heads could drop the book's own text: titles
  that count on (numbered poems, letters, exercises, dates, years), a first line of verse level with the page
  number, a table's column heads, a last line that repeats, a chapter title in bigger type than its running head.
  These now stay, and numbered poems no longer number the pages. The stricter rules leave more running heads in: 13 of
  177 benchmark pages keep one (6 in 1.5.0). Apple Books captures are unchanged.
- Fixed: a page whose lines have no height stopped the analysis with an error.
- Fixed: the `misread_text` check counted British spellings, recent words and words broken over two lines as
  misreadings, and missed text whose small words or digits were misread ("tbe", "0f").
- Fixed: `page.py` and `check.py` find a range (`104-105`), a label that is not a number (`cover`, `a1`, `3-12`) and the
  pages of files built before 1.4.0; `check.py` names the page that has the quote when two share a number.
- Fixed: the library files of a PDF or photographed book cite the printed page numbers the converter found.
- Changed: the [benchmark](docs/BENCHMARK.md) has 12 more works, converted after the rules were final, and
  `benchmark_draw.py`, which repeats the draw. They show a fault that is not fixed: books in two dense columns are often
  read across them. The page no longer says that whole pages in two columns are handled, and corrects the count
  of misread quotation marks; printed page numbers are now scored.

## v1.5.0 — 2026-12-18

- Added: a public OCR accuracy benchmark (`contrib/tools/benchmark.py`, [docs/BENCHMARK.md](docs/BENCHMARK.md)). It
  converts 180 randomly drawn pages of 12 public-domain books and scores the Markdown against proofread
  Wikisource transcriptions: 0.48% character errors, 1.70% word errors. The repository holds page ids only;
  scans and transcriptions are downloaded when it runs.
- Fixed: in scanned PDFs and photographed books, running heads, page numbers and scanner stamps often stayed in the
  Markdown, and the printed page number was missed. They are now recognised across neighbouring pages (the same
  words, or numbers that count on): 6 of the benchmark's 177 pages keep one, down from 162, and 3 of 72
  in six books the fix had not seen. Apple Books captures
  are unchanged.
- Added: a scanned or photographed English book whose words are mostly misread stops at `NEEDS_REVIEW`
  (`misread_text`), even when OCR reports high confidence.

## v1.4.0 — 2026-12-18

- Added: `[review_ok]` in `library.toml` names a book that stopped at NEEDS_REVIEW and was checked by hand, with the
  reason; the library build then includes it. `bookcap accept` can't do this for a slimmed book.
- Changed: library files cite a book by its printed page numbers where it has them. A page now starts
  `[p. 105 · PDF 93]` (was `[p. 93 · printed 105]`), and the contents list, the highlights list, the master file's
  index and the search results give printed pages. `page.py` and `check.py` take the page as cited (`105`, `xi`), or
  `PDF93` for a PDF page. Files in the old form are still read. A custom `library-text.toml` needs the new passages
  `book_file_intro_printed`, `book_file_intro_reader` and `highlights_intro_printed`, and its master text should
  describe the new markers (see `library-text.example.toml`).
- Fixed: `contrib/library/build_library.py` called a reader app's own page numbers "printed" (`[p. 5 · printed 5]`)
  in a captured book whose reader showed no print-edition numbers. Such a book's pages are now `[p. N]`, and its
  file says so.

## v1.3.6 — 2026-12-18

- Fixed: a correct text layer was replaced by OCR for the whole book when a cover or byline was set in
  letter-spaced capitals ("T H E  C O P P E R  S H O R E"). Some PDFs store such type one letter (or letter pair) at a
  time, so the check compared single letters against OCR's words: on a real book's front and back covers
  54-57% of the layer's words were "printed", two pages disagreed, and the whole book was rebuilt from OCR (a
  file 7x larger, with OCR's misreadings in place of the publisher's text). The layer's letters are now put back
  into words by its own spacing before the comparison (`pdfverify.join_spaced_letters`): letters of one word
  stand about 0.08 of the line's height apart, the gaps between words two or more times that. Only runs of four
  or more short pieces, at least half of them single letters and set tighter than an ordinary word space, are
  joined; a list of single letters with ordinary spaces ("A B C D") is left as it is, and the PDF's layer itself
  is not changed. A wrong layer set in spaced letters still disagrees. The check records `spaced_letters` (the
  pieces joined) on the page. Measured on that book: 9 of 9 compared pages agree and its PDF comes out
  byte-identical to the one its first conversion made.

## v1.3.5 — 2026-12-18

- Fixed: on pages set on a picture (a paper texture, a tint, a scan's image under traced text), a visible text
  layer whose words were near misses of the printed ones ("c" for every "e", as a font with a broken encoding
  gives) was kept with no flag, and a layer of garbage there stopped for review with a message saying every
  word it had there was printed. 1.3.4 left out of the comparison every layer word over a figure that OCR
  misread or read nowhere, with no limit, and a picture under the whole page counted as a figure. Now a figure
  that covers half the page or more, with more than half of the page's layer words on it, is the page's
  background, and its words are compared like any others. Lettering over a figure is left out only when the
  page compared whole disagrees, and only while it is at most 15% of the page's layer words and a third of the
  lettering. Misreadings are never left out when one letter substitution explains more than half of them (four
  or more). A page's precision is the whole layer's, measured before anything is left out, so a layer of
  garbage is replaced. Both kinds of layer are now replaced, on a texture or on a plain page.
- Changed: a page whose lettering over a picture can't be left out (too much of it, or the page disagrees
  without it too) stops the book for review (`lettering_held`) when nine in ten of the layer's other words are
  printed and they are at least half of its words; otherwise it is compared whole. A correct layer whose
  lettering OCR reads poorly is held for review, not replaced.
- Changed: the review message for `text_layer_figure_pages` says that nine in ten or more of the layer's words
  on those pages are printed only when that holds for every page it names; it no longer says "every word".
- Fixed: a text PDF with a full-page photograph and a short caption could stop at NEEDS_REVIEW
  (`near_empty_ocr`): the render showed only a small part of a soft photograph as a figure. On the PDF route,
  such a page now takes its pictures from the PDF's own image boxes: when they cover 35% of the page or more,
  the page is a picture and its caption (`display_page`), and its figure flag gives their size.
- Internal: OCR words misread over a picture are matched and dropped by their index in OCR's reading, not by
  the identity of Python objects.
- Changed: the list of a book's outputs that bookcap prints when a book is done names the summary hand-off
  note by its real path, so a note written beside an edited one as "(r2)" is named.
- Fixed: a heading of one Chinese or Japanese character ("海") had no words to match it by.
- Changed: reading the words under each link of a built PDF (`verify_links`) gives up after 60 s and reports
  that as a problem, instead of waiting for ever.
- Docs: the Operator Guide's "Figures" says what lettering is left out and when. "Pages held for review" names
  a known case: a raster map with words under dense vector line work (a grid every 18 pt or closer, or
  hatching) stops a correct layer for review.
- Internal: `pdf_source._image_rects` is split into small helpers and needs no complexity exemption;
  `util.fsync_dir` is public; the language in which margin bands are re-read for page numbers is a named
  constant. A new test shows that a book whose layer was replaced rebuilds to the same bytes (two books made
  from the same source differ in their creation date, which is when each was registered).
- Measured with OCR of every compared page: of the 108 generated wrong layers 1.3.4 was measured on, none is
  kept beyond the check's tolerance, 15 are kept within it, 26 stop for review and 67 are replaced or
  repaired, as in 1.3.4. Of 4 more (three set on a paper texture and one on plain pages, each with letters
  swapped or shifted throughout), all 4 are replaced; 1.3.4 kept 1 and stopped 2 for review. On the 83
  generated correct layers the same 5 are replaced and 1 stops for review; of 10 more (raster maps under
  vector grids and hatching, a texture, photo plates), the same 4 with grids every 18 pt or closer or hatching
  stop for review and none is replaced. 25 realistic generated books (novels, textbooks, cookbooks, magazines,
  a picture book, a gift book on a texture, five scans) all reach PDF_READY on their own (1.3.4: 24; the
  cookbook stopped on its photo plates). The figure test took 137.3 s on the 249 books measured, against 140.8
  s for 1.3.4; no book took more than 0.17 s longer.

## v1.3.4 — 2026-12-18

- Fixed: a text layer that lacked light or coloured lettering set over a dark picture (grey 0.6–0.85, yellow)
  was kept with no flag. The page without its images was rendered on one grey ground (0.75), so lettering
  close to that grey left no ink there and was taken for the picture's pixels. That page is now rendered on a
  white and on a black ground: a pixel is drawn where the two renders agree, whatever its colour, and is
  picture or ground where they differ. Drawn ink that covers 8% of a word's box across 40% of its rows is
  lettering too, however busy the picture under it. Such a book now stops for review, as one with dark
  lettering did, once OCR reads enough of the lettering to show that the layer lacks it; when OCR reads
  (almost) none of it, nothing shows that, and the layer is kept.
- Fixed: a scan cut into strips or tiles, with an OCR layer over only some of them, was kept with no flag:
  each image was judged alone, so a strip without layer words counted as a figure and its words were left
  out. Images that touch or overlap (a shared edge within about 1 pt, their spans along it overlapping by half
  or more) are now one picture, and a page whose pictures cover half of it or more, one of them read by the
  layer, has no figures. Such a layer is now replaced.
- Fixed: a correct layer with light or white text over a picture stopped for review ("its lines are not where
  the page prints them"): OCR's words there were left out of the comparison although the layer had them. Only
  OCR's words that the layer lacks are left out now. And the layer's words that the page shows as lettering
  over a figure, which OCR read nowhere on the page or misread in their place (a word like it, not it), are
  left out of the comparison with those misreadings: how much of white lettering over a busy photograph Vision
  reads, and how well, differs between macOS versions, and a correct layer whose lettering OCR missed or
  misread in part could be replaced. An invisible layer (OCR's over a scan) is always compared.
- Fixed: a figure painted through a tiling pattern was not found as an image, so a correct layer of its page
  stopped for review. An area filled with a tiling pattern whose cell draws an image is now an image, and the
  renders without images leave it out.
- Fixed: an edited or foreign Markdown in output/ was overwritten by the next run, while a PDF in the same case
  was kept. The Markdown, its `uncertain.json` and the summary hand-off files are now written in the book's
  `work/` folder and placed in output/ by the PDF's rules: the book's own unchanged file is replaced in place,
  and any other file is left, the new one going beside it as "(r2)". The manifest, the hand-off files and
  `run` name the file the book has now; the regression check (`bookcap/regress.py`) reads that file too. A book
  stopped for review removes those files only if they are as it wrote them. Earlier versions wrote
  `uncertain.json` and the hand-off files without recording them: a book whose Markdown an earlier version
  recorded takes them as its own on its next run.
- Fixed: a run killed right after it replaced a file in output/ left that file unrecorded, so the next run took
  it for a file the tool didn't write: after a killed `redo --text-layer replace`, `redo --text-layer keep` left
  the rejected PDF under the plain name and wrote the kept one as "(r2)". Each move of a PDF, EPUB, Markdown,
  `uncertain.json` or hand-off file into output/ is now recorded in the manifest as pending before it is made,
  and the next run takes the file with that digest as the book's own.
- Fixed: a symlink at the PDF's name (the PDF moved elsewhere and linked back) was replaced by a regular file. A
  symlink is never the book's own file now: the link and its target are left, and the new file is written as
  "(rN)".
- Fixed: four test classes left a temporary folder behind for each of their tests.
- Measured with OCR of every compared page, on 108 generated wrong layers (those 1.3.3 was measured on, and 22
  more: light, coloured or white lettering over dark or busy pictures, veils, scans in strips, images of
  text): none is kept beyond the check's tolerance of one wrong word in ten of a page (1.3.3 kept 9); 15 are
  kept within it (the same 15 as 1.3.3), 26 stop for review and 67 are replaced or repaired. On 83 generated
  correct layers the same 5 are replaced (vector text Vision misreads) and 1 stops for review (a diagram with
  outlined labels); 1.3.3 also stopped 3 more (two with light or white text over a picture, and the pattern
  figure). The figure test took 111.6 s on the 208 books measured, against 108.0 s for 1.3.3: 0.01 s more for
  the median book, at most 0.48 s more (a 120-page book).

## v1.3.3 — 2026-12-18

- Fixed: a text layer missing part of a page was kept, with no flag, when an image lay under or over the
  missing text (a light tint, a white strip, a 2%-opacity picture). Since 1.3.2 OCR's words on an image of 1%
  of the page or more with at most two of the layer's words on it were left out of the comparison, with
  nothing to show they were the image's pixels. Each compared page with such an image is now rendered three
  more times at 150 dpi: as it is, without its images, and without its text. An OCR word is left out only when
  its ink leaves the render without images, or what stays there is not what the page shows; text or shapes
  drawn over or under a picture count like any other words.
- Fixed: correct layers of common illustrated layouts were still replaced by OCR for the whole book: a
  full-bleed plate or a page background texture (the page's images covering 80% of it switched figures off), a
  figure cropped by a clip path (its box reached over the body text, so the layer had words "on" it), and a
  raster map with three or more vector labels over it. The 80% rule is gone, and the two-word rule now counts
  only the layer's words that lie on an image unseen (invisible, or covered by it): an image with more than
  two such words is the page itself (a scan), compared with every word.
- Changed: a page whose layer has only printed words (nine in ten or more) but lacks words that are mostly
  drawn as shapes stops the book for review (`text_layer_figure_pages`) instead of rebuilding it. Lettering
  turned into outlines (a diagram's labels) is in no correct layer, and nothing tells it from a layer missing
  lines drawn as outlines, so both now stop at NEEDS_REVIEW with the layer kept, naming the pages. A scan's
  layer that lacks words is still replaced.
- Fixed: a page was held for review as a figure page whenever it had an image of 1% of the page or more, even
  when its layer had words the page doesn't print, which no figure explains: an illustrated book with junk
  lines in its layer on every page, or chapter pages with a small ornament and a substituted layer, stopped
  for review. A page whose layer has more than one word in ten that the page doesn't print now rebuilds the
  book, figure or not.
- Measured with OCR of every compared page: on the 53 generated books with correct layers of 1.3.2's measure,
  the same 5 are replaced (vector text Vision misreads) and the same 11 of 1,373 pages disagree. On 17 more
  correct illustrated books (full-bleed plates, cropped figures, labelled maps, textured pages, outlined
  labels), 1.3.2 replaced 7; now none is replaced and 1 (a diagram with outlined labels) stops for review. Of
  86 generated wrong layers, 14 are kept, each wrong on at most one word in ten of a page, which the check
  tolerates (1.3.2 kept these and 6 more, which lack text under or over an image); 61 are replaced and 11 stop
  for review. The extra renders added 0.06–0.19 s to the 300-page books measured (a figure on every fifth
  page, on every page, and a scan).
- Changed: when the check replaces a layer, the run and `show` now say that `bin/bookcap redo <book> --stage
  acquire --text-layer keep` keeps it if it is right. The review message names `bin/bookcap`, not `bookcap`.
- Fixed: every redo of a book whose PDF had an "(r2)" name wrote another, byte-identical "(r3)", "(r4)"…, and
  `redo --text-layer keep` after a replaced layer left the rebuilt PDF under the plain name and wrote the kept
  one as "(r2)". A file with the same content under the PDF's name or one of its "(rN)" names is now used as
  it is, and the book's own previous PDF (the file it recorded, unchanged) is replaced in place by an atomic
  rename. A file the tool didn't write, or one changed since, is never touched: the new one is still written
  beside it as "(rN)".
- Fixed: a book stopped for review kept the previous run's Markdown in output/, which matched neither its PDF
  nor its state. When a run stops for review before the text stage, the earlier Markdown (if unchanged), its
  `uncertain.json` and the summary hand-off files are removed; they are written again when the book goes on.
- Fixed: `status` and `show` gave the stage of a book held at the text-layer review as `structure`; it is
  `acquire`, the stage `redo --text-layer` reruns.
- Fixed: `contrib/library/build_library.py --help` ran the build (and stopped on a missing books folder or
  openpyxl) instead of printing its usage. `strip-lines` printed `bookcap redo` instead of `bin/bookcap redo`.
- Added: `bin/bookcap --version`. CITATION.cff gives the version and release date.

## v1.3.2 — 2026-12-18

- Fixed: a correct text layer of an illustrated book was thrown away. Since 1.3.1 every word OCR read on a
  compared page counted as a printed word the layer had to have, including words that are pixels of a
  picture (a chart's labels, a map, a facsimile, a screenshot, code shown as an image), which no text layer
  can have. A page with such a figure failed, figure pages with a caption were always compared (short for
  their ink), and one failing page rebuilt the whole book from OCR: the vector text was lost, the PDF grew
  3–50×, and the run said the layer "says something else than the printed page". OCR's words on a placed
  image (from the images' placement in the page's content stream) are now left out of the page's words when
  the image covers 1% of the page or more, holds at most two of the layer's words, and the page's images
  cover less than 80% of it. A scan, whose layer lies on its image, is still compared with every word, and
  the layer's own words are still looked for among all of OCR's. On 53 generated books with correct layers
  (1,373 pages compared, every page with a layer), the books whose layer would be replaced went from 19 to 5
  and the pages that disagree from 72 to 11: every page that failed only for words in a picture now agrees.
  The five left fail on vector text Vision misreads (an 8.5-pt code listing, a 7%-grey watermark, three
  display-font bodies). Every wrong layer that 1.3.1 replaced is still replaced, also with the scan set smaller
  than the page, except a layer wrong only on figure pages, which now stops for review (below).
- Changed: when only pages with a figure disagree with OCR, the book is no longer rebuilt. The layer is kept
  and the book stops at NEEDS_REVIEW naming the pages (`text_layer_figure_pages`), so a wrong layer there
  doesn't pass silently either.
- Added: `bookcap redo <book> --stage acquire --text-layer keep|replace|check` keeps a PDF's own text layer
  whatever the OCR check says, replaces it with OCR of the pages, or goes back to the check (the default).
  A kept layer that disagrees is recorded (`text_layer_kept`).
- Fixed: the pages compared with OCR never reached the end of the book: the spacing between them was rounded
  down, so a 12-page book was compared on pages 1–8 and a 200-page book stopped at page 176, and wrong last
  pages (a 12-page book whose last 3 pages had another text) reached PDF_READY. The spread now starts at the
  first page with a layer and ends at the last.
- Fixed: `batch run` printed its log lines before the JSON report on stdout, so the report couldn't be read
  as JSON. The log now goes to stderr.
- Fixed: `status` gave the stage of every finished book as `summary` when the summary hand-off is off (the
  default). A PDF_READY book now shows `done`.
- Docs: the README said a right-to-left book stops at NEEDS_REVIEW; that is true for a PDF, scan or photo
  book, not for an EPUB, whose text is kept in logical order. The operator guide says what the 10% tolerance
  of the text-layer check lets through, and how figure pages are checked.

## v1.3.1 — 2026-12-18

- Fixed: a partly wrong text layer reached PDF_READY with no flag. Since 1.3.0 a layer that disagreed with OCR
  in reading order was kept when 60% of its word pairs, taken line by line in any order, agreed; so a layer
  with its lines in the wrong places, a third of its lines missing, a third of them from another text, or
  many lines doubled was kept. Each compared page is now checked both ways: 90% of the layer's words must be
  on the page and 90% of the page's words in the layer, and the words must come in OCR's order or stand where
  OCR read them on the page. A correct layer in two columns still passes (on places: 0.99–1.0); every one of
  those wrong layers is now rebuilt from OCR, and the run, `show` and the suspect `text_layer_replaced` name
  the pages and what is wrong with them.
- Fixed: a layer in Greek or Chinese letters over an English page (a broken font encoding) was kept without
  an OCR check, because Vision can't read those scripts. A layer is now kept unchecked only when OCR of the
  page is weak (Vision reading a script it doesn't know gives confidence 0.3–0.5); when Vision reads the page
  confidently, the layer is replaced.
- Fixed: the text-layer decision was the median of the sampled pages, so two or three wrong pages out of seven
  passed, and a page with under 200 characters of layer was never compared. One compared page that disagrees
  is now enough to rebuild the book from OCR; every page with a layer (20 characters or more) can be sampled;
  a page whose layer is short for its ink is always compared; and a book of more than 225 pages has more
  pages compared (one in 25, at most 16).
- Fixed: a scanned PDF given a text layer (repair mode) was saved with a random /ID, so rebuilding it gave
  other bytes and a second copy, `… (r2).pdf`, which the book then pointed at. Its /ID now comes from the
  content, so a rebuild gives the same bytes and reuses the PDF. A PDF repaired by an earlier version is
  replaced in place on its first rebuild (it differs only in its /ID).
- Fixed: a footnote mark joined the word before it ("The Mill¹" was read as "mill1"), so a chapter heading
  with a mark matched no contents entry and chapters were lost. Superscript and subscript marks, fractions
  and circled numbers now separate words, as they did before 1.3.0. (1.3.0 said English words were split
  exactly as before; that was true only for ASCII text.)
- Changed: an Arabic or Hebrew passage too short to stop the book now gets an `⟦issue: right-to-left: …⟧`
  marker on its page in the Markdown (its letters or words may be in reverse order), counted in
  `open_issues`.
- Fixed: an unpacked EPUB folder without `META-INF/container.xml` ended in "FAILED: FileNotFoundError …"; it
  now says the folder is not a complete EPUB. `contrib/library/build_library.py` and the highlight scripts
  say in one line to install `requirements-optional.txt` when openpyxl is missing, instead of a traceback.
  `bin/bookcap scorecard` on books with no Apple Books page text says no book was scored, not "0 of 0 scored
  books pass". The last command hints that said `bookcap …` say `bin/bookcap …`.

## v1.3.0 — 2026-12-17

- Fixed: a correct text layer on a two-column page (or any layout OCR reads in another order) was replaced
  by OCR, because the two were compared in reading order. When they disagree in order, they are now also
  compared line by line in any order (neighbouring word pairs); a layer that agrees that way is kept, and the
  run says so. A layer that says something else is still replaced, and the run and `show` now say why
  (suspect `text_layer_replaced`).
- Fixed: a Russian or Chinese contents page gave wrong chapter titles, and a Chinese chapter was lost: the
  word patterns behind structure, contents matching, the readers' check, search samples and the library
  tools matched only a–z. They now use one Unicode helper (`bookcap.util.words`), which splits Chinese into
  character pairs; contents headings in other languages ("Содержание", "目录", …) are recognised, and
  "3粮仓" is read as chapter 3. English words are split exactly as before.
- Fixed: `contrib/library/check.py` said "WRONG PAGE" for any quote with no Latin letters, present or not.
  Quotes are compared in any script, and a quote with no letters or digits is "NOT FOUND".
- Fixed: a Chinese PDF typeset by macOS stopped at NEEDS_REVIEW: one text extractor returns CJK radicals
  (⺠) where another returns the ideographs (民). Text is compared after NFKC and radical folding.
- Fixed: a correct Greek text layer was replaced by OCR that can't read Greek. Apple Vision reads no Greek
  and no Hebrew; when most of a layer's letters are in a script Vision can't read with `ocr_languages`, the
  layer is kept as it is and marked not checked (suspect `text_layer_unchecked`). `doctor` and `run` warn
  about an `ocr_languages` entry Vision doesn't read (`bookcap-native ocr-languages` lists them). The README
  and the operator guide now say exactly what is tested: Latin, Cyrillic and Simplified Chinese; Greek
  scans and right-to-left text are not supported.
- Fixed: a page mostly of block quotation ran its paragraphs together (the quotation's edge was taken for
  the margin). In an indented run (a quotation, a right-hand column), a line that ends short now starts a
  new paragraph only if the next line's first word would have fitted after it, so a quotation or column set
  ragged right is no longer cut into a paragraph per line or two. This changes the paragraphs of such pages
  in English books too.
- Changed: right-to-left words are no longer among the words PDFKit is asked to find in the finished PDF
  (its search of them depends on how the PDF stores their order).
- Fixed: Chinese lines were joined with a space at line ends.
- Fixed: one Hebrew or Arabic line stopped an English book at NEEDS_REVIEW. A book stops only when
  right-to-left letters are 5% of its text or more; a shorter passage is named in the log and in
  `validation.json` (`rtl_passages`).
- Fixed: turning `summary_handoff` on or off left finished books as they were (header fields, hand-off files,
  state), and the hint for a SUMMARY_PENDING book pointed at `produce` with the hand-off off. The next
  `bin/bookcap run <book>` now writes the Markdown again to match the setting; off, it removes the hand-off
  files and the book goes to PDF_READY.
- Fixed: `--until SUMMARY_PENDING` with the hand-off off silently stopped at PDF_READY; it now says so.
- Fixed: four highlight scripts (`extract_books.py`, `verify_books.py`, `new_book_checks.py`,
  `build_writeups.py`) gave a traceback when run without arguments; they print their usage.
- Fixed: a batch book waiting for another process's on-screen capture was reported as "another bookcap
  process was working on this book", and a capture blocked that way was counted FAILED. It is BUSY with the
  real reason.

## v1.2.1 — 2026-12-17

- Changed: the summary hand-off is now opt-in. A converted book ends at `PDF_READY`, with no
  `SUMMARY_HANDOFF.md` and no summary-framework fields in its Markdown header, and `run` no longer points
  at `bin/bookcap produce`, which needs a framework folder that is not part of the repository. Add
  `summary_handoff = true` to `<workspace>/config.toml` to keep the previous behaviour (books end at
  `SUMMARY_PENDING` with the hand-off file and header fields). The hand-off code moved to
  `contrib/bookcap_contrib/handoff.py`; `bin/bookcap summary prepare|record` is forwarded there like
  `produce`, and both refuse with the line to add while the hand-off is off. `doctor` prints the setting.
- Fixed: OCR lines with no letter a–z were deleted as ornaments, which removed every Cyrillic, Greek,
  Arabic, Hebrew and Chinese line from scanned pages. Letters are now any Unicode letter, defined once
  (`bookcap.util.word_chars`, `has_letter`) and used by every check that counts letters. ASCII text is
  counted exactly as before.
- Fixed: the text-layer and EPUB second-extraction checks compared only a–z and 0–9, so a page in
  another script compared nothing and "agreed" at 1.000: a wrong Russian text layer was kept, and an EPUB
  whose items have no comparable text passed on "0 spine items compared". They now compare all letters and
  digits; a page with too little text is reported "not compared", and an EPUB with nothing compared stops at
  NEEDS_REVIEW.
- Fixed: a PDF or scan with Arabic or Hebrew text gave its Markdown lines reversed. Right-to-left text is
  not supported: such a book now stops at NEEDS_REVIEW with "right-to-left text is not supported" and the
  pages it found. The README and operator guide say which scripts work and how (`ocr_languages`).
- Fixed: the Cyrillic look-alike repair turned Russian words such as КАРТА into Latin ones. It now
  replaces look-alikes only in words that are otherwise Latin or beside Latin text and digits, never when
  `ocr_languages` names a Cyrillic language; "З Мау 1905" is still read as "3 May 1905".
- Fixed: changing `ocr_languages` paused every finished book on its next `run`. Only books still being
  converted after OCR are paused now.
- Fixed: the lines of an indented block quotation, and of a two-column page's right-hand column, each
  became a paragraph of their own in the Markdown. Lines of an indented run now join their paragraph
  unless the line before stops short of the run's right edge.
- Fixed: a photo of a page taken sideways with no EXIF orientation was split as a two-page spread at the
  white band between two paragraphs. A photo whose lines of type run up or down is no longer split; it is
  turned upright after OCR, like a tilted photo.
- Fixed: EPUB paths are URLs: `chapter%201.xhtml` now finds `chapter 1.xhtml`.
- Fixed: a second `batch run` overlapping the first stopped with exit 2 and no report when it reached a
  book the first was converting. That book's outcome is now `BUSY` (needs attention, exit 1) and the rest
  run; `batch add` takes a lock while it writes the queue.
- Fixed: `summary record` took no lock and recorded a summary for an unfinished book. It now holds the
  book's lock, refuses a book that is not finished and stores the summary's absolute path.
- Fixed: `produce` left a stage "running" when its task could not start. It is now marked failed with
  the error.
- Fixed: in the library build, a book registered first but finished later took the Book id and plain
  file name of a same-title book already built. Ids and names, once given, now stay with their book.
- Fixed: `slim.py` logged an EPUB book as "PDF on Drive as X.epub"; it says EPUB. `slim.py --book <id>`
  exits 1 when it left the named book as it was.
- Fixed: `regress` failed without a `config.toml` in the workspace; a book that ends at `PDF_READY` matches
  its answer key (which names a converted book SUMMARY_PENDING, as before).
- `bin/bookcap qa` prints where its report is (`books/<book>/qa/report.json`); `--out` has help text.
  `doctor` prints `ocr_languages` and whether the summary hand-off is on. RECOVERY.md and
  SUMMARY_HANDOFF.md name commands as `bin/bookcap …`. docs/DEMO.md is a new recorded run.
- Internal: four unused functions removed; the stage reset and low-disk check are shared, not copied;
  CI fails under a coverage minimum. New tests cover Cyrillic, Greek, Arabic, Hebrew and Chinese text.

## v1.2.0 — 2026-12-17

- Fixed: the two Vision re-reads of a page's top and bottom margins had no time limit, so a stalled Vision
  call could hang a run while it held the book lock. Each band now gives up after two minutes and is skipped.
- Fixed: `bookcap run` (and `resume`, `redo`) on a book slimmed by `contrib/library/slim.py` re-hashed its
  outputs, reset the stages whose files were in the Trash and failed on the missing source copy (FAILED),
  and the next library build dropped the book. A slimmed book (its folder has `drive_pdf.json`) is now left
  as it is: `run`, `resume` and `batch run` print that its PDF is on Drive and how to work on it again (put
  its files back from the Trash and delete `drive_pdf.json`, or add the source again), and `redo`,
  `redo-page`, `rebuild-pages`, `recapture`, `accept`, `strip-lines`, `meta`, `structure set|accept`,
  `produce`, `summary prepare` and `regress` (`--set`, `--update`, or a set chosen before the book was
  slimmed) refuse before changing anything. `summary record` still records a summary; it changes only the
  manifest (SUMMARY_PENDING → COMPLETE).
- Fixed: `slim.py --book <record>` also slimmed every record whose name starts with `<record>`, such as the
  book's `-rescan`. It now slims the record it names; a prefix is still enough when it fits exactly one
  record, and one that fits several is refused with their names before anything is trashed.
- `slim.py` holds bookcap's lock on each book while it slims it (a book a bookcap command is working on is
  skipped, to slim on the next run), writes `drive_pdf.json` atomically (a stopped run no longer leaves a
  partial marker that later runs took as "already slimmed"), and logs leftovers trashed on a later run as
  such in `SLIMMED.md`.
- Fixed: a complete photo set could be reported as pages missing (and stop at NEEDS_REVIEW) because the
  completeness count used the page numbers of the first OCR pass. It now counts the numbers the OCR stage
  read, which recovers folio lines the first pass missed, with unnumbered pages filling their gaps as before.
- Fixed: two finished books whose library files had the same name (a PDF and its rescan, or two books with
  one title) wrote the same file, so one silently replaced the other while the build reported a file for
  each. The book registered first keeps the plain name; the other's file and Drive name get its record's
  source digest, e.g. `(c028d8ce-rescan)`, and the build prints a `NAME CLASH` line. File names that don't
  clash are unchanged. Two such books that also shared one library Book id (two editions, or a PDF and an
  EPUB, of one title) get one each the same way: the one registered first keeps the short id, the other
  uses its record name, so `page.py`, `check.py`, `search.py --book`, `briefs/` and `meta/` reach both. Ids
  no other book shares are unchanged.
- Fixed: a `redo` refused for one of its options (an order file for the wrong stage, a missing corrections
  file) still saved the options handled before it, such as `--ocr-passes`, for the next run. Every option is
  now checked before any is saved.
- Fixed: one damaged `manifest.json` made every command end in a traceback. That book is now left out with
  a warning naming the file, and the other books work.
- An order file's names that match no photo, and photos it leaves out (they go to the end), are warned
  about at `add-photos`, `redo --order-file` and `run`, and flagged on the book; an order file that names
  none of the photos, or is gone, is refused with its path. `add-photos` refuses a folder with no photos and
  `add-epub` a file that isn't a zip, instead of registering a book that can only fail.
- The invisible OCR font in the PDFs has a fixed date, so a rebuilt book gives the same PDF bytes in any
  workspace, also after `cache/` is cleared; before, the font carried the time the workspace's font cache was
  made. A workspace keeps the font it already has (its PDFs don't change); the cache is now written
  atomically. docs/ARCHITECTURE.md says what "deterministic bytes" covers.
- Chapter titles found from a short contents page (fewer than three entries) no longer keep the dot leaders
  and page number (`One The Mill . . . 1`).
- Photos: two alike photos (forms, worksheets) where only one page number was read are no longer merged as
  duplicates when a magnified re-read of the other page's margins finds a different number.
- Docs: a page turn settles after two identical frames (`limits.settle_stable_frames`), not three; the
  `--expected-range` error shows the flag's own form.

- `slim.py` keeps an EPUB book's "Full Text draft" Markdown, which the library build reads its text from;
  before, an EPUB book dropped out of the library after upload-then-slim. (A book slimmed by an older
  version is reported as SKIPPED with the reason: put the Markdown back from the Mac Trash.)
- `contrib/library`: a finished book whose PDF can't be read (gone, or slimmed while the Drive mount is
  offline) or whose `manifest.json` is damaged is SKIPPED with the reason and counted, instead of stopping
  the build with a traceback. If the last build has its library file, that file is kept unchanged.
  `build_master.py`, `page.py`, `check.py`, `slim.py` and `inventory_ibooks.py` explain a missing input or a
  wrong command line; `build_library.py` writes nothing until its inputs are found.
- Photos: a photo with no readable page number stays where capture order puts it among the numbered ones,
  so a title or contents page shot before page 1 stays before it instead of going to the end of the book or
  into a missing page later on; a run of such photos fills the missing numbers between its neighbours in
  capture order. The flag says where an unnumbered photo was put. Two photos with different printed page
  numbers are never merged as duplicates, however alike they look.
- `redo --stage acquire` reads a PDF, EPUB or photo book's source again (only an Apple Books capture is sent
  to `recapture`), and takes `--order-file` and `--expected-range` for a photo book, as the refusal to
  register the same photos again with other values says.
- Off macOS, `add-pdf`, `add-epub`, `add-photos`, `run`, `resume`, `redo`, `redo-page`, `rebuild-pages` and
  `batch add`/`run` stop at once (converting needs Apple Vision, PDFKit and textutil) instead of registering
  a book that can only fail.
- `upload-plan` on an approved book whose file is gone says which file and why, instead of a traceback.
- Leak guard: a PDF, image, zip or database is refused by its content whatever it is named, and a NUL byte
  anywhere in a file (not only in its first 4 KB) marks it as binary.

- Resuming after a run was stopped mid-render works: page images (PDF renders, photo copies, capture pages)
  are written under a temporary name and renamed when complete, and a cut-off image left by an older
  version is made again instead of failing the book.
- A FAILED book gets a `RECOVERY.md` with the stage, the reason and what to do; the printed hint gives the
  reason too. `resume` files it away as before.
- The Apple Books capture commands (`add-books`, `books-queue`, `recapture`) stop at once off macOS with
  "Apple Books capture requires macOS"; a `bookcap` installed with a plain `pip install .`
  refuses to run and says to install the checkout. `doctor` says when it is not on macOS.
- `contrib/library`: the build skips books that aren't finished (listed as SKIPPED, counted in the summary)
  and replaces `Text/` only once every book is built; EPUB books are now in the library (cut at the EPUB's
  printed pages, or at its spine items). The cache defaults to `<workspace>/library-cache` (`library.toml`
  `cache` still overrides it). A missing Book List export is a message, not a traceback.
- `slim.py` compares the Drive copy's SHA-256 by default (`--size-only` for the old size match), never slims
  an unfinished book, and `--apply` with nothing selected refuses instead of reporting "total trashed".
- `refresh_highlights.py`: the new-book checks' optional inputs come from `library.toml`
  (`sideloaded_books`, `image_highlight_rows`, `toc_baseline`) or flags; a check whose input isn't set is
  skipped and the report says so. A missing backup, Book List or `inventory_csv` is a clear error.
- Highlight notes carry the date they were extracted (an unchanged note keeps its installed date).
- `upload-plan` and `upload plan` list `notes` saying why something isn't planned. `produce` exit codes are
  documented (0, 3 when held, 2 on an error); a missing summary-framework file is a message, not a traceback.
- Leak guard: titles written in CamelCase, with dots, or with a straight instead of a curly apostrophe (or
  the other way round) are caught.
- A short EPUB page map says why it isn't used; the photos range hint names `--expected-range FIRST LAST`.

- `CLAUDE.md`, `.claude/` and `docs/history/` are no longer tracked; they stay as local files. The
  page-reviewer agent definition is now `examples/page-reviewer.md`.
- `contrib/library` reads its Drive names, folders and the wording of the generated files from the
  workspace (`library.toml`, `config.toml`, `library-text.toml`) instead of the code. New
  `library.toml` keys: `book_file_prefix`, `master_name`, `drive_pdfs_folder`, `notes_skip_dirs`,
  `summaries_doc`, `text_template`.
- `contrib/README.md` describes the optional library workflow.
- The `cli` agent runner keeps the operator's own Claude Code setup out of agent runs: `--permission-mode
  dontAsk`, project settings only, safe mode (no CLAUDE.md, skills, plugins or hooks), auto-memory off and
  deny rules for network commands.
- An unpacked EPUB folder with a link pointing outside it is refused when it is packed, as when it is read.
- Leak guard: patterns for current OpenAI, Google OAuth, Stripe, Slack, AWS, npm and Hugging Face keys;
  commit messages get the denylist and secret checks as well as the title check.
- `bin/bookcap` runs without a repo `.venv` (`$BOOKCAP_PYTHON`, the active virtualenv or `python3`), and the
  demo runs from any virtualenv. The build needs setuptools 77.0.1 or newer.
- Packaging: `pyproject.toml` with a `bookcap` entry point (`pip install -e .`); the version is read
  from `bookcap/__init__.py`. `bin/bookcap` works as before.
- Code style: Ruff lint and format rules in `pyproject.toml`, applied to the whole tree and checked in
  CI. The formatting commit is listed in `.git-blame-ignore-revs`.
- `bookcap/ocrfix.py` is now the package `bookcap/ocrfix/` (word list, garbled quotes, quote
  punctuation from ink, line repairs, reader-text corrections). Every name is still importable from
  `bookcap.ocrfix`.
- `bookcap -v` logs fallbacks that used to be silent (an optional check that couldn't run, a missing
  file read as empty) to stderr. Default output is unchanged.
- CI: Linux runs every test that doesn't need macOS (the rest skip themselves), plus mypy on the
  modules listed in `pyproject.toml` and a coverage report. Dependabot watches pip and GitHub Actions.
- `.gitignore`: workspace folder patterns are anchored at the repository root; build, coverage and
  tool caches are ignored; `docs/img/` may hold README screenshots (the leak guard allows images there,
  size-capped).
- Renamed: the remaining `personal-book-capture` strings, including the PDF Creator and XMP
  CreatorTool fields and the `method:` line of a Markdown draft, now say `book-to-pdf-to-markdown`.
  The leak guard recognises drafts under either name. A rebuilt PDF therefore differs from an older
  build of the same book in its metadata.
- The credit line reads "Designed, directed and verified by Jonathan Ferry; implemented with AI pair
  programming in Claude Code." (README and NOTICE).
- Moved the personal library workflow out of the converter into `contrib/`: `library/` →
  `contrib/library/`, `highlights/` → `contrib/highlights/`, `tools/pilot.py` →
  `contrib/tools/pilot.py`, and `bookcap/produce.py`, `agents.py`, `upload.py`, `briefs/` and the
  summary checkers (`fwtools/check_summary.py`, `fwtools/library_index.py`) → the package
  `contrib/bookcap_contrib/`. `bookcap/` never imports it (tested). `bin/bookcap produce`, `approve`,
  `upload`, `upload-plan` and `index` keep working: the wrapper forwards them to
  `contrib/bin/bookcap-contrib`. The summary handoff (`bookcap summary`) and the Markdown check
  (`fwtools/check_fulltext.py`) stay in the converter.
- Fixed: an Apple Books window title with a backslash or a double quote broke the AppleScripts that close
  pop-ups, find the end-of-book card and move the window. All of them now use one escaper,
  `bookcap.util.applescript_string`.
- Fixed: an unpacked EPUB folder could point outside itself (`container.xml`, a link, a symlink); such a
  member is refused, and the member size cap applies to folders too.
- Agent stage: the transcript audit now flags `~`, relative and any absolute path outside the task folder,
  writes outside `out/` and `scratch/`, and every tool not on an explicit allow-list (no exemption for
  desktop-app tools). The checker command is built in code and recorded in `commands.json`, not scraped
  from the brief, so a title can't add an allowed command; titles and authors with a backtick or a control
  character are refused at registration. The CLI no longer gets bare `Glob`, `Grep`, `ls` or `wc` rules.
- Packaging: the package holds the converter only; `bookcap_contrib` and the `bookcap-contrib` script are
  no longer installed (`bin/bookcap` and `contrib/bin/bookcap-contrib` run contrib from the checkout).
  Without the checkout's Swift source, the native helper now says so. `scripts/setup.sh --dev` installs
  the test and lint tools.
- Session-runner cost estimates: a model with no known rate gets no estimate instead of another model's.
- Fixed: an EPUB member larger than the size cap is refused before it is read into memory.

## v1.1.0 — 2026-12-15

Fixes and checks (#10–#29). Python 3.12 or newer is now
required. Existing books' PDFs and text are unaffected: nothing below changes how they are made.

- Fixed: after a crash halfway through writing a journal line, the next record appended to that
  journal was unreadable and the one after it made the journal fail as corrupt. The torn bytes are now
  moved to `<journal>.torn` before the next append, a final record that only lost its newline is kept,
  and reading a journal never changes it.
- Fixed: an operator's `bookcap accept` covered every later problem of the same kind on the same page, so
  a new finding there (another region, other missing text) went straight to PDF_READY. Acceptances are
  now recorded under a versioned key that includes a digest of the finding as shown; a changed finding
  is asked again, acceptances from older keys are asked once more, and `accept` records every problem,
  not only the first 30 it displays.
- Fixed: an agent stage's outputs were adopted whenever its files existed and the last audit wasn't
  flagged, so a missing transcript or files edited after their audit still counted. Every audit now
  records the outputs' digests; outputs are adopted only with a clean audit or the operator's noted
  decision (`bookcap produce --adopt-unaudited`) recorded for exactly those files, otherwise the book
  stops for review. Three limits that nothing read (`tool_timeout_s`, `max_agent_usd_per_batch`,
  `ai_token_budget_per_batch`) load with a note, and docs/PRODUCTION.md lists what each limit enforces (#22).
- `run`, `resume` and `batch run` print what to do next: a converted book's real file paths, or the
  `bin/bookcap` command that fits a held book's state (#23).
- The command-line parser is built by one helper per group of commands instead of one long block; a
  dump of the whole parser is identical before and after (#24).
- The web-address rules moved unchanged from `pdfbuild.py` to `webaddress.py`; 1,654 sample cases give
  identical results (#25).
- `examples/demo.py`: a self-contained walkthrough on generated content (convert a mixed PDF, find a
  phrase under its page marker, run QA, show reuse; an interrupted and a skipped capture in the
  simulator), with a recorded run in docs/DEMO.md. The README gains a source/output/citation table and
  how OCR text is repaired (#26).
- Fixed: `bookcap qa` flagged nearly every line of a PDF whose own text layer was kept as off-centre (on
  a real 208-page book, 192 pages): a publisher's boxes follow font metrics, not the letters. Such a
  layer is now judged against its own usual offset per line size; on that book 192 flagged pages
  became 11 (#27).
- Fixed: `bookcap qa` paired the PDF's pages with the book's pages up to the shorter list, so a PDF with
  fewer pages produced a clean-looking report for part of the book; it also crashed on a PDF page whose
  own text layer was kept (`KeyError: 'image'`) and read OCR from a fixed path. QA now stops when the
  counts differ, moves the previous report aside so it never looks current, reads each page's recorded
  image and OCR path (shared with the HTML review), and points EPUB books to their own checks (#12).
- Fixed: `uploads_enabled = "false"` in config.toml, or `approved = "false"` in a batch file, was read as
  true (a quoted word is a non-empty string). Both now must be real TOML booleans, missing means false,
  and any other value is refused with the file and key named, before anything is registered or queued.
  Limits are checked for type and range, blank capture authorizations and disordered photo page ranges
  are refused, and a bad config.toml is reported without a traceback (#13).
- Changed: Python 3.12 or newer is required (the pinned NumPy needs it; the README said 3.11). Setup
  checks the interpreter and an existing `.venv` and stops with instructions instead of failing in pip.
  `requirements-optional.txt` pins `openpyxl` for the `library/` and `highlights/` scripts, and `bookcap
  doctor` lists it separately from what conversion needs (#13).
- Fixed: registering a PDF with `--rescan` after its preserved copy failed with "book already exists". A
  rescan now gets its own id (`…-rescan`), either order works, a folder name already taken gets a numeric
  suffix, registration runs under a lock, existing ids are unchanged, and re-registering with different
  options is refused instead of silently ignored (#14).
- Fixed: the OCR cache was keyed by the image alone, so reading the same image in another language
  returned the first language's result. The key now includes the ordered languages, the recognition
  options and a cache format version; an older entry is reused only when it records the same languages,
  and is never deleted. `redo-page` removes the entry for the file OCR actually reads, and a book whose
  OCR used other languages than config.toml now names pauses and asks for `redo --stage ocr` (#14).
- README: the claims under "Why trust the output" describe what is tested ("Interrupted runs resume"
  instead of "Nothing is lost"; low-confidence lines flagged instead of "never guessed"), and the
  regression check is labelled as the maintainer's manual step on a private set (#15).
- CI: no more unclosed-file warnings (144 in a full local run); GitHub Actions pinned to full commit
  SHAs; docs/TESTING.md describes the warning check and the dependency-review routine (#16).
- Workspace data stays out of Git more reliably: one shared definition of the workspace that refuses a
  location inside the repository (symlinks included); `.gitignore` and the leak guard cover workspace
  file names; the pre-push hook checks every file version and message in the commits being pushed; setup
  keeps a hooks path you set yourself (#17).
- Fixed: `batch run` exited 0 whatever happened, put finished and held books in one list, and left out
  captures not started for low disk space. Its report now gives every book an outcome (`DEFERRED` with a
  reason when it was not started) and a `needs_attention` list; it exits 1 when any book needs you. A
  regression check with no books chosen is an error instead of "0 of 0 books with no differences" (#18).
- Fixed: a photo folder or unpacked EPUB changed after registration was processed under its old identity.
  Both routes re-check the source fingerprint before and after reading it and stop with instructions to
  register it again (#19).
- docs/PRODUCTION.md says what stays on this Mac and what an agent can see: conversion makes no model or
  Drive call (now tested), an agent's task folder holds the book's full text, and the CLI's permission
  rules are not an operating-system sandbox (#20).
- Code comments, docstrings and messages refer to "the operator" instead of a named person, and no
  longer cite a private to-do list (#7).
- The 46 test files named by date (`test_fixes_1203d.py`, `test_reader_regressions_1206b.py`, …) are
  renamed by what they test (`test_word_boxes_and_short_misreads.py`, `test_reader_note_numbers.py`, …).
  Test contents are unchanged; older entries below use the old names, and the renaming commit lists
  every old → new pair.

## v1.0.0 — 2026-12-14

First versioned public release. Changes since #133:

- **Drive comparison** (`library/changed.py --remote`): files missing from the Drive for desktop copy
  are now reported as NEW, and each line says what it was compared against, so a lagging mount can't
  lead to a duplicate upload.
- **Reviewed build warnings:** `[structure_ok]` in `library.toml` lists structure warnings that were
  checked and are fine, with the reason. The build reports them as accepted, and warns when an entry
  no longer matches anything. Used for three warnings on two books.
- **Licence:** Apache-2.0 with a NOTICE file (keep it when you redistribute) and `CITATION.cff`. The
  upstream MIT licence stays in `LICENSE-UPSTREAM-MIT` for the code carried over.
- **For outside readers:** README rewritten (sample output, limits, forking and credit); docs no
  longer refer to one person's paths or decisions; `CLAUDE.md` holds only general project rules.
- **Housekeeping:** `.gitignore` covers editor and tool caches and Claude Code's personal files;
  version set to 1.0.0.
