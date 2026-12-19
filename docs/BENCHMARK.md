# OCR accuracy benchmark

How often does the converted text differ from the printed page? This benchmark converts scans of public-domain
books with the ordinary command line and compares the Markdown with transcriptions that volunteers on English
Wikisource have proofread twice.

## Results in short

Version 1.5.1, macOS 27.2.1 (Apple Vision revision 3), 2026-12-19: 30 works, drawn at random, 15 pages of each.

- **28 of the 30 works: 0.92% character errors, 2.02% word errors.** Half the works have 0.27% or less, and 22 of
  the 30 are under 1%.
- **The other 2 works fail: 63% and 75%.** They are volumes set in two dense columns with a narrow gutter. The
  letters are read, but many pages are read straight across both columns, so the text is in the wrong order.
  This is not fixed. Leaving these two out was decided after seeing the results, so the figure for all 30 is
  given too: **16.70% of characters, 19.70% of words.**
- **The right printed page number** on 395 of the 403 pages that print one; the other 8 are in one of those two works.
- **A running head or page number left in the text** on 69 of 403 pages.

What the three rates count:

- **Character errors:** letters and digits that must be inserted, deleted or changed to turn one text into the
  other, per letter of the transcription. Case, punctuation, line breaks and spacing don't count.
- **Word errors:** the same for whole words. One wrong letter makes a wrong word; a missing space makes two.
- **Character errors, as printed:** every character but spaces, so capitals, accents and punctuation count.
  Straight and curly quotes are equal, and so are the kinds of dash.

The 95% intervals resample whole books, because the pages of one book share its type and its scan. With so few
books, and one or two much worse than the rest, they are a rough guide and tend to be too narrow.

## Works the converter had not seen

