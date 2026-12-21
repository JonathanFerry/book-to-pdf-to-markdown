# OCR accuracy benchmark

How often does the converted text differ from the printed page? This benchmark converts scans of public-domain
books with the ordinary command line and compares the Markdown with transcriptions that volunteers on English
Wikisource have proofread twice.

## Results in short

Version 1.5.2, macOS 27.2.1 (Apple Vision revision 3), 2026-12-19: 42 works, drawn at random, 15 pages of each.

- **1.53% character errors** (95% interval 0.78% to 2.25%) **and 3.01% word errors** (1.70% to 4.20%). Half the works
  have 0.29% of characters wrong or less, and 30 of the 42 are under 1%. The worst has 10.78%.
- **The 12 works the rules were not developed on: 1.68% and 2.83%.**
- **The right printed page number** on 514 of the 546 pages that print one.
- **A running head or page number left in the text** on 112 of the 563 pages that have one.

What the three rates count:

- **Character errors:** letters and digits that must be inserted, deleted or changed to turn one text into the
  other, per letter of the transcription. Case, punctuation, line breaks and spacing don't count.
- **Word errors:** the same for whole words. One wrong letter makes a wrong word; a missing space makes two.
- **Character errors, as printed:** every character but spaces, so capitals, accents and punctuation count.
  Straight and curly quotes are equal, and so are the kinds of dash.

The 95% intervals resample whole books, because the pages of one book share its type and its scan. With so few
books, and one or two much worse than the rest, they are a rough guide and tend to be too narrow.

## Works the converter had not seen

