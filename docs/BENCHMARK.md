# OCR accuracy benchmark

How often does the converted text differ from the printed page? This benchmark converts scans of public-domain
books with the ordinary command line and compares the Markdown with transcriptions that volunteers on English
Wikisource have proofread twice.

## Results in short

Version 1.6.6, macOS 27.3 (Apple Vision revision 3), 2026-12-23: 42 works, drawn at random, 15 pages of each.

- **1.19% character errors** (95% interval 0.64% to 1.79%) **and 2.67% word errors** (1.57% to 3.71%). Half the works
  have 0.25% of characters wrong or less, and 30 of the 42 are under 1%. The worst has 10.34%.
- **Two works in dense columns make up 28% of the character errors.** The other 40 together: 1.06% and 2.16%.
- **The 12 works the rules were not developed on: 1.58% and 2.81%.**
- **The right printed page number** on 506 of the 546 pages that print one.
- **A running head or page number left in the text** on 119 of the 563 pages that have one.
- **Five more works in dense columns: 4.05% and 7.29%** ([below](#five-more-works-in-dense-columns)). Very small
  type and [magazine pages with pictures set into the columns](#magazine-pages-with-a-box-or-a-picture) are the hard cases.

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
| [1190470](https://en.wikisource.org/?curid=1190470) | 1913 | 15 | 3,769 | 7.76% | 13.50% | 10.32% |
| [4366895](https://en.wikisource.org/?curid=4366895) | 1914 | 15 | 2,728 | 0.13% | 0.70% | 0.45% |
| [1777175](https://en.wikisource.org/?curid=1777175) | 1904 | 15 | 3,707 | 1.73% | 1.89% | 1.88% |
| [3903849](https://en.wikisource.org/?curid=3903849) | 1878 | 15 | 4,081 | 0.21% | 0.81% | 0.45% |
| [950514](https://en.wikisource.org/?curid=950514) | 1916 | 15 | 2,719 | 1.82% | 2.65% | 3.59% |
| [2248486](https://en.wikisource.org/?curid=2248486) | 1819 | 15 | 1,447 | 0.44% | 1.52% | 0.73% |
| [1526114](https://en.wikisource.org/?curid=1526114) | 1920 | 15 | 4,018 | 1.88% | 3.96% | 2.17% |
| [3917386](https://en.wikisource.org/?curid=3917386) | 1851 | 15 | 4,798 | 0.30% | 1.54% | 0.59% |
| [1897733](https://en.wikisource.org/?curid=1897733) | 1888 | 15 | 2,028 | 3.55% | 4.59% | 57.52% |
| [2188010](https://en.wikisource.org/?curid=2188010) | 1908 | 15 | 2,242 | 0.06% | 0.31% | 0.13% |
| [477826](https://en.wikisource.org/?curid=477826) | 1883 | 15 | 3,248 | 0.13% | 0.43% | 1.77% |
| [1537402](https://en.wikisource.org/?curid=1537402) | 1864 | 15 | 4,228 | 0.11% | 0.61% | 0.20% |
| **All** (95% interval) | | 180 | 39,013 | **1.58%** (0.48% to 3.26%) | **2.81%** (1.15% to 5.45%) | **7.76%** (0.97% to 19.30%) |

- 1190470 is a book on the weather. Most of its errors are numbers and words inside its maps, which the
  transcription leaves out. The converter stopped it for review.
- 1897733's high rate as printed comes from two contents pages: the transcription has several thousand full stops
  for the dotted lines that lead to the page numbers, and the converter leaves them out.
- 1526114 is a travel magazine with pictures set into two columns; a few passages come out of order. Its running
  heads, which change from page to page, stay in the text.
- 2188010 prints its page numbers between dashes ("- 109 -"), which the converter doesn't recognise: none of its 12 is
  right and 11 stay in the text. That book and 950514 (3 of 15 right) make up nearly all the missing page numbers here.

## Works the rules were developed on

The first run, of version 1.4.0, was made on these 12 works, and the rules for running heads, page numbers and
badly read books were written with them in view. Their result therefore says less about other books:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [1573815](https://en.wikisource.org/?curid=1573815) | 1918 | 15 | 4,435 | 0.71% | 0.86% | 0.85% |
| [1163603](https://en.wikisource.org/?curid=1163603) | 1920 | 15 | 3,006 | 0.10% | 0.23% | 0.37% |
| [3745881](https://en.wikisource.org/?curid=3745881) | 1830 | 15 | 2,764 | 0.42% | 1.70% | 0.65% |
| [1513081](https://en.wikisource.org/?curid=1513081) | 1896 | 15 | 2,845 | 0.11% | 0.42% | 0.42% |
| [3864737](https://en.wikisource.org/?curid=3864737) | 1905 | 15 | 1,914 | 0.58% | 1.72% | 0.69% |
| [1206043](https://en.wikisource.org/?curid=1206043) | 1909 | 15 | 5,629 | 0.26% | 0.66% | 0.43% |
| [1412267](https://en.wikisource.org/?curid=1412267) | 1906 | 15 | 3,740 | 0.09% | 0.59% | 0.48% |
| [3599545](https://en.wikisource.org/?curid=3599545) | 1849 | 15 | 3,762 | 0.19% | 0.90% | 0.62% |
| [3276794](https://en.wikisource.org/?curid=3276794) | 1922 | 15 | 3,565 | 0.08% | 0.45% | 0.26% |
| [3599560](https://en.wikisource.org/?curid=3599560) | 1857 | 15 | 2,464 | 0.25% | 1.22% | 0.81% |
| [3407910](https://en.wikisource.org/?curid=3407910) | 1915 | 15 | 2,648 | 0.16% | 0.30% | 0.38% |
| [2640024](https://en.wikisource.org/?curid=2640024) | 1860 | 15 | 3,175 | 2.74% | 12.00% | 4.20% |
| **All** (95% interval) | | 180 | 39,947 | **0.48%** (0.19% to 0.95%) | **1.66%** (0.63% to 3.72%) | **0.84%** (0.46% to 1.54%) |

- **One book makes up over half of the word errors.** Work 2640024 is set throughout in an ornamental script type
  that looks like handwriting, and about 1 word in 8 is wrong. The converter stopped it for review.
- 14 of the 177 pages with a running head or page number keep one; all 177 have the right printed number.

Six more works were converted once with version 1.5.0, when its rules were final. Some of 1.5.1's changes were
checked on them, so they are no longer unseen:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [4294509](https://en.wikisource.org/?curid=4294509) | 1922 | 15 | 3,701 | 0.05% | 0.19% | 0.31% |
| [348915](https://en.wikisource.org/?curid=348915) | 1920 | 15 | 2,640 | 10.34% | 14.13% | 11.66% |
| [2192892](https://en.wikisource.org/?curid=2192892) | 1907 | 15 | 2,803 | 0.25% | 0.71% | 0.61% |
| [2408017](https://en.wikisource.org/?curid=2408017) | 1886 | 15 | 3,053 | 0.47% | 1.93% | 0.61% |
| [4390270](https://en.wikisource.org/?curid=4390270) | 1928 | 15 | 3,503 | 0.09% | 0.43% | 0.20% |
| [453677](https://en.wikisource.org/?curid=453677) | 1922 | 15 | 2,675 | 0.06% | 0.49% | 0.14% |
| **All** (95% interval) | | 90 | 18,375 | **1.60%** (0.09% to 4.81%) | **2.65%** (0.39% to 7.02%) | **1.97%** (0.26% to 5.58%) |

- **Work 348915 is a cookery book.** Its words are read nearly all correctly, but short ingredient lists set in two
  or three columns come out in the wrong order, which counts as errors. The other five together: 0.18% of
  characters, 0.72% of words.
- 7 of the 72 pages with a running head or page number keep one; all 72 have the right printed number.

Twelve more were first converted with version 1.5.1. They showed the fault with dense columns that 1.5.2 fixes, so they
too are no longer unseen:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [4364155](https://en.wikisource.org/?curid=4364155) | 1826 | 15 | 2,082 | 0.15% | 1.01% | 0.61% |
| [1848259](https://en.wikisource.org/?curid=1848259) | 1900 | 15 | 3,042 | 0.12% | 0.76% | 0.18% |
| [1632397](https://en.wikisource.org/?curid=1632397) | 1883 | 15 | 1,050 | 6.82% | 10.95% | 6.91% |
| [3748310](https://en.wikisource.org/?curid=3748310) | 1922 | 15 | 55 | 0.71% | 9.09% | 1.34% |
| [3143512](https://en.wikisource.org/?curid=3143512) | 1861 | 15 | 4,297 | 0.10% | 0.33% | 0.30% |
| [2040286](https://en.wikisource.org/?curid=2040286) | 1865 | 15 | 13,259 | 1.59% | 5.18% | 2.12% |
| [1399922](https://en.wikisource.org/?curid=1399922) | 1865 | 15 | 13,034 | 1.92% | 4.81% | 2.17% |
| [1641485](https://en.wikisource.org/?curid=1641485) | 1905 | 15 | 2,895 | 0.14% | 0.52% | 0.23% |
| [4403722](https://en.wikisource.org/?curid=4403722) | 1928 | 15 | 1,404 | 1.21% | 2.35% | 1.42% |
| [4404055](https://en.wikisource.org/?curid=4404055) | 1926 | 15 | 3,879 | 0.30% | 0.82% | 0.44% |
| [1260558](https://en.wikisource.org/?curid=1260558) | 1902 | 15 | 3,224 | 0.25% | 0.68% | 0.33% |
| [2733457](https://en.wikisource.org/?curid=2733457) | 1923 | 15 | 1,642 | 4.05% | 5.24% | 11.76% |
| **All** (95% interval) | | 180 | 49,863 | **1.30%** (0.48% to 1.79%) | **3.37%** (1.14% to 4.49%) | **1.82%** (0.86% to 2.75%) |

- 2040286 and 1399922 are volumes in two dense columns with a narrow gutter. Version 1.5.1 read many of their pages
  straight across: 65% and 62% of characters were wrong or out of order. What is left is mostly single letters misread
  in small, faint type. On macOS 27.3, 2040286 has the right printed page number on only 2 of its 15 pages.
- 3748310 is a book of plates, 55 words in 15 pages. Version 1.5.1 took most of its captions, one short line on an
  otherwise empty page, for blank pages (82% wrong).
- 1632397 has poems in blackletter and drawn lettering, which is misread. The converter stopped it for review, and
  4403722 too.
- 2733457 is a play. Its text is read well; a scanner's stamp ("Digitized by ..."), itself misread, stays on every
  page and makes up nearly all its errors.

### What the benchmark changed

Up to version 1.5.3 this was measured on macOS 27.2.1.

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
errors over all of them go from 1.53% to 1.49%.

Version 1.6.4, measured on macOS 27.3 against 1.6.3, makes two changes. Character errors over the 42 works go from
1.92% to 1.52% and word errors from 3.40% to 2.98%; 13 works improve, and no page of any work gets worse.

- One line read across both columns no longer puts the rest of its page in the wrong order. Two pages with such lines
  had made up a fifth of all character errors.
- The pronoun "I" read as the number 1 is put right where the words around it settle it.

Version 1.6.5 changes only pages in dense columns: the pieces of a printed line are read from left to right, and a box or
a picture set into both columns no longer breaks up their text. Over the 42 works, character errors go from 1.52% to 1.19%
and word errors from 2.98% to 2.67%. 26 pages of the two works in dense columns improve, none gets worse, and the other
40 works come out the same to the letter.

Version 1.6.6 changes magazine pages with pictures ([below](#magazine-pages-with-a-box-or-a-picture)). The text of the
42 works comes out the same as in 1.6.5 to the letter, so their figures stand. In the five more works in dense columns
below, four of 75 pages differ by a few letters and the figures stay the same.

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
- **Apple Vision is part of macOS**, so another macOS version can give other numbers ([below](#macos-2721-and-273)).
- "As printed" is a little high where a running head in small capitals was kept: Wikisource stores it in lower case.

## Five more works in dense columns

The 42 works hold only two set in dense columns, and the rules for columns were corrected on those two. So five more
were picked for version 1.6.4, from the same list of works: dictionaries and magazines by their titles, in the order of
the draw, and of those the ones whose page image shows two columns. None was replaced after it was converted. They are
listed in [`benchmark-columns.toml`](../contrib/tools/benchmark-columns.toml) and are not part of the figures above.

| Wikisource index | Year, kind | Words | Character errors, 1.6.3 | 1.6.4 | 1.6.5 | Word errors, 1.6.3 | 1.6.4 | 1.6.5 |
|---|---|---|---|---|---|---|---|---|
| [1558558](https://en.wikisource.org/?curid=1558558) | 1849, naval dictionary | 20,610 | 7.66% | 7.61% | 3.74% | 10.44% | 10.40% | 6.55% |
| [1060311](https://en.wikisource.org/?curid=1060311) | 1926, magazine | 15,358 | 8.85% | 8.60% | 3.07% | 11.13% | 10.83% | 5.05% |
| [1044774](https://en.wikisource.org/?curid=1044774) | 1926, magazine | 13,294 | 11.42% | 11.41% | 9.77% | 15.27% | 15.27% | 13.62% |
| [683323](https://en.wikisource.org/?curid=683323) | 1892, biographical dictionary | 11,334 | 3.51% | 3.19% | 2.44% | 9.15% | 8.80% | 8.02% |
| [314853](https://en.wikisource.org/?curid=314853) | 1891, biographical dictionary | 13,497 | 4.33% | 3.57% | 1.33% | 7.32% | 6.48% | 4.11% |
| **All** | | 74,093 | 7.31% | 7.05% | **4.05%** | 10.68% | 10.40% | **7.29%** |

- In 1.6.5, 68 of the 75 pages improve and none gets worse. Most of the gain is one fault: OCR gives many printed lines
  in several pieces, and words changed places within a line. About a fifth is the two pages with a box in 1060311. The
  five were looked at while this was corrected, so they are no longer unseen.
- Vision doesn't always read the same picture the same way: a faint piece of a line on one page of 1558558 is found in
  about one try of eight.
- The dictionaries are set in very small, partly worn type, and most of what is left is single letters misread. Some
  footnotes stand in another place than in the transcription.
- In 1060311, two pages have a picture or a box set into both columns, with the text running round it
  ([below](#magazine-pages-with-a-box-or-a-picture)). In 1044774, two pages are advertisements and one is the contents page:
  they make up most of its errors.
- The first build of 1.6.4 stopped 314853 for review, rightly: one line on one page was still read across both columns.
  The two rules behind it were then corrected, which changes that page and no other page of the seven works in columns.
  So that work is no longer unseen.

## Magazine pages with a box or a picture

Magazine pages in two columns were the worst case left in 1.6.4. Two versions have worked on them:

- **1.6.5: a box or a picture set into both columns**, with the text running round it. The columns beside it are read in
  order and the box apart from them. This was written on ten such pages of one magazine issue.
- **1.6.6: a strip of the facing page, and pictures that hide the columns.** This was written on pages of a second
  magazine, which had gained little from 1.6.5. Many of its scans show a thin strip of the facing page at one edge, and
  the cut-off line ends in it were read as text and mixed into the page. That did more harm than the pictures, which
  had been blamed in the notes on 1.6.5. OCR now reads a copy of the page without the strip, and the words that only
  the first reading had are kept. The columns are recognised where a picture fills or narrows one of them, and a
  misread box, a photo's pattern or words inside a picture no longer cut them in two. A caption keeps its last line and
  no longer breaks up a sentence of the text beside it.

Each result is given twice. *All* counts every letter that stands elsewhere than in the transcription. *Place left open*
allows one block of up to five whole paragraphs to stand anywhere on the page: the volunteers put a box before the text,
after it or between two paragraphs, as they saw fit, so its place says nothing about the reading.

| Pages | Characters wrong, all: 1.6.4 | 1.6.5 | 1.6.6 | Place left open: 1.6.4 | 1.6.5 | 1.6.6 |
|---|---|---|---|---|---|---|
| **60 pages, as they came out unseen** | – | 10.5% | 9.5% | – | 7.5% | **6.3%** |
| the same 60 after the two corrections they led to | – | 10.5% | 8.3% | – | 7.5% | 6.0% |
| of these, 20 of the second magazine, 1928 ([4452592](https://en.wikisource.org/?curid=4452592)) | – | 17.2% | 12.5% | – | 12.7% | 9.9% |
| and 40 of a third, 1891 ([3627887](https://en.wikisource.org/?curid=3627887)) | – | 7.4% | 6.4% | – | 5.2% | 4.2% |
| 120 earlier pages of these two; 1.6.6 was corrected on them | – | 10.6% | 7.3% | – | 7.0% | 4.5% |
| 42 more of the second; 1.6.6 was written on them | 15.7% | 14.4% | 8.4% | 9.9% | 8.9% | 3.9% |
| 20 of one magazine, 1926 ([4106732](https://en.wikisource.org/?curid=4106732), [4106733](https://en.wikisource.org/?curid=4106733), [2935647](https://en.wikisource.org/?curid=2935647), [2657151](https://en.wikisource.org/?curid=2657151)) | 49.3% | 25.6% | 24.3% | 33.2% | 6.5% | 4.7% |

- **The first row is the fair test of 1.6.6.** The 60 pages were drawn at random before any was looked at, and converted
  with the rules as they stood. With the place left open, 17 improve, 35 stay the same and eight get worse. Two of the
  eight were clearly worse, and each showed a fault that could be put right: a photo's pattern read as a line across
  both columns, and a first line of a column that wasn't counted as its text. The other six are worse by 2 to 51
  letters, and stay as they are.
- **Three rounds.** Before that, two other draws of 60 pages were converted unseen, in turn, and each led to
  corrections. As they came out, the first went from 7.1% to 6.0% (four pages slightly worse) and the second from 6.8%
  to 4.8% (eight worse, five of them clearly). They are the 120 earlier pages in the table: what they gain now shows
  what the rules were made for, not what to expect elsewhere.
- **Three of the 222 pages are still worse than in 1.6.5** with the place left open, by 47, 51 and 173 letters. With
  the place counted all three are better. On the last one a chart leaves only four full lines in its column, so the
  columns aren't recognised, and the chart's numbers and captions are mixed into the text beside it. No page is worse
  by more than three letters on both counts.
- The columns are recognised on 56 of the 60 pages (36 in 1.6.5). 11 of the 60 still have more than 10% of characters
  wrong, and the converter stops the book at none of them: a magazine's text needs reading against its pages.
- The lists are [`benchmark-boxes.toml`](../contrib/tools/benchmark-boxes.toml) (the 20 and 12 of the 42),
  [`-2.toml`](../contrib/tools/benchmark-boxes-2.toml) (the other 30), [`-3.toml`](../contrib/tools/benchmark-boxes-3.toml)
  and [`-4.toml`](../contrib/tools/benchmark-boxes-4.toml) (the 120), and
  [`-5.toml`](../contrib/tools/benchmark-boxes-5.toml) (the last 60).
- **The strip** is found on 51 of the 222 pages, and on none of the 726 pages of the 42 works, the works in dense
  columns and the first magazine. One of those does show a strip, which is missed.
- On two of the 20 pages the box leaves too few full lines to show where the columns are. They are still read across, and
  the converter stops the book at both.
- **Still wrong:** a framed list across both columns, itself in columns, and lettering inside pictures, which the
  transcription leaves out. On the worst of the last 60 pages 40% of characters are out of place.

## macOS 27.2.1 and 27.3

The same 630 pages were converted on both; their scans were downloaded again for macOS 27.3:

| | macOS 27.2.1, version 1.5.2 | macOS 27.3, version 1.6.3 | macOS 27.3, version 1.6.4 | macOS 27.3, version 1.6.5 |
|---|---|---|---|---|
| Character errors | 1.53% | 1.92% | 1.52% | 1.19% |
| Word errors | 3.01% | 3.40% | 2.98% | 2.67% |
| The two works in dense columns (2040286, 1399922) | 3.32%, 6.52% of words | 5.62%, 8.89% of words | 3.54%, 6.73% of words | 1.75%, 5.00% of words |
| The other 40 works | 1.12%, 2.25% of words | 1.07%, 2.20% of words | 1.06%, 2.16% of words | 1.06%, 2.16% of words |
| Pages with the right printed page number | 514 of 546 | 506 of 546 | 506 of 546 | 506 of 546 |
| Pages with a running head or page number left in | 112 of 563 | 120 of 563 | 119 of 563 | 119 of 563 |

With version 1.6.3 the text recognition of 27.3 gave more errors, all of them in the two works in dense columns: it
joins the lines of both columns more often. Version 1.6.4 makes up for that. The converter can't ask for the older
reading: Vision gives the same revision number (3) on both.

## Known problems

- **Two columns can still be read across.** When OCR joins nearly every row of the page over the gutter, as older macOS
  versions do more often, only the blank strip between the columns shows where it is. If that strip is very narrow or
  dirty, or the page has few full lines, it isn't found. OCR can also skip many lines of such a page, which are then
  read again across both columns. Since 1.5.4 the converter checks the finished lines and stops the book at a page
  that looks read across. On hard test scans made for this, it caught 39 of 53 pages in the wrong order and stopped at
  none in the right order. On the benchmark's pages it stops at none. Since 1.6.4 it also stops at a page where one
  line in the middle of the columns was read across.
- **A contents page with only three entries can be lost.** It is used when at least three entries have a page
  number, and OCR can miss one: Vision on macOS 27.3 misses some numbers set in a column apart from their titles.
  The book can then end up with no chapters, as a three-chapter Russian test book did.
- **A scan of an open book, two pages to an image, cites one printed page number for both.** Since 1.5.4 such a book
  stops for review when both numbers are read on two or more images. Split the scan into single pages first.
- **Short lists set side by side are read in the wrong order**, as in the cookery book above.
- **A picture or a box set into both columns**, with the text running round it, as in magazines: since 1.6.5 the
  columns beside it are read in order and the box apart from them ([below the
  table](#magazine-pages-with-a-box-or-a-picture)). On a page with too few full lines to show where its columns are,
  they are still read across, and the book stops for review. A framed list across the page, or several captions close
  together, can still put lines out of order, mostly without a warning.
- **A strip of the facing page** at the edge of a scan is left out since 1.6.6 where it shows three or more cut-off
  lines (one or two, once the book has three such pages). A strip that touches the page's own text, or is wider than a
  tenth of the page, is not recognised and stays in the text.
- **Words inside maps and charts** are kept as text, in no useful order.
- A running head is recognised by its neighbours, so one that is very short, misread, or printed on only a few pages
  can stay in the text. So can a scanner's stamp that OCR misreads.
- The check for a badly read book knows English words only, and needs the system's word list (`/usr/share/dict/words`).
- Opening quotation marks are sometimes read as « (177 times in the 42 works).

## Run it

Needs the development setup (`bash scripts/setup.sh --dev`) and a folder outside the repository:

```bash
.venv/bin/python contrib/tools/benchmark.py fetch --out ~/bookcap-benchmark
.venv/bin/python contrib/tools/benchmark.py run --out ~/bookcap-benchmark
```

For the other samples, add `--sample contrib/tools/benchmark-unseen.toml` or `-2.toml`, `-3.toml` and
use another folder for each.

For the magazine pages, use `--sample contrib/tools/benchmark-boxes.toml`, or `-2.toml` to `-5.toml`; `--box-anywhere`
leaves out where the box or caption stands in the text.

`fetch` sends one request at a time and waits when Wikisource asks it to, so it takes about half an hour; `run`
takes about a minute per work. Both continue where they stopped. `results.json` in that folder has every page.