These 12 works were converted for the first time once the rules of 1.5.1 were final, and nothing was changed
afterwards. They are the fairest test here:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [4364155](https://en.wikisource.org/?curid=4364155) | 1826 | 15 | 2,085 | 0.29% | 1.34% | 0.76% |
| [1848259](https://en.wikisource.org/?curid=1848259) | 1900 | 15 | 3,042 | 0.34% | 1.02% | 0.47% |
| [1632397](https://en.wikisource.org/?curid=1632397) | 1883 | 15 | 1,050 | 8.20% | 12.38% | 8.43% |
| [3748310](https://en.wikisource.org/?curid=3748310) | 1922 | 15 | 55 | 81.56% | 85.45% | 81.27% |
| [3143512](https://en.wikisource.org/?curid=3143512) | 1861 | 15 | 4,288 | 0.20% | 0.82% | 0.39% |
| [2040286](https://en.wikisource.org/?curid=2040286) | 1865 | 15 | 13,268 | 65.00% | 77.17% | 66.49% |
| [1399922](https://en.wikisource.org/?curid=1399922) | 1865 | 15 | 13,054 | 61.58% | 72.21% | 62.78% |
| [1641485](https://en.wikisource.org/?curid=1641485) | 1905 | 15 | 2,895 | 0.12% | 0.45% | 0.20% |
| [4403722](https://en.wikisource.org/?curid=4403722) | 1928 | 15 | 1,403 | 1.55% | 2.71% | 1.72% |
| [4404055](https://en.wikisource.org/?curid=4404055) | 1926 | 15 | 3,879 | 0.10% | 0.52% | 0.44% |
| [1260558](https://en.wikisource.org/?curid=1260558) | 1902 | 15 | 3,209 | 0.14% | 0.65% | 0.23% |
| [2733457](https://en.wikisource.org/?curid=2733457) | 1923 | 15 | 1,642 | 4.31% | 5.48% | 12.00% |
| **All** (95% interval) | | 180 | 49,870 | **34.93%** (0.72% to 51.49%) | **40.34%** (1.44% to 59.90%) | **35.84%** (1.21% to 52.61%) |

- 2040286 and 1399922 are the two-column works. The other ten together: 1.10% of characters, 1.92% of words.
- 3748310 is a book of plates, 55 words in 15 pages. Its captions, one short line on an otherwise empty page, were
  mostly not found, and the pages are marked blank.
- 1632397 has poems in blackletter and drawn lettering, which is misread. The converter stopped it for review, and
  4403722 too.
- 2733457 is a play. Its text is read well; a scanner's stamp ("Digitized by ..."), itself misread, stays on every
  page and makes up nearly all its errors.
- Of the 154 pages with a running head or page number, 49 keep one.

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

### What the benchmark changed

On the 12 works above:

| | 1.4.0 | 1.5.0 | 1.5.1 |
|---|---|---|---|
| Character errors | 0.68% | 0.48% | 0.48% |
| Word errors | 1.89% | 1.70% | 1.73% |
| Pages with a running head or page number left in the text | 162 of 177 | 6 of 177 | 13 of 177 |
| Pages labelled with the right printed page number | 28 of 177 | 177 of 177 | 177 of 177 |
| The badly read book stopped for review | no | yes | yes |

The letters are read as before: the lower rates come from running heads and scanner stamps that no longer count as
extra text. Version 1.5.1 leaves more running heads in on purpose. The rules of 1.5.0 could take a numbered poem's
title or a first line of verse for one and drop it; a head left in is untidy, a line left out is lost.

## Sample

Drawn before any page was converted, with the rules fixed first:

1. Every work in Wikisource's category *Index Validated* on 2026-12-18 (8,258 works), sorted by page id and
   shuffled with Python's `random.Random(20261218)`.
2. In that order, the first 12 works that are English, dated 1800 to 1929, a PDF or DjVu scan of at least 60
   pages, with 15 consecutive pages that are all validated (or marked as having no text), at least 13 of them
   validated.
3. From each, one such run of 15 pages, chosen with the work's page id as the random seed.

The next 6 works, and the 12 after those, make the second and third samples. No work was replaced after it was
converted. [`benchmark_draw.py`](../contrib/tools/benchmark_draw.py) repeats the draw from the list of works as it
stood that day. [`benchmark.toml`](../contrib/tools/benchmark.toml),
[`benchmark-unseen.toml`](../contrib/tools/benchmark-unseen.toml) and
[`benchmark-unseen-2.toml`](../contrib/tools/benchmark-unseen-2.toml) list each page's id and the revision scored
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
- **The sample is what volunteers chose to proofread on Wikisource**, mostly prose from 1826 to 1928. It is not a
  random sample of scanned books, and says nothing about tables, formulas, journals, photographs of pages, other
  languages or scripts.
- **It measures the text of a scan.** A PDF with a sound text layer keeps that layer, and an EPUB is not read by
  OCR at all.
- Apple Vision is part of macOS, so another macOS version can give slightly different numbers.
- "As printed" is a little high where a running head in small capitals was kept: Wikisource stores it in lower case.

## Known problems

- **Two dense columns with a narrow gutter are often read across.** Vision joins some lines over the gutter, and the
  page is then taken for a single column. The converter gives no warning. Pages with a clear gutter are read column by column.
- **Short lists set side by side are read in the wrong order**, as in the cookery book above.
- **One short line on an otherwise empty page can be missed**, and the page marked blank.
- A running head is recognised by its neighbours, so one that is very short, misread, or printed on only a few pages
  can stay in the text. So can a scanner's stamp that OCR misreads.
- The check for a badly read book knows English words only, and needs the system's word list (`/usr/share/dict/words`).
- Opening quotation marks are sometimes read as « (133 times in the 30 works, mostly in five of them).

## Run it

Needs the development setup (`bash scripts/setup.sh --dev`) and a folder outside the repository:

```bash
.venv/bin/python contrib/tools/benchmark.py fetch --out ~/bookcap-benchmark
.venv/bin/python contrib/tools/benchmark.py run --out ~/bookcap-benchmark
```

For the other samples, add `--sample contrib/tools/benchmark-unseen.toml` or `benchmark-unseen-2.toml` and use
another folder.

`fetch` sends one request at a time and waits when Wikisource asks it to, so it takes about half an hour; `run`
takes about a minute per work. Both continue where they stopped. `results.json` in that folder has every page.
