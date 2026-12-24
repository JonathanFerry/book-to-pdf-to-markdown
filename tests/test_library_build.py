"""contrib/library/build_library.py on an invented workspace: unfinished books are skipped and reported, the
previous build stays in place until a new one completes, and EPUB books get library text. Every input is
generated here; the Book List and highlight notes are stubbed (they need openpyxl and a private export)."""

import contextlib
import importlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent

WORDS = [
    "the",
    "glass",
    "orchard",
    "keeps",
    "its",
    "lanterns",
    "lit",
    "through",
    "the",
    "long",
    "winter",
    "evenings",
    "by",
    "the",
    "river",
]


def sentence(k: int) -> str:
    return " ".join(WORDS[(k + i) % len(WORDS)] for i in range(12)).capitalize() + f" (marker {k})."


def record(books: Path, rec: str, state: str, source: dict, **files) -> Path:
    d = books / rec
    (d / "output").mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"state": state, "source": source, "artifacts": {}}))
    for name, data in files.items():
        (d / name.replace("__", "/")).write_text(data if isinstance(data, str) else json.dumps(data))
    return d


def epub_markdown(paged: bool) -> str:
    conv = "`⟦p. n⟧` marks where printed page n" if paged else "`⟦¶ c.n⟧` starts paragraph n"
    out = ['---\ntitle: "The Glass Orchard"\nsource_type: epub\n---', "# The Glass Orchard by A. Author"]
    out.append(f"*Conventions of this machine draft: {conv}; `##` lines are the book's own h1–h3 headings.*")
    for c in range(1, 4):
        out.append(f"## Chapter {c}")
        if paged:
            out.append(f"⟦p. {9 + c}⟧ {sentence(c)}")
            out.append(f"{sentence(c + 10)} ⟦p. {12 + c}⟧ {sentence(c + 20)}")  # a page starts mid-paragraph
        else:
            out += [f"⟦¶ {c}.1⟧ {sentence(c)}", f"⟦¶ {c}.2⟧ {sentence(c + 10)}"]
    out.append("## Transcription notes\n\n- Source: preserved EPUB.")
    return "\n\n".join(out) + "\n"


class LibraryBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        self.books = self.ws / "books"
        self.books.mkdir()
        (self.ws / "library.toml").write_text(f'cache = "{self.ws}/cache"\nowner = "Tester"\n', encoding="utf-8")
        os.environ["BOOKCAP_HOME"] = str(self.ws)
        sys.path.insert(0, str(REPO / "contrib" / "library"))
        for m in ("settings", "build_library"):
            sys.modules.pop(m, None)
        self.bl = importlib.import_module("build_library")
        self.text_dir = self.ws / "cache" / "build" / "Drive" / "Text"

    def tearDown(self):
        os.environ.pop("BOOKCAP_HOME", None)
        for m in ("settings", "build_library"):
            sys.modules.pop(m, None)
        self.tmp.cleanup()

    def pdf_book(self, rec="glass-orchard-0000aaaa", state="PDF_READY"):
        pages = {"pages": [{"index": i, "page_text": sentence(i), "print_label": str(i)} for i in range(1, 4)]}
        structure = {"divisions": [{"title": "Chapter 1", "kind": "chapter", "pdf_page": 1}]}
        src = {"type": "pdf", "title": "The Glass Orchard", "author": "A. Author"}
        return record(self.books, rec, state, src, **{"pages.json": pages, "output__structure.json": structure})

    def build(self):
        err = io.StringIO()
        with (
            mock.patch.object(self.bl, "have_read", return_value=[]),
            mock.patch.object(self.bl, "notes_by_file", return_value={}),
            contextlib.redirect_stderr(err),
        ):
            self.bl.main()
        return err.getvalue()

    def test_unfinished_book_is_skipped_and_the_rest_built(self):
        self.pdf_book()
        record(self.books, "lantern-river-0000bbbb", "FAILED", {"type": "pdf", "title": "Lantern River"})
        out = self.build()
        self.assertIn("SKIPPED lantern-river: not finished (state FAILED)", out)
        self.assertIn("1 books, 1 Text files, 0 highlights, 1 skipped", out)
        self.assertEqual([p.name for p in self.text_dir.iterdir()], ["The Glass Orchard - A. Author.md"])

    def test_reviewed_book_is_built_and_keeps_its_id(self):
        self.pdf_book(state="NEEDS_REVIEW")
        self.assertIn("SKIPPED", self.build())
        ok = {"glass-orchard-0000aaaa": "pages checked against the PDF"}
        with mock.patch.object(self.bl.S, "REVIEW_OK", ok):
            self.assertIn("1 books, 1 Text files, 0 highlights, 0 skipped", self.build())
            self.assertIn(
                "**Book id:** `glass-orchard`", (self.text_dir / "The Glass Orchard - A. Author.md").read_text()
            )
            self.pdf_book(rec="lantern-river-0000bbbb", state="FAILED")
            self.bl.S.REVIEW_OK["lantern-river-0000bbbb"] = "only a review can be settled"
            self.assertIn("SKIPPED lantern-river", self.build())

    def test_book_with_missing_output_is_skipped(self):
        d = self.pdf_book()
        (d / "output" / "structure.json").unlink()
        out = self.build()
        self.assertIn("SKIPPED glass-orchard: its bookcap output could not be read (FileNotFoundError", out)
        self.assertIn("0 books, 0 Text files, 0 highlights, 1 skipped", out)

    def test_previous_build_kept_until_the_new_one_completes(self):
        self.pdf_book()
        self.build()
        before = {p.name: p.read_text() for p in self.text_dir.iterdir()}
        record(self.books, "lantern-river-0000bbbb", "PDF_READY", {"type": "pdf", "title": "Lantern River"})
        first = self.bl.load_pages("glass-orchard-0000aaaa")
        stopped = mock.patch.object(self.bl, "load_pages", side_effect=[first, RuntimeError("stopped")])
        with stopped, self.assertRaises(RuntimeError):
            self.build()  # stops at the second book, after the first one's new file was written
        self.assertEqual({p.name: p.read_text() for p in self.text_dir.iterdir()}, before)
        self.assertIn("1 skipped", self.build())  # the next run completes (Lantern River has no pages.json)
        self.assertEqual({p.name: p.read_text() for p in self.text_dir.iterdir()}, before)

    def scan_book(self, rec="glass-orchard-0000aaaa", pdf=None):
        """A finished PDF-route book with no reader text, so its text comes from its PDF (pdftotext)."""
        pages = {"pages": [{"index": i} for i in range(1, 4)]}
        structure = {"divisions": [{"title": "Chapter 1", "kind": "chapter", "pdf_page": 1}]}
        src = {"type": "pdf", "title": "The Glass Orchard", "author": "A. Author"}
        d = record(self.books, rec, "PDF_READY", src, **{"pages.json": pages, "output__structure.json": structure})
        if pdf:
            from tests.test_ocr_pdf import make_text_pdf

            make_text_pdf(d / "output" / "The Glass Orchard by A. Author.pdf", [sentence(i) for i in range(1, 4)])
        return d

    def two_column_book(self, mode="searchable-from-images", columns=2):
        """One page: a heading, then two columns whose lines stand side by side, written one column at a time."""
        import pikepdf

        rec = "glass-orchard-0000aaaa"
        d = self.scan_book(rec)
        (d / "pages.json").write_text(json.dumps({"pages": [{"index": 1}]}))
        man = json.loads((d / "manifest.json").read_text()) | {"stages": {"pdf": {"mode": mode}}}
        (d / "manifest.json").write_text(json.dumps(man))
        (d / "output" / "analysis.json").write_text(json.dumps({"pages": [{"page": 1, "columns": columns}]}))
        runs = [("Lanterns & Rivers", 60, 740, 18)]
        runs += [(f"left{k} glass orchard keeps its lanterns", 60, 700 - 14 * k, 10) for k in range(20)]
        runs += [(f"right{k} winter evenings by the river", 262, 700 - 14 * k, 10) for k in range(19)]
        runs += [("Evening lanterns were lit again.", 262, 400, 10)]
        ops = "\n".join(f"BT /F1 {size} Tf {x} {y} Td ({t}) Tj ET" for t, x, y, size in runs)
        pdf = pikepdf.new()
        font = pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica)
        page = pdf.add_blank_page(page_size=(612, 792))
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=pdf.make_indirect(font)))
        page.Contents = pikepdf.Stream(pdf, ops.encode())
        pdf.save(d / "output" / "The Glass Orchard by A. Author.pdf")
        return rec

    def test_columns_are_read_in_the_order_of_the_converters_pdf(self):
        pages, _ = self.bl.load_pages(self.two_column_book())
        first = [w for w in pages[0]["text"].split() if re.match(r"(left|right)\d", w)]
        self.assertEqual(first, [f"left{k}" for k in range(20)] + [f"right{k}" for k in range(19)])
        # the heading, the text (a sentence that runs from one column into the next is not broken) and a paragraph
        self.assertEqual(pages[0]["paras"][0], "Lanterns & Rivers")
        self.assertEqual(len(pages[0]["paras"]), 3)
        self.assertEqual(pages[0]["paras"][2], "Evening lanterns were lit again.")

    def test_only_columns_the_converter_wrote_are_read_that_way(self):
        self.assertEqual(self.bl.column_pages(self.two_column_book(columns=1)), {})
        shutil.rmtree(self.books / "glass-orchard-0000aaaa")
        self.assertEqual(self.bl.column_pages(self.two_column_book(mode="preserve-clean")), {})

    def build_with_highlights(self):
        note = self.ws / "The Glass Orchard - A. Author.md"
        note.write_text(f'---\ntitle: "The Glass Orchard"\n---\n\n## Chapter 1\n\n{sentence(2)}\n')
        with mock.patch.object(self.bl, "notes_by_file", return_value={note.name: note}):
            err = io.StringIO()
            with mock.patch.object(self.bl, "have_read", return_value=[]), contextlib.redirect_stderr(err):
                self.bl.main()
        return err.getvalue()

    def test_unreadable_pdf_skips_the_book_not_the_build(self):
        """A finished book whose PDF can't be read (gone, or slimmed with the Drive mount offline) and which has
        highlights used to stop the whole build with an IndexError; now it is skipped, counted and explained."""
        self.scan_book()
        self.pdf_book("lantern-river-0000bbbb")
        out = self.build_with_highlights()
        self.assertNotIn("Traceback", out)
        self.assertIn("SKIPPED glass-orchard: its bookcap output could not be read (OSError: it has no PDF", out)
        self.assertIn("1 books, 1 Text files, 1 highlights, 1 skipped", out)

    def test_slimmed_book_with_drive_offline_says_so(self):
        d = self.scan_book()
        (d / "drive_pdf.json").write_text(json.dumps({"name": "The Glass Orchard by A. Author.pdf"}))
        out = self.build_with_highlights()
        self.assertIn("(no such file); the book was slimmed", out)
        self.assertIn("is Google Drive for desktop running?", out)
        self.assertIn("0 books, 0 Text files, 0 highlights, 1 skipped", out)

    @unittest.skipUnless(shutil.which("pdftotext"), "needs poppler's pdftotext")
    def test_unreadable_book_keeps_its_last_library_file(self):
        d = self.scan_book(pdf=True)
        out = self.build_with_highlights()
        self.assertIn("1 books, 1 Text files, 1 highlights, 0 skipped", out)
        before = {p.name: p.read_text() for p in self.text_dir.iterdir()}
        self.assertIn("marker 3", before["The Glass Orchard - A. Author.md"])
        for pdf in (d / "output").glob("*.pdf"):
            pdf.unlink()
        out = self.build_with_highlights()
        self.assertIn("its library file from the last build is kept unchanged", out)
        self.assertIn("1 books, 1 Text files, 1 highlights, 1 skipped", out)
        self.assertNotIn("NOTE WITHOUT BOOK", out)
        self.assertEqual({p.name: p.read_text() for p in self.text_dir.iterdir()}, before)
        manifest = json.loads((self.ws / "cache" / "build" / "manifest.json").read_text())
        self.assertEqual([b["record"] for b in manifest], ["glass-orchard-0000aaaa"])

    def test_damaged_manifest_skips_the_book(self):
        self.pdf_book()
        d = self.pdf_book("lantern-river-0000bbbb")
        (d / "manifest.json").write_text('{"state": "PDF_RE')
        out = self.build()
        self.assertIn("SKIPPED lantern-river: its manifest.json could not be read (JSONDecodeError", out)
        self.assertIn("1 books, 1 Text files, 0 highlights, 1 skipped", out)

    def same_title(self, original_created, rescan_created):
        """A PDF and its rescan, both finished: the rescan's title carries "(rescan)", which the library drops."""
        a = self.pdf_book("glass-orchard-0000aaaa")
        b = self.pdf_book("glass-orchard-0000aaaa-rescan")
        for d, created, title in ((a, original_created, None), (b, rescan_created, "The Glass Orchard (rescan)")):
            m = json.loads((d / "manifest.json").read_text())
            m["created"] = created
            if title:
                m["source"]["title"] = title
            (d / "manifest.json").write_text(json.dumps(m))

    def test_books_with_the_same_title_get_one_file_each(self):
        """Two finished books whose library files had the same name used to write the same file: the second
        replaced the first, yet the summary said 2 Text files. Now the one registered first keeps the plain name
        and the other gets its record's digest, on both its file and its Drive name."""
        for first, plain, tagged in (
            ("original", "glass-orchard-0000aaaa", "0000aaaa-rescan"),
            ("rescan", "glass-orchard-0000aaaa-rescan", "0000aaaa"),
        ):
            with self.subTest(registered_first=first):
                for d in self.books.iterdir():
                    shutil.rmtree(d)
                shutil.rmtree(self.ws / "cache" / "build", ignore_errors=True)  # a first build: no names given yet
                early, late = "2026-11-01T10:00:00+00:00", "2026-11-02T10:00:00+00:00"
                self.same_title(early, late) if first == "original" else self.same_title(late, early)
                out = self.build()
                self.assertIn("2 books, 2 Text files", out)
                self.assertIn("NAME CLASH glass-orchard-0000aaaa and glass-orchard-0000aaaa-rescan have the same", out)
                self.assertIn(f"gets '({tagged})'", out)
                names = sorted(p.name for p in self.text_dir.iterdir())
                self.assertEqual(
                    names, ["The Glass Orchard - A. Author (" + tagged + ").md", "The Glass Orchard - A. Author.md"]
                )
                manifest = json.loads((self.ws / "cache" / "build" / "manifest.json").read_text())
                files = {b["record"]: b["files"][0] for b in manifest}
                self.assertEqual(files[plain]["file"], "The Glass Orchard - A. Author.md")
                self.assertTrue(files[plain]["drive"].endswith("The Glass Orchard by A. Author"))
                other = next(r for r in files if r != plain)
                self.assertEqual(files[other]["drive"][-len(tagged) - 3 :], f" ({tagged})")
                self.assertEqual(len({f["drive"] for f in files.values()}), 2)

    def test_same_title_kept_from_the_last_build_keeps_its_name(self):
        """A book kept from the last build (its output unreadable now) keeps its file name; the other is tagged."""
        self.same_title("2026-11-02T10:00:00+00:00", "2026-11-01T10:00:00+00:00")  # the rescan came first
        self.build()
        before = sorted(p.name for p in self.text_dir.iterdir())
        (self.books / "glass-orchard-0000aaaa-rescan" / "output" / "structure.json").unlink()
        out = self.build()
        self.assertIn("its library file from the last build is kept unchanged", out)
        self.assertEqual(sorted(p.name for p in self.text_dir.iterdir()), before)
        self.assertIn("2 books, 2 Text files", out)

    def test_books_with_the_same_title_get_a_book_id_each(self):
        """Two editions of one title (two sources, so two digests) used to share one Book id, so page.py,
        check.py, search --book, the briefs and the index could only reach one of them. The one registered
        first keeps the short id; the other is named by its record. A title held by one book keeps its id."""
        for rec, created in (
            ("glass-orchard-0000aaaa", "2026-11-02T10:00:00+00:00"),
            ("glass-orchard-0000bbbb", "2026-11-01T10:00:00+00:00"),
        ):
            d = self.pdf_book(rec)
            m = json.loads((d / "manifest.json").read_text())
            m["created"] = created
            (d / "manifest.json").write_text(json.dumps(m))
            (d / "pages.json").write_text(
                json.dumps(
                    {
                        "pages": [
                            {"index": i, "page_text": sentence(i + (40 if "aaaa" in rec else 0)), "print_label": str(i)}
                            for i in range(1, 4)
                        ]
                    }
                )
            )
        self.pdf_book("lantern-river-0000cccc")
        out = self.build()
        self.assertIn("3 books, 3 Text files", out)
        manifest = json.loads((self.ws / "cache" / "build" / "manifest.json").read_text())
        ids = {b["record"]: b["id"] for b in manifest}
        self.assertEqual(
            ids,
            {
                "glass-orchard-0000bbbb": "glass-orchard",  # registered first
                "glass-orchard-0000aaaa": "glass-orchard-0000aaaa",
                "lantern-river-0000cccc": "lantern-river",
            },
        )
        briefs = self.ws / "cache" / "build" / "briefs"
        self.assertEqual(sorted(p.stem for p in briefs.iterdir()), sorted(ids.values()))
        # the Drive files, as page.py / check.py / search.py read them: each id reaches its own book's page
        lib = self.ws / "drive-lib"
        lib.mkdir()
        for b in manifest:
            for f in b["files"]:
                shutil.copy(self.text_dir / f["file"], lib / f["drive"])
        os.environ["BOOK_LIBRARY_DIR"] = str(lib)
        sys.modules.pop("_lib", None)
        try:
            lib_mod = importlib.import_module("_lib")
            self.assertIn(sentence(1), lib_mod.page_block("glass-orchard", 1)[1])
            self.assertIn(sentence(41), lib_mod.page_block("glass-orchard-0000aaaa", 1)[1])
        finally:
            os.environ.pop("BOOK_LIBRARY_DIR", None)
            sys.modules.pop("_lib", None)

    def test_ids_and_names_stay_with_the_book_that_had_them(self):
        """A same-title book registered first but finished later took the other's Book id and plain file
        name at the next build, so links and Drive names made from the first build pointed at the wrong book.
        Once given, an id and a name stay; the book that finished later is the one told apart."""
        first, second = "glass-orchard-0000aaaa", "glass-orchard-0000bbbb"
        for rec, created, state in (
            (first, "2026-11-01T10:00:00+00:00", "OCR"),
            (second, "2026-11-02T10:00:00+00:00", "PDF_READY"),
        ):
            d = self.pdf_book(rec, state=state)
            m = json.loads((d / "manifest.json").read_text())
            m["created"] = created
            (d / "manifest.json").write_text(json.dumps(m))

        def built():
            manifest = json.loads((self.ws / "cache" / "build" / "manifest.json").read_text())
            return {b["record"]: (b["id"], b["files"][0]["file"]) for b in manifest}

        self.build()  # the book registered first is still being converted
        plain = ("glass-orchard", "The Glass Orchard - A. Author.md")
        self.assertEqual(built(), {second: plain})
        m = json.loads((self.books / first / "manifest.json").read_text())
        m["state"] = "PDF_READY"
        (self.books / first / "manifest.json").write_text(json.dumps(m))
        self.build()
        self.assertEqual(built(), {second: plain, first: (first, "The Glass Orchard - A. Author (0000aaaa).md")})

    def test_pin_with_no_pages_leaves_highlights_unplaced(self):
        hl = [{"kind": "text", "chapter": "", "text": sentence(1)}, {"kind": "picture", "chapter": "", "text": "x"}]
        self.assertEqual(self.bl.pin(hl, [])["unplaced"], 2)

    def test_a_hand_checked_page_beats_a_later_copy_of_the_words(self):
        def highlights():
            texts = ["Lanterns and rivers and orchards", "The Glass", sentence(3)]
            return [{"kind": "text", "chapter": "", "text": t} for t in texts]

        texts = [sentence(1), "The Glass in detail", sentence(3), "Lanterns and rivers and orchards. The Glass"]
        pages = [{"page": i, "text": t} for i, t in enumerate(texts, 1)]
        hl = highlights()
        self.bl.pin(hl, pages)
        self.assertEqual([h["page"] for h in hl], [4, 4, 3])  # the words' only copy is on a later page
        hl = highlights()
        fix = {"text": "Lanterns and rivers", "pdf_page": 1, "approximate": True}
        self.assertEqual(self.bl.fix_pages(hl, pages, [fix]), [])
        self.bl.pin(hl, pages)
        self.assertEqual([h["page"] for h in hl], [1, 2, 3])
        self.assertEqual([bool(h.get("approx")) for h in hl], [True, False, False])

    def test_a_page_out_of_order_or_guessed_is_reported(self):
        def doubts(*pages, **marks):
            hl = [{"text": f"Lantern {i}", "page": p} for i, p in enumerate(pages)]
            for k, mark in marks.items():
                hl[int(k[1:])][mark] = True
            return [(int(x.split("Lantern ")[1][0]), x.rsplit(": ", 1)[1][:7]) for x in self.bl.page_doubts(hl)]

        self.assertEqual(self.bl.page_doubts([]), [])
        self.assertEqual(doubts(1, 2, 2, 5), [])
        self.assertEqual(doubts(1, 9, 2, 3, 4), [(1, "out of ")])  # the one stray, not all that follow it
        self.assertEqual(doubts(5, 6, 1, 7), [(2, "out of ")])
        self.assertEqual(doubts(1, 2, 3, h1="guess"), [(1, "a guess")])
        self.assertEqual(self.bl.page_doubts([{"text": "No page"}]), [])

    def test_words_the_page_text_lacks_are_a_guess_until_checked(self):
        pages = [{"page": i, "text": sentence(i)} for i in (1, 2, 3)]

        def highlights():
            picture = {"kind": "picture", "chapter": "", "text": "{Highlighted image: a lantern}"}
            return [
                {"kind": "text", "chapter": "", "text": sentence(1)},
                picture,
                {"kind": "text", "chapter": "", "text": "Zzyzx quartz vex"},
                {"kind": "text", "chapter": "", "text": sentence(3)},
            ]

        hl = highlights()
        self.bl.pin(hl, pages)
        self.assertEqual(len(self.bl.page_doubts(hl)), 2)
        hl = highlights()
        fixes = [{"text": "{Highlighted image: a lantern}", "pdf_page": 2}, {"text": "Zzyzx quartz vex", "pdf_page": 2}]
        self.assertEqual(self.bl.fix_pages(hl, pages, fixes), [])
        self.bl.pin(hl, pages)
        self.assertEqual(self.bl.page_doubts(hl), [])

    def test_a_page_fix_can_name_one_of_several_with_the_same_text(self):
        hl = [{"kind": "text", "chapter": "", "text": "Explain your answer"} for _ in range(2)]
        pages = [{"page": i, "text": sentence(i)} for i in (1, 2)]
        fix = {"text": "Explain your answer", "pdf_page": 2}
        self.assertIn("fits 2 highlights", self.bl.fix_pages(hl, pages, [fix])[0])
        self.assertEqual(self.bl.fix_pages(hl, pages, [{**fix, "occurrence": 2}]), [])
        self.assertEqual([h.get("page") for h in hl], [None, 2])
        self.assertEqual(len(self.bl.fix_pages(hl, pages, [{**fix, "occurrence": 3}])), 1)

    def test_a_page_that_is_only_a_picture_can_hold_a_checked_highlight(self):
        d = self.pdf_book()
        pages = [{"index": 1, "page_text": sentence(1)}, {"index": 2}, {"index": 3, "page_text": sentence(2)}]
        (d / "pages.json").write_text(json.dumps({"pages": pages}))
        fix = {"text": sentence(2), "pdf_page": 2}
        book_file = self.text_dir / "The Glass Orchard - A. Author.md"
        with mock.patch.object(self.bl, "pdf_text", return_value=["", "", ""]):
            self.build_with_highlights()
            self.assertNotIn("[p. 2]", book_file.read_text())  # no text, no highlight: nothing to show
            with mock.patch.object(self.bl, "page_fixes", return_value=[fix]):
                err = self.build_with_highlights()
        self.assertNotIn("highlight_pages.json", err)
        self.assertIn(f"[p. 2]\n\n★ {sentence(2)}\n", book_file.read_text())

    def test_a_page_fix_that_fits_nothing_is_reported(self):
        hl = [{"kind": "text", "chapter": "", "text": t} for t in ("You", "You and others")]
        pages = [{"page": 1, "text": "You and others"}]
        fixes = [{"text": "Gone", "pdf_page": 1}, {"text": "You", "pdf_page": 9}, {"text": "You", "pdf_page": 1}]
        problems = self.bl.fix_pages(hl, pages, fixes)
        self.assertEqual(len(problems), 2)
        self.assertIn("fits 0 highlights", problems[0])
        self.assertIn("PDF p. 9 is not in", problems[1])
        self.assertEqual([h.get("page") for h in hl], [1, None])

    def test_missing_inputs_are_explained_before_anything_is_written(self):
        shutil.rmtree(self.books)
        with self.assertRaises(SystemExit) as cm:
            self.bl.main()
        self.assertIn("bookcap books folder not found", str(cm.exception.code))
        self.books.mkdir()
        with self.assertRaises(SystemExit) as cm, mock.patch.object(self.bl, "have_read", return_value=[]):
            self.bl.main()
        self.assertIn("highlight notes list not found", str(cm.exception.code))
        self.assertFalse((self.ws / "cache").exists())

    def captured_book(self, *kinds):
        for old in self.books.iterdir():
            shutil.rmtree(old)
        d = self.pdf_book()
        (d / "captures.jsonl").write_text("".join(json.dumps({"seq": 1, "label_kind": k}) + "\n" for k in kinds))
        self.build()
        return (self.text_dir / "The Glass Orchard - A. Author.md").read_text()

    def test_the_readers_own_page_numbers_are_not_called_printed(self):
        for kinds in (("reader", "reader"), (None, "reader")):
            with self.subTest(kinds=kinds):
                text = self.captured_book(*kinds)
                self.assertIn(f"[p. 2]\n\n{sentence(2)}\n", text)
                self.assertNotIn("printed", text)
                self.assertIn("no print-edition page numbers", text)

    def test_print_edition_numbers_come_first(self):
        for kinds in (("print", "print"), ("print", "reader"), (None,), ()):
            with self.subTest(kinds=kinds):
                self.assertIn("[p. 2 · PDF 2]\n", self.captured_book(*kinds))

    def printed_book(self):
        """Five PDF pages: no number, "xi", "1-2", then printed page 3 over two PDF pages; built and "on Drive"."""
        d = self.pdf_book()
        labels = [None, "xi", "1-2", "3", "3"]
        pages = [{"index": i, "page_text": sentence(i), "print_label": x} for i, x in enumerate(labels, 1)]
        (d / "pages.json").write_text(json.dumps({"pages": pages}))
        divs = [
            {"title": "Preface", "kind": "chapter", "pdf_page": 1},
            {"title": "Chapter 1", "kind": "chapter", "pdf_page": 3},
        ]
        (d / "output" / "structure.json").write_text(json.dumps({"divisions": divs}))
        self.build()
        lib = self.ws / "drive-lib"
        lib.mkdir(exist_ok=True)
        (b,) = json.loads((self.ws / "cache" / "build" / "manifest.json").read_text())
        shutil.copy(self.text_dir / b["files"][0]["file"], lib / b["files"][0]["drive"])
        return (self.text_dir / b["files"][0]["file"]).read_text()

    def tool(self, name, *args):
        r = subprocess.run(
            [sys.executable, str(REPO / "contrib" / "library" / name), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "BOOK_LIBRARY_DIR": str(self.ws / "drive-lib"), "PYTHONIOENCODING": "utf-8"},
        )
        return r.returncode, r.stdout + r.stderr

    def test_pages_are_cited_by_their_printed_number(self):
        text = self.printed_book()
        for m in ("[PDF 1]", "[p. xi · PDF 2]", "[p. 1-2 · PDF 3]", "[p. 3 · PDF 4]", "[p. 3 · PDF 5]"):
            self.assertIn(f"\n{m}\n", text)
        self.assertIn("- Preface: PDF 1\n- Chapter 1: p. 1-2\n", text)

    def test_lookup_tools_take_the_page_as_cited(self):
        self.printed_book()
        ok = [("2", 3), ("xi", 2), ("3", 4), ("3", 5), ("PDF1", 1)]
        for page, n in ok:
            with self.subTest(page=page, n=n):
                self.assertEqual(self.tool("check.py", "glass-orchard", page, sentence(n))[0], 0)
        code, out = self.tool("check.py", "glass-orchard", "xi", sentence(5))
        self.assertEqual(code, 1)
        self.assertIn("WRONG PAGE glass-orchard p. xi (PDF 2) → p. 3 (PDF 5)", out)
        out = self.tool("page.py", "glass-orchard", "3")[1]
        self.assertIn(sentence(4), out)
        self.assertIn(sentence(5), out)
        self.assertNotIn(sentence(3), out)
        self.assertIn("77: no such page", self.tool("page.py", "glass-orchard", "77")[1])
        self.assertIn("p. 1-2 (PDF 3) — Chapter 1", self.tool("search.py", '"marker 3"')[1])

    def test_lookup_names_the_page_that_has_the_words(self):
        self.printed_book()
        for n in (4, 5):  # both are printed page 3
            self.assertIn(
                f"OK         glass-orchard p. 3 (PDF {n})\n",
                self.tool("check.py", "glass-orchard", "3", sentence(n))[1],
            )
        self.assertEqual(self.tool("check.py", "glass-orchard", "pp. 1–3", sentence(5))[0], 0)
        out = self.tool("page.py", "glass-orchard", "2-3")[1]
        for n in (3, 4, 5):
            self.assertIn(sentence(n), out)

    def test_highlights_are_cited_by_printed_number(self):
        with mock.patch.object(self, "build", self.build_with_highlights):
            text = self.printed_book()
        self.assertIn(f"- (p. xi) {sentence(2)}", text)
        found = self.tool("search.py", sentence(2).split()[-1], "--highlights")[1]
        self.assertIn("★ glass-orchard p. xi (PDF 2)", found)

    def test_a_quote_may_start_on_the_page_before(self):
        self.printed_book()
        self.assertEqual(self.tool("check.py", "glass-orchard", "1", sentence(2))[0], 0)  # the page before
        self.assertEqual(self.tool("check.py", "glass-orchard", "1", sentence(5))[0], 1)

    def test_a_file_built_before_1_4_0_is_read_by_its_pdf_pages(self):
        self.printed_book()
        (f,) = (self.ws / "drive-lib").iterdir()
        old = re.sub(r"\[p\. ([^\]]+) · PDF (\d+)\]", r"[p. \2 · printed \1]", f.read_text())
        f.write_text(old.replace("[PDF 1]", "[p. 1]"))
        self.assertIn("OK         glass-orchard p. 2\n", self.tool("check.py", "glass-orchard", "2", sentence(2))[1])
        self.assertIn(sentence(3), self.tool("page.py", "glass-orchard", "3")[1])

    def test_labels_that_are_not_numbers(self):
        self.printed_book()
        (f,) = (self.ws / "drive-lib").iterdir()
        f.write_text(f.read_text().replace("[PDF 1]", "[p. cover · PDF 1]"))
        self.assertIn(sentence(1), self.tool("page.py", "glass-orchard", "cover")[1])
        self.assertEqual(self.tool("check.py", "glass-orchard", "cover", sentence(1))[0], 0)
        self.assertIn("usage:", self.tool("page.py", "glass-orchard", "spine")[1])

    def test_a_scans_page_numbers_come_from_the_converter(self):
        """A PDF or photographed book has no reader app's labels: its numbers are in the Markdown, or the analysis."""
        markers = "".join(
            f"⟦PDF {n} · p. {n + 50}⟧\n\n{sentence(n)}\n\n" if n != 2 else "⟦PDF 2⟧\n\n" for n in (1, 2, 3)
        )
        analysis = {"pages": [{"page": n, "printed": None if n == 2 else str(n + 50)} for n in (1, 2, 3)]}
        for kind, numbered in (("pdf", True), ("photos", True), ("apple_books", False)):
            for left in ("markdown", "analysis"):
                with self.subTest(kind=kind, left=left):
                    for old in self.books.iterdir():
                        shutil.rmtree(old)
                    d = self.pdf_book()
                    pages = [{"index": i, "page_text": sentence(i)} for i in (1, 2, 3)]
                    (d / "pages.json").write_text(json.dumps({"pages": pages}))
                    m = json.loads((d / "manifest.json").read_text())
                    m["source"]["type"] = kind
                    (d / "manifest.json").write_text(json.dumps(m))
                    md = d / "output" / "Full Text draft - The Glass Orchard.md"
                    if left == "markdown":
                        md.write_text(markers, encoding="utf-8")
                    else:
                        (d / "output" / "analysis.json").write_text(json.dumps(analysis))
                    self.build()
                    text = (self.text_dir / "The Glass Orchard - A. Author.md").read_text()
                    want = (
                        ["[p. 51 · PDF 1]", "[PDF 2]", "[p. 53 · PDF 3]"]
                        if numbered
                        else ["[p. 1]", "[p. 2]", "[p. 3]"]
                    )
                    for w in want:
                        self.assertIn(f"\n{w}\n", text)

    def test_index_gives_printed_pages(self):
        self.printed_book()
        meta = self.ws / "notes" / "library-meta"
        meta.mkdir(parents=True)
        entries = [{"term": "Lanterns", "pages": "pp. 3–5"}, {"term": "River", "pages": "p. 1"}]
        (meta / "glass-orchard.json").write_text(json.dumps({"thesis": "T.", "entries": entries}))
        code, out = self.tool("build_master.py")
        self.assertEqual(code, 0, out)
        master = (self.ws / "cache" / "build" / "Drive" / "Book Summaries.md").read_text()
        self.assertIn("- **Lanterns** — The Glass Orchard pp. 1–3\n", master)
        self.assertIn("- **River** — The Glass Orchard PDF 1\n", master)

    def front_matter_book(self):
        """A copyright page, a note from the author and a title page, then Chapter 1 on PDF page 4."""
        d = self.pdf_book()
        legal = (
            "Copyright 2001 by A. Author. All rights reserved. No part of this book may be reproduced in any form "
            "without permission from the publisher, except for brief quotations in reviews. Printed in the United "
            "States of America. First edition."
        )
        note = (
            "Read this first. The orchard in these pages is real, and so are its rules. Never walk the rows after dark. "
            "Never pick a lantern before it has burned a full night. Never tell a stranger where the river bends. "
            "Everything that follows depends on these three rules."
        )
        texts = [legal, note, "The Glass Orchard, a novel by A. Author", sentence(4), sentence(5)]
        pages = [{"index": i, "page_text": x, "print_label": None} for i, x in enumerate(texts, 1)]
        (d / "pages.json").write_text(json.dumps({"pages": pages}))
        divs = [{"title": "Chapter 1", "kind": "chapter", "pdf_page": 4}]
        (d / "output" / "structure.json").write_text(json.dumps({"divisions": divs}))
        return note

    def test_a_page_before_the_first_section_that_may_be_the_books_text_is_flagged(self):
        note = self.front_matter_book()
        err = self.build()
        text = (self.text_dir / "The Glass Orchard - A. Author.md").read_text()
        self.assertNotIn("Read this first", text)  # left out, as before
        self.assertNotIn("All rights reserved", text)
        flagged = [line for line in err.splitlines() if "before the first section" in line]
        self.assertEqual(len(flagged), 1, err)  # the note; not the copyright page or the title page
        self.assertIn(f"PDF p. 2 ({len(note.split())} words)", flagged[0])
        self.assertTrue(flagged[0].startswith("CHECK glass-orchard: "), flagged[0])
        self.assertIn('add "glass-orchard-0000aaaa" = [2] to library.toml [keep_front]', flagged[0])

    def test_keep_front_puts_the_pages_it_names_in_the_library(self):
        self.front_matter_book()
        with (self.ws / "library.toml").open("a", encoding="utf-8") as f:
            f.write('[keep_front]\n"glass-orchard-0000aaaa" = [2]\n')
        for m in ("settings", "build_library"):
            sys.modules.pop(m, None)
        self.bl = importlib.import_module("build_library")
        err = self.build()
        text = (self.text_dir / "The Glass Orchard - A. Author.md").read_text()
        self.assertIn("Read this first.", text)
        self.assertLess(text.index("Read this first."), text.index(sentence(4)))
        self.assertNotIn("All rights reserved", text)  # only the page named
        self.assertNotIn("before the first section", err)

    def test_what_a_page_before_the_first_section_is(self):
        sentences = " ".join(sentence(k) for k in range(4))
        cases = {
            "short": "The Glass Orchard. A novel.",
            "contents": "Contents " + " ".join(f"Chapter {k} The Lantern Keeper {k * 9}" for k in range(1, 9)),
            "copyright": "Copyright 2001 A. Author. All rights reserved. " + sentences,
            "praise": "“A luminous, unforgettable book about light and patience and what we owe the dark.” —The "
            "Review " + sentences,
            "publisher": "Also by A. Author " + sentences,
            "about the author": "A. AUTHOR is the author of six books about orchards. " + sentences,
            "dedication": "For my mother, who kept the lanterns lit through every long winter by the river, and "
            "who taught me that patience is a kind of light. With love, always, and for the years to come.",
            "epigraph": "The lantern does not ask the dark for permission; it burns, and the dark makes room for "
            "it, slowly, the way the river makes room for the stone. —Old Orchard Saying",
            "": "Read this first. " + sentences,
        }
        for want, page in cases.items():
            with self.subTest(want=want):
                self.assertEqual(self.bl.front_kind(page), want)

    def test_epub_book_gets_library_text(self):
        for paged in (False, True):
            with self.subTest(paged=paged):
                for d in self.books.iterdir():
                    shutil.rmtree(d)
                record(
                    self.books,
                    "glass-orchard-0000cccc",
                    "SUMMARY_PENDING",
                    {"type": "epub", "title": "The Glass Orchard", "author": "A. Author"},
                    **{"output__Full Text draft - The Glass Orchard by A. Author.md": epub_markdown(paged)},
                )
                self.assertIn("1 books, 1 Text files", self.build())
                text = (self.text_dir / "The Glass Orchard - A. Author.md").read_text()
                self.assertIn("## Chapter 2", text)
                self.assertNotIn("⟦", text)
                if paged:
                    self.assertIn(f"[p. 10 · file page 1]\n\n{sentence(1)}\n\n{sentence(11)}\n", text)
                    self.assertIn(f"[p. 13 · file page 2]\n\n{sentence(21)}\n", text)
                    self.assertIn("of 6", text)
                else:
                    self.assertIn(f"[p. 2]\n\n{sentence(2)}\n\n{sentence(12)}\n", text)
                    self.assertIn("- Chapter 3: p. 3", text)


if __name__ == "__main__":
    unittest.main()
