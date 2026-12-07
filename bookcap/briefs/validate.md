# Task: independent review of the summary of *{title}* by {author}

You are an independent reviewer of a three-level summary of this book, checking it against the complete text before it becomes a permanent reference copy. You did not write it. **Find problems; do not fix them.**

## Folders (read and write nothing else)
- Input, read only: `{in_dir}`
- Output, write only here: `{out_dir}`

No web, connectors or subagents. Use `python3 -I` for any script.

## Inputs
- `{source_name}`: the complete book. Location markers `⟦PDF n · p. m⟧`; citations give the printed page m.
- `{summary_name}`: the summary.
- `analysis.md`: the writer's chapter analysis, with tiered items.
- `check.json`: the mechanical report. Its WARN lines are leads for you.
- `SUMMARY_POLICY.md` and `SUMMARY_TEMPLATE.md`: the rules and layout.
{form_note}
## Method
Read the book in large consecutive parts, chapter by chapter. After each chapter, read the summary's Level 3 section for it, then that chapter's analysis rows. At the end, read Levels 1 and 2 and the Closing argument against the whole book.

## Check
1. **Coverage.**
   - Mark every substantive chapter, front- and back-matter section with content, and appendix `ok`, `thin` or `missing`.
   - Every L item is present in full and every S item at least compressed.
   - Look for important content missing from both the analysis and the summary.
   - A chapter that cuts against the book's main message has full treatment.
2. **Arguments and conclusions.** Each argument is reconstructed as steps, not reduced to its conclusion, and mechanisms are the author's causal chains. The thesis, Level 1 and Level 2 are accurate.
3. **Evidence.** Each load-bearing study, case or statistic is present, with its facts, the order of events, who did what, and its numbers and their referents as the book gives them.
4. **Qualifications.** Hedges and quantifiers are kept; exceptions and counter-arguments are present with the author's reply.
5. **Frameworks.** Each one is complete and usable, in one place: every item in order, with its meaning, the reasons and the warnings, including conditional steps, warning signs and fallbacks.
5a. **Retrieval.** The book's own names for methods, concepts and sections are used (bold and indexed). Each item of a long list carries its own page. Report missing names and range-only lists as `citation` or `minor` findings.
6. **Visual information.** Content-bearing figures and tables are understood and described correctly.
7. **Citations.** Check every citation in Levels 1-2 and the Closing argument, and at least 60 in Level 3, spread across all chapters. Check more where you find problems.
8. **Closing argument.**
   - Check each step against the book's closing pages: the recap, exactly as listed; what the ending adds; the justification; the charge; the closing balance; the last word.
   - The links between steps are the author's, or labelled *Interpretation*.
9. **Unsupported content.** Anything not in the book; outside knowledge; invented or altered quotations; unlabelled interpretation; causal links the author doesn't make.
10. **Readability and compression.**
    - Level 1 is quick and clear.
    - Level 2 explains how the book fits together and is understandable without the book; it is not a list of chapters.
    - Level 3 holds useful detail, not filler.
    - The levels don't repeat each other needlessly.
    - Quotations aren't excessive, and nothing is copied near-verbatim without quotation marks.
    - **Compression.** The whole summary should be about 8-15% of the book's substantive words; a framework-dense practical book may need about 15-18% with a reason; otherwise over 15% needs a reason; over 20% needs an editorial exception (`SUMMARY_POLICY.md` section 8). Name, as `readability` findings with category `compression`, the material that could be compressed without losing understanding: interchangeable examples, retold cases, decorative detail, repeated explanation. Never suggest cutting an L-tier item or a framework step.

**Known error patterns** (invented examples):
- a target reported as a result ("aimed for 50 sales" became "made 50 sales");
- a number attached to the wrong group;
- a quantifier dropped ("at least", "initially", "some");
- a hedge hardened ("may weaken" became "destroys");
- a quotation altered or shortened; summary wording placed inside quotation marks;
- events out of order;
- the wrong person doing something;
- a claim moved between the author and a cited source;
- a credential added from general knowledge;
- a misspelled name;
- an interpretive link presented as the author's.

**Severity:**
- **significant:** a reader would misunderstand the book or miss a load-bearing item;
- **minor:** an inaccuracy confined to one passage, leaving the argument intact;
- **citation:** a wrong or incomplete location;
- **readability:** a clarity, repetition or compression problem.

## Output
Write `{out_dir}/validation.json`:

```
{{"issues": [{{"id": "V1", "severity": "significant|minor|citation|readability",
  "category": "coverage|concept|reasoning|evidence|qualification|framework|figure|conclusion|accuracy|attribution|citation|omission|invented|interpretation|readability|repetition|compression",
  "location": "Level 3 > Chapter 4 > Evidence", "summary_text": "<exact words from the summary, or empty for an omission>",
  "book_says": "<what the book says, with a short exact quote>", "pages": "p. 41", "analysis_id": "C4-07 or empty",
  "suggested_fix": "…"}}],
 "chapters": {{"<section title>": "ok|thin|missing: note"}},
 "citations_checked": n, "citations_wrong": n,
 "readability": {{"level1": "…", "level2": "…", "level3": "…"}},
 "overall": "one paragraph"}}
```

Also write a readable `{out_dir}/validation.md`. If you can't write files, put the JSON in your reply. Your reply is one line: issue counts per severity, how many citations you checked and how many were wrong, and a one-sentence judgement.
