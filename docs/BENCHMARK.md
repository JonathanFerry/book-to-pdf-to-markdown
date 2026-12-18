# OCR accuracy benchmark

How often does the converted text differ from the printed page? This benchmark converts scans of public-domain
books with the ordinary command line and compares the Markdown with transcriptions that volunteers on English
Wikisource have proofread twice.

## Results

Version 1.4.0 (the converter is the same as in 1.3.6), macOS 27.2.1 (Apple Vision revision 3), 2026-12-18:

| Wikisource index | Year | Pages | Words | Character errors | Word errors | Character errors, as printed |
|---|---|---|---|---|---|---|
| [1573815](https://en.wikisource.org/?curid=1573815) | 1918 | 15 | 4,480 | 0.81% | 1.00% | 0.95% |
| [1163603](https://en.wikisource.org/?curid=1163603) | 1920 | 15 | 3,021 | 0.10% | 0.36% | 0.40% |
| [3745881](https://en.wikisource.org/?curid=3745881) | 1830 | 15 | 2,823 | 0.41% | 1.77% | 0.66% |
| [1513081](https://en.wikisource.org/?curid=1513081) | 1896 | 15 | 2,882 | 0.09% | 0.35% | 0.38% |
| [3864737](https://en.wikisource.org/?curid=3864737) | 1905 | 15 | 1,960 | 0.60% | 1.73% | 0.72% |
| [1206043](https://en.wikisource.org/?curid=1206043) | 1909 | 15 | 5,711 | 0.44% | 0.89% | 0.61% |
| [1412267](https://en.wikisource.org/?curid=1412267) | 1906 | 15 | 3,825 | 0.04% | 0.39% | 0.41% |
| [3599545](https://en.wikisource.org/?curid=3599545) | 1849 | 15 | 3,780 | 0.26% | 1.11% | 0.72% |
| [3276794](https://en.wikisource.org/?curid=3276794) | 1922 | 15 | 3,605 | 0.10% | 0.50% | 0.28% |
| [3599560](https://en.wikisource.org/?curid=3599560) | 1857 | 15 | 2,509 | 0.30% | 1.39% | 2.51% |
| [3407910](https://en.wikisource.org/?curid=3407910) | 1915 | 15 | 2,702 | 2.03% | 1.70% | 2.26% |
| [2640024](https://en.wikisource.org/?curid=2640024) | 1860 | 15 | 3,250 | 3.16% | 12.62% | 4.69% |
| **All** (95% interval) | | 180 | 40,548 | **0.68%** (0.27% to 1.25%) | **1.89%** (0.77% to 4.02%) | **1.15%** (0.62% to 1.99%) |

Median page: 0.17% character errors.

Running heads and page numbers left in the text: 162 of the 177 pages that have them.

- 53 of the 180 pages have no character error, and 130 have fewer than 1 in 200.
- **One book makes up over half of the word errors** (and over a third of the character errors). Work 2640024 is set throughout in an ornamental script type that looks
  like handwriting, and about 1 word in 8 is wrong. It was drawn like the others, so it stays in. The other 11 works
  together: 0.46% of characters, 0.96% of words, 0.83% as printed.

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
- A word broken over a page turn is scored with the second page, where the converter puts it.

The scoring was corrected once after the first run: it had counted running heads, and the converter's own notes
at the end of each file, as misread text. The sample and the converter were not changed.

## Reading the numbers

- **The transcriptions have errors too**, and every difference is counted against the converter. On one page the
  volunteers skipped a whole printed line that the converter has (47 of its "errors"); on others they corrected
  a printer's typo that the converter keeps. These were found by looking at the pages with the most
  differences and were left in the counts.
- **Scanner stamps count as errors.** 16 pages carry "Digitized by ..." across the foot, which the converter reads.
- **The sample is prose**: novels, essays, history and travel from 1830 to 1922. It says nothing about tables,
  formulas, multi-column journals, photographs of pages, other languages or scripts.
- **It measures the text of a scan.** A PDF with a sound text layer keeps that layer, and an EPUB is not read by
  OCR at all.
- Apple Vision is part of macOS, so another macOS version can give slightly different numbers.

- "As printed" is a little high where a running head in small capitals was kept: Wikisource stores it in lower case.

## Problems it found

- **Running heads and page numbers often stay in the text of a scanned book** (162 of 177 pages), although the
  Markdown's introduction says they were dropped, and the printed page number is then often missed (found on
  30 of 180 pages). The converter recognises a running head by the page's edge or by a wide gap under it, and in
  these books the head stands lower and closer to the text.
- **A badly read book isn't flagged.** Apple Vision reported a confidence near 1.0 for the script-type pages, so
  that book ended at `PDF_READY` with no warning about its text. Look at a page or two of a book in unusual type.
- **Opening quotation marks read as «** in one work, 27 times.

## Run it

Needs the development setup (`bash scripts/setup.sh --dev`) and a folder outside the repository:

```bash
.venv/bin/python contrib/tools/benchmark.py fetch --out ~/bookcap-benchmark
.venv/bin/python contrib/tools/benchmark.py run --out ~/bookcap-benchmark
```

`fetch` sends one request at a time and waits when Wikisource asks it to, so it takes about half an hour; `run`
takes about a minute per work. Both continue where they stopped. `results.json` in that folder has every page.