No rule was changed because of these 12 works. The rules for dense columns were corrected once more after they were
converted, but none of their pages is set that way, so their results stand. They are the fairest test here:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [1190470](https://en.wikisource.org/?curid=1190470) | 1913 | 15 | 3,769 | 7.68% | 12.87% | 10.12% |
| [4366895](https://en.wikisource.org/?curid=4366895) | 1914 | 15 | 2,728 | 0.10% | 0.51% | 0.41% |
| [1777175](https://en.wikisource.org/?curid=1777175) | 1904 | 15 | 3,707 | 1.78% | 1.81% | 1.91% |
| [3903849](https://en.wikisource.org/?curid=3903849) | 1878 | 15 | 4,078 | 0.06% | 0.71% | 0.24% |
| [950514](https://en.wikisource.org/?curid=950514) | 1916 | 15 | 2,685 | 2.11% | 2.68% | 3.08% |
| [2248486](https://en.wikisource.org/?curid=2248486) | 1819 | 15 | 1,457 | 0.54% | 1.72% | 0.90% |
| [1526114](https://en.wikisource.org/?curid=1526114) | 1920 | 15 | 4,018 | 2.78% | 5.18% | 3.11% |
| [3917386](https://en.wikisource.org/?curid=3917386) | 1851 | 15 | 4,806 | 0.35% | 1.60% | 0.62% |
| [1897733](https://en.wikisource.org/?curid=1897733) | 1888 | 15 | 2,031 | 3.45% | 4.53% | 57.48% |
| [2188010](https://en.wikisource.org/?curid=2188010) | 1908 | 15 | 2,242 | 0.09% | 0.45% | 0.17% |
| [477826](https://en.wikisource.org/?curid=477826) | 1883 | 15 | 3,248 | 0.11% | 0.34% | 1.76% |
| [1537402](https://en.wikisource.org/?curid=1537402) | 1864 | 15 | 4,220 | 0.06% | 0.36% | 0.14% |
| **All** (95% interval) | | 180 | 38,989 | **1.68%** (0.50% to 3.33%) | **2.83%** (1.11% to 5.34%) | **7.80%** (1.00% to 19.44%) |

- 1190470 is a book on the weather. Most of its errors are numbers and words inside its maps, which the
  transcription leaves out. The converter stopped it for review.
- 1897733's high rate as printed comes from two contents pages: the transcription has several thousand full stops
  for the dotted lines that lead to the page numbers, and the converter leaves them out.
- 1526114 is a travel magazine with pictures set into two columns; a few passages come out of order. Its running
  heads, which change from page to page, stay in the text.
- 2188010 prints its page numbers between dashes ("- 109 -"), which the converter doesn't recognise: none of its 12 is
  right and 11 stay in the text. That book and 950514 (6 of 15 right) make up nearly all the missing page numbers.

## Works the rules were developed on

The first run, of version 1.4.0, was made on these 12 works, and the rules for running heads, page numbers and
badly read books were written with them in view. Their result therefore says less about other books:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [1573815](https://en.wikisource.org/?curid=1573815) | 1918 | 15 | 4,435 | 0.72% | 0.86% | 0.86% |
| [1163603](https://en.wikisource.org/?curid=1163603) | 1920 | 15 | 3,006 | 0.10% | 0.37% | 0.40% |
| [3745881](https://en.wikisource.org/?curid=3745881) | 1830 | 15 | 2,768 | 0.43% | 1.84% | 0.67% |
| [1513081](https://en.wikisource.org/?curid=1513081) | 1896 | 15 | 2,845 | 0.09% | 0.35% | 0.39% |
| [3864737](https://en.wikisource.org/?curid=3864737) | 1905 | 15 | 1,914 | 0.58% | 1.72% | 0.69% |
| [1206043](https://en.wikisource.org/?curid=1206043) | 1909 | 15 | 5,629 | 0.24% | 0.66% | 0.41% |
| [1412267](https://en.wikisource.org/?curid=1412267) | 1906 | 15 | 3,733 | 0.04% | 0.40% | 0.42% |
| [3599545](https://en.wikisource.org/?curid=3599545) | 1849 | 15 | 3,762 | 0.23% | 1.06% | 0.69% |
| [3276794](https://en.wikisource.org/?curid=3276794) | 1922 | 15 | 3,565 | 0.08% | 0.48% | 0.26% |
| [3599560](https://en.wikisource.org/?curid=3599560) | 1857 | 15 | 2,464 | 0.24% | 1.30% | 0.87% |
| [3407910](https://en.wikisource.org/?curid=3407910) | 1915 | 15 | 2,647 | 0.16% | 0.34% | 0.43% |
| [2640024](https://en.wikisource.org/?curid=2640024) | 1860 | 15 | 3,175 | 2.79% | 12.50% | 4.33% |
| **All** (95% interval) | | 180 | 39,943 | **0.48%** (0.18% to 0.96%) | **1.73%** (0.64% to 3.85%) | **0.86%** (0.46% to 1.59%) |

- **One book makes up over half of the word errors.** Work 2640024 is set throughout in an ornamental script type
  that looks like handwriting, and about 1 word in 8 is wrong. The converter stopped it for review.
- 13 of the 177 pages with a running head or page number keep one; all 177 have the right printed number.

Six more works were converted once with version 1.5.0, when its rules were final. Some of 1.5.1's changes were
checked on them, so they are no longer unseen:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [4294509](https://en.wikisource.org/?curid=4294509) | 1922 | 15 | 3,701 | 0.05% | 0.19% | 0.26% |
| [348915](https://en.wikisource.org/?curid=348915) | 1920 | 15 | 2,640 | 10.78% | 14.51% | 12.13% |
| [2192892](https://en.wikisource.org/?curid=2192892) | 1907 | 15 | 2,803 | 0.27% | 0.86% | 0.63% |
| [2408017](https://en.wikisource.org/?curid=2408017) | 1886 | 15 | 3,053 | 0.45% | 1.70% | 0.58% |
| [4390270](https://en.wikisource.org/?curid=4390270) | 1928 | 15 | 3,504 | 0.11% | 0.43% | 0.22% |
| [453677](https://en.wikisource.org/?curid=453677) | 1922 | 15 | 2,673 | 0.21% | 0.97% | 0.32% |
| **All** (95% interval) | | 90 | 18,374 | **1.68%** (0.13% to 5.02%) | **2.76%** (0.49% to 7.18%) | **2.06%** (0.30% to 5.80%) |

- **Work 348915 is a cookery book.** Its words are read nearly all correctly, but short ingredient lists set in two
  or three columns come out in the wrong order, which counts as errors. The other five together: 0.21% of
  characters, 0.79% of words.
- 7 of the 72 pages with a running head or page number keep one; all 72 have the right printed number.

Twelve more were first converted with version 1.5.1. They showed the fault with dense columns that 1.5.2 fixes, so they
too are no longer unseen:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [4364155](https://en.wikisource.org/?curid=4364155) | 1826 | 15 | 2,085 | 0.31% | 1.39% | 0.76% |
| [1848259](https://en.wikisource.org/?curid=1848259) | 1900 | 15 | 3,042 | 0.34% | 1.02% | 0.47% |
| [1632397](https://en.wikisource.org/?curid=1632397) | 1883 | 15 | 1,050 | 8.20% | 12.38% | 8.43% |
| [3748310](https://en.wikisource.org/?curid=3748310) | 1922 | 15 | 55 | 0.71% | 12.73% | 1.67% |
| [3143512](https://en.wikisource.org/?curid=3143512) | 1861 | 15 | 4,288 | 0.20% | 0.82% | 0.39% |
| [2040286](https://en.wikisource.org/?curid=2040286) | 1865 | 15 | 13,259 | 3.00% | 6.47% | 3.53% |
| [1399922](https://en.wikisource.org/?curid=1399922) | 1865 | 15 | 13,034 | 3.65% | 6.57% | 4.00% |
| [1641485](https://en.wikisource.org/?curid=1641485) | 1905 | 15 | 2,895 | 0.12% | 0.45% | 0.20% |
| [4403722](https://en.wikisource.org/?curid=4403722) | 1928 | 15 | 1,403 | 1.55% | 2.71% | 1.72% |
| [4404055](https://en.wikisource.org/?curid=4404055) | 1926 | 15 | 3,879 | 0.10% | 0.52% | 0.44% |
| [1260558](https://en.wikisource.org/?curid=1260558) | 1902 | 15 | 3,209 | 0.14% | 0.65% | 0.23% |
| [2733457](https://en.wikisource.org/?curid=2733457) | 1923 | 15 | 1,642 | 4.31% | 5.48% | 12.00% |
| **All** (95% interval) | | 180 | 49,841 | **2.20%** (0.55% to 3.05%) | **4.27%** (1.31% to 5.76%) | **2.76%** (1.01% to 3.82%) |

- 2040286 and 1399922 are volumes in two dense columns with a narrow gutter. Version 1.5.1 read many of their pages
  straight across: 65% and 62% of characters were wrong or out of order.
- 3748310 is a book of plates, 55 words in 15 pages. Version 1.5.1 took most of its captions, one short line on an
  otherwise empty page, for blank pages (82% wrong).
- 1632397 has poems in blackletter and drawn lettering, which is misread. The converter stopped it for review, and
  4403722 too.
- 2733457 is a play. Its text is read well; a scanner's stamp ("Digitized by ..."), itself misread, stays on every
  page and makes up nearly all its errors.

### What the benchmark changed

On the first 12 works:

| | 1.4.0 | 1.5.0 | 1.5.1 | 1.5.2 |
|---|---|---|---|---|
| Character errors | 0.68% | 0.48% | 0.48% | 0.48% |
| Word errors | 1.89% | 1.70% | 1.73% | 1.73% |
| Pages with a running head or page number left in the text | 162 of 177 | 6 of 177 | 13 of 177 | 13 of 177 |
| Pages labelled with the right printed page number | 28 of 177 | 177 of 177 | 177 of 177 | 177 of 177 |
| The badly read book stopped for review | no | yes | yes | yes |

On the 12 works with the dense columns:

| | 1.5.1 | 1.5.2 |
|---|---|---|
| Character errors | 34.93% | 2.20% |
| Word errors | 40.34% | 4.27% |
| Pages labelled with the right printed page number | 146 of 154 | 146 of 154 |

The six works in between, and the twelve unseen ones, come out the same in both versions.

Version 1.5.3 gives a column's last line back its place: three of the 42 works improve, none gets worse, and character
errors over all of them go from 1.53% to 1.49%. The tables on this page are for 1.5.2.

Version 1.5.1 leaves more running heads in than 1.5.0 on purpose. The rules of 1.5.0 could take a numbered poem's
title or a first line of verse for one and drop it; a head left in is untidy, a line left out is lost.

## Sample

Drawn before any page was converted, with the rules fixed first:

1. Every work in Wikisource's category *Index Validated* on 2026-12-18 (8,258 works), sorted by page id and
   shuffled with Python's `random.Random(20261218)`.
2. In that order, the first 12 works that are English, dated 1800 to 1929, a PDF or DjVu scan of at least 60
   pages, with 15 consecutive pages that are all validated (or marked as having no text), at least 13 of them
   validated.
3. From each, one such run of 15 pages, chosen with the work's page id as the random seed.

The next 6 works, the 12 after those and 12 more make the other three samples. No work was replaced after it was
converted. [`benchmark_draw.py`](../contrib/tools/benchmark_draw.py) repeats the draw from the list of works as it
stood that day. [`benchmark.toml`](../contrib/tools/benchmark.toml),
[`benchmark-unseen.toml`](../contrib/tools/benchmark-unseen.toml),
[`benchmark-unseen-2.toml`](../contrib/tools/benchmark-unseen-2.toml) and
[`benchmark-unseen-3.toml`](../contrib/tools/benchmark-unseen-3.toml) list each page's id and the revision scored
against, so a later edit on Wikisource changes nothing here. The scans and transcriptions are downloaded when the
benchmark runs; none of them is in this repository.

## Method

- Each work's page images (up to 1,920 pixels wide) become a PDF with no text layer, which goes through
  `bin/bookcap add-pdf` and `bin/bookcap run` with default settings. No setting is changed for any work.
- The Markdown is split at its page markers and each page is compared with its own transcription, so text on
  the wrong page counts as missing from one page and extra on the other.
- A page the converter lost would count as wrong in every letter.
- A running head or page number isn't part of a book's text. Whether it was kept or dropped is no reading
  error, so each page is scored against the nearest of four readings (with or without each), and kept ones are
  reported on a line of their own. Choosing the nearest favours the converter slightly.
- A book the converter stops for review is accepted and finished, so that it is scored like the others; the results
  name it.
- A word broken over a page turn is scored with the second page, where the converter puts it.

The scoring was corrected once after the first run: it had counted running heads, and the converter's own notes
at the end of each file, as misread text. The sample and the converter were not changed.

## Reading the numbers

- **The transcriptions have errors too**, and every difference is counted against the converter. On one page the
  volunteers skipped a whole printed line that the converter has (47 of its "errors"); on others they corrected
  a printer's typo that the converter keeps. These were found by looking at the pages with the most
  differences and were left in the counts.
- **The sample is what volunteers chose to proofread on Wikisource**, mostly prose from 1819 to 1928. It is not a
  random sample of scanned books, and says nothing about tables, formulas, journals, photographs of pages, other
  languages or scripts.
- **It measures the text of a scan.** A PDF with a sound text layer keeps that layer, and an EPUB is not read by
  OCR at all.
- **Apple Vision is part of macOS**, so another macOS version can give other numbers, and the converter can't ask
  for the older reading: Vision gives the same revision number (3) on macOS 27.2.1 and 27.3. Measured on macOS 27.3
  on 2026-12-21 with 1.5.5: six works of the main sample are within 0.06 points of the tables' character errors.
  The two works in dense columns get worse: 5.94% and 5.29% of characters wrong instead of 3.00% and 3.65%, and
  2040286 has the right printed page number on 2 of its 15 pages. Some of their rows are read across both columns,
  and the check added in 1.5.4 doesn't stop them.
- "As printed" is a little high where a running head in small capitals was kept: Wikisource stores it in lower case.

## Known problems

- **Two columns can still be read across.** When OCR joins nearly every row of the page over the gutter, as older macOS
  versions do more often, only the blank strip between the columns shows where it is. If that strip is very narrow or
  dirty, or the page has few full lines, it isn't found. OCR can also skip many lines of such a page, which are then
  read again across both columns. Since 1.5.4 the converter checks the finished lines and stops the book at a page
  that looks read across. On hard test scans made for this, it caught 39 of 53 pages in the wrong order and stopped at
  none in the right order. On the benchmark's pages it stops at none. On macOS 27.3 it happens more often (above).
- **A contents page with only three entries can be lost.** It is used when at least three entries have a page
  number, and OCR can miss one: Vision on macOS 27.3 misses some numbers set in a column apart from their titles.
  The book can then end up with no chapters, as a three-chapter Russian test book did.
- **A scan of an open book, two pages to an image, cites one printed page number for both.** Since 1.5.4 such a book
  stops for review when both numbers are read on two or more images. Split the scan into single pages first.
- **Short lists set side by side are read in the wrong order**, as in the cookery book above.
- **Words inside maps and charts** are kept as text, in no useful order.
- A running head is recognised by its neighbours, so one that is very short, misread, or printed on only a few pages
  can stay in the text. So can a scanner's stamp that OCR misreads.
- The check for a badly read book knows English words only, and needs the system's word list (`/usr/share/dict/words`).
- Opening quotation marks are sometimes read as « (187 times in the 42 works).

## Run it

Needs the development setup (`bash scripts/setup.sh --dev`) and a folder outside the repository:

```bash
.venv/bin/python contrib/tools/benchmark.py fetch --out ~/bookcap-benchmark
.venv/bin/python contrib/tools/benchmark.py run --out ~/bookcap-benchmark
```

For the other samples, add `--sample contrib/tools/benchmark-unseen.toml` or `-2.toml`, `-3.toml` and
use another folder for each.

`fetch` sends one request at a time and waits when Wikisource asks it to, so it takes about half an hour; `run`
takes about a minute per work. Both continue where they stopped. `results.json` in that folder has every page.
