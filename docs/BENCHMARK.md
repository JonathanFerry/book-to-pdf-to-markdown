# OCR accuracy benchmark

How often does the converted text differ from the printed page? This benchmark converts scans of public-domain
books with the ordinary command line and compares the Markdown with transcriptions that volunteers on English
Wikisource have proofread twice.

## Results

Version 1.5.0, macOS 27.2.1 (Apple Vision revision 3), 2026-12-18:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [1573815](https://en.wikisource.org/?curid=1573815) | 1918 | 15 | 4,435 | 0.72% | 0.86% | 0.86% |
| [1163603](https://en.wikisource.org/?curid=1163603) | 1920 | 15 | 3,006 | 0.10% | 0.37% | 0.40% |
| [3745881](https://en.wikisource.org/?curid=3745881) | 1830 | 15 | 2,764 | 0.41% | 1.77% | 0.64% |
| [1513081](https://en.wikisource.org/?curid=1513081) | 1896 | 15 | 2,845 | 0.08% | 0.32% | 0.38% |
| [3864737](https://en.wikisource.org/?curid=3864737) | 1905 | 15 | 1,914 | 0.58% | 1.72% | 0.69% |
| [1206043](https://en.wikisource.org/?curid=1206043) | 1909 | 15 | 5,629 | 0.24% | 0.66% | 0.41% |
| [1412267](https://en.wikisource.org/?curid=1412267) | 1906 | 15 | 3,718 | 0.02% | 0.32% | 0.40% |
| [3599545](https://en.wikisource.org/?curid=3599545) | 1849 | 15 | 3,758 | 0.20% | 0.98% | 0.66% |
| [3276794](https://en.wikisource.org/?curid=3276794) | 1922 | 15 | 3,565 | 0.08% | 0.48% | 0.26% |
| [3599560](https://en.wikisource.org/?curid=3599560) | 1857 | 15 | 2,464 | 0.24% | 1.30% | 0.87% |
| [3407910](https://en.wikisource.org/?curid=3407910) | 1915 | 15 | 2,636 | 0.13% | 0.27% | 0.39% |
| [2640024](https://en.wikisource.org/?curid=2640024) | 1860 | 15 | 3,175 | 2.79% | 12.50% | 4.33% |
| **All** (95% interval) | | 180 | 39,909 | **0.48%** (0.17% to 0.96%) | **1.70%** (0.62% to 3.83%) | **0.85%** (0.45% to 1.58%) |

Median page: 0.10% character errors.

Running heads and page numbers left in the text: 6 of the 177 pages that have them.

Stopped for review before they were finished: 2640024.

- 73 of the 180 pages have no character error, and 149 have fewer than 1 in 200.
- **One book makes up over half of the word errors** (and half of the character errors). Work 2640024 is set
  throughout in an ornamental script type that looks like handwriting, and about 1 word in 8 is wrong. It was
  drawn like the others, so it stays in. The other 11 works together: 0.26% of characters, 0.77% of words, 0.54% as
  printed.

### What the benchmark changed

The first run, of version 1.4.0, found two faults, which 1.5.0 fixes:

| | 1.4.0 | 1.5.0 |
|---|---|---|
| Character errors | 0.68% | 0.48% |
| Word errors | 1.89% | 1.70% |
| Pages with a running head or page number left in the text | 162 of 177 | 6 of 177 |
| Pages labelled with the right printed page number | 28 of 177 | 177 of 177 |
| The badly read book stopped for review | no | yes |

The letters are read as before: the lower rates come from running heads and scanner stamps ("Digitized by ...")
that no longer count as extra text.

### Books the fixes had not seen

The fixes were written with the 12 books above in view, so their result on those books says little about others.
The next six works of the same draw ([`benchmark-unseen.toml`](../contrib/tools/benchmark-unseen.toml)) were
therefore converted once the rules were final, and nothing was changed afterwards:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [4294509](https://en.wikisource.org/?curid=4294509) | 1922 | 15 | 3,701 | 0.05% | 0.19% | 0.26% |
| [348915](https://en.wikisource.org/?curid=348915) | 1920 | 15 | 2,640 | 10.78% | 14.51% | 12.13% |
| [2192892](https://en.wikisource.org/?curid=2192892) | 1907 | 15 | 2,782 | 0.26% | 0.83% | 0.59% |
| [2408017](https://en.wikisource.org/?curid=2408017) | 1886 | 15 | 3,053 | 0.45% | 1.70% | 0.58% |
| [4390270](https://en.wikisource.org/?curid=4390270) | 1928 | 15 | 3,504 | 0.11% | 0.43% | 0.22% |
| [453677](https://en.wikisource.org/?curid=453677) | 1922 | 15 | 2,673 | 0.21% | 0.97% | 0.32% |
| **All** (95% interval) | | 90 | 18,353 | **1.68%** (0.13% to 5.02%) | **2.76%** (0.49% to 7.19%) | **2.05%** (0.29% to 5.80%) |

- **The fixes hold:** 3 of the 72 pages that have a running head or page number keep one, and all 72 are labelled with
  the right printed number.
- **The cookery book shows a fault that is not fixed.** Its words are read nearly all correctly, but short
  ingredient lists set in two or three columns come out in the wrong order, which counts as errors. The other five
  works together: 0.21% of characters, 0.78% of words.

What the three rates count:

- **Character errors:** letters and digits that must be inserted, deleted or changed to turn one text into the
  other, per letter of the transcription. Case, punctuation, line breaks and spacing don't count.
- **Word errors:** the same for whole words. One wrong letter makes a wrong word; a missing space makes two.
- **Character errors, as printed:** every character but spaces, so capitals, accents and punctuation count.
  Straight and curly quotes are equal, and so are the kinds of dash.

The 95% interval resamples whole books, because the pages of one book share its type and its scan.

## Sample

Drawn before any page was converted, with the rules fixed first:

1. Every work in Wikisource's category *Index Validated* on 2026-12-18 (8,258 works), sorted by page id and
   shuffled with Python's `random.Random(20261218)`.
2. In that order, the first 12 works that are English, dated 1800 to 1929, a PDF or DjVu scan of at least 60
   pages, with 15 consecutive pages that are all validated (or marked as having no text), at least 13 of them
   validated.
3. From each, one such run of 15 pages, chosen with the work's page id as the random seed.

No work was replaced after it was converted. [`contrib/tools/benchmark.toml`](../contrib/tools/benchmark.toml)
lists each page's id and the revision scored against, so a later edit on Wikisource changes nothing here. The
scans and transcriptions are downloaded when the benchmark runs; none of them is in this repository.

## Method

- Each work's page images (up to 1,920 pixels wide) become a PDF with no text layer, which goes through
  `bin/bookcap add-pdf` and `bin/bookcap run` with default settings. Nothing is tuned to the sample.
- The Markdown is split at its page markers and each page is compared with its own transcription, so text on
  the wrong page counts as missing from one page and extra on the other.
- A page the converter lost would count as wrong in every letter.
- A running head or page number isn't part of a book's text. Whether it was kept or dropped is no reading
  error, so each page is scored against the nearer reading, and kept ones are reported on a line of their own.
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
- **The sample is prose**: novels, essays, history and travel from 1830 to 1922. It says nothing about tables,
  formulas, multi-column journals, photographs of pages, other languages or scripts.
- **It measures the text of a scan.** A PDF with a sound text layer keeps that layer, and an EPUB is not read by
  OCR at all.
- Apple Vision is part of macOS, so another macOS version can give slightly different numbers.

- "As printed" is a little high where a running head in small capitals was kept: Wikisource stores it in lower case.

## Known problems

- **Short lists set side by side are read in the wrong order**, as in the cookery book above. Whole pages in two
  columns are handled; a few lines of columns within a page are not.
- A running head is recognised by its neighbours, so a page whose head is misread, or a title printed on only one
  or two pages, can still keep it.
- The check for a badly read book knows English words only, and needs the system's word list (`/usr/share/dict/words`).
- Opening quotation marks read as « in one work, 27 times.

## Run it

Needs the development setup (`bash scripts/setup.sh --dev`) and a folder outside the repository:

```bash
.venv/bin/python contrib/tools/benchmark.py fetch --out ~/bookcap-benchmark
.venv/bin/python contrib/tools/benchmark.py run --out ~/bookcap-benchmark
```

For the six unseen works, add `--sample contrib/tools/benchmark-unseen.toml` and use another folder.

`fetch` sends one request at a time and waits when Wikisource asks it to, so it takes about half an hour; `run`
takes about a minute per work. Both continue where they stopped. `results.json` in that folder has every page.
