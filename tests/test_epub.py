"""EPUB route: DRM-free EPUBs are preserved; protected ones are skipped, never decrypted."""

from __future__ import annotations

import unittest
import zipfile
from pathlib import Path

from bookcap import library, native
from bookcap.pipeline import Pipeline
from tests.helpers import PARAGRAPHS, TempWorkspace

CONTAINER = """<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""


def make_epub(
    path: Path, chapters: int = 3, extra: dict[str, str] | None = None, pages: list[int] | None = None
) -> None:
    """pages: print page numbers to place, one page break before every paragraph in reading order
    (a number left out of the list is a page the map skips); adds an EPUB 3 nav page-list."""
    items, refs, navs = [], [], []
    files = {}
    plist, queue = [], list(pages or [])
    for c in range(1, chapters + 1):
        paras = ""
        for k in range(4):
            txt = PARAGRAPHS[(c + k) % len(PARAGRAPHS)]
            if queue:
                n = queue.pop(0)
                words = txt.split(" ")
                mid = len(words) // 2  # a page break inside the paragraph
                txt = (
                    " ".join(words[:mid])
                    + f' <span epub:type="pagebreak" id="pg{n}" title="{n}"/>'
                    + " ".join(words[mid:])
                )
                plist.append(f'<li><a href="ch{c}.xhtml#pg{n}">{n}</a></li>')
            paras += f"<p>{txt}</p>"
        files[f"OEBPS/ch{c}.xhtml"] = (
            f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
            f"<head><title>Chapter {c}</title></head><body><h1>Chapter {c}</h1>{paras}</body></html>"
        )
        items.append(f'<item id="c{c}" href="ch{c}.xhtml" media-type="application/xhtml+xml"/>')
        refs.append(f'<itemref idref="c{c}"/>')
        navs.append(f'<li><a href="ch{c}.xhtml">Chapter {c}</a></li>')
    files["OEBPS/nav.xhtml"] = (
        '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>'
        + "".join(navs)
        + "</ol></nav>"
        + (f'<nav epub:type="page-list" hidden="hidden"><ol>{"".join(plist)}</ol></nav>' if plist else "")
        + "</body></html>"
    )
    files["OEBPS/content.opf"] = (
        '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:title>Test EPUB</dc:title><dc:creator>Ann Author</dc:creator><dc:identifier id="id">x</dc:identifier>'
        '</metadata><manifest><item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
        + "".join(items)
        + "</manifest><spine>"
        + "".join(refs)
        + "</spine></package>"
    )
    files["META-INF/container.xml"] = CONTAINER
    files.update(extra or {})
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for k, v in files.items():
            z.writestr(k, v, compress_type=zipfile.ZIP_DEFLATED)


def enc_xml(alg: str) -> str:
    return (
        '<?xml version="1.0"?><encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
        'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData><enc:EncryptionMethod Algorithm="'
        + alg
        + '"/><enc:CipherData><enc:CipherReference URI="OEBPS/ch1.xhtml"/></enc:CipherData>'
        "</enc:EncryptedData></encryption>"
    )


@unittest.skipUnless(native.is_macos(), "second extraction uses macOS textutil")
class TestEpub(TempWorkspace):
    def run_epub(self, path: Path):
        b, _ = library.register(
            self.cfg, {"type": "epub", "path": str(path), "title": "Test EPUB", "author": "Ann Author"}
        )
        return b, Pipeline(self.cfg, b, log=lambda s: None).run()

    def test_drm_free_epub_is_preserved(self):
        """A DRM-free EPUB is kept byte for byte as the permanent artifact; every spine file and contents
        entry checks out; a second extraction (textutil) agrees; the derived text uses ⟦¶ c.n⟧ markers."""
        src = self.tmp / "book.epub"
        make_epub(src)
        b, st = self.run_epub(src)
        self.assertEqual(st, "PDF_READY", b.m["validation"])
        art = Path(b.m["artifacts"]["permanent_source"]["path"])
        self.assertEqual(art.read_bytes(), src.read_bytes())
        draft = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()
        self.assertIn("⟦¶ 2.3⟧", draft)
        self.assertIn("location_scheme: paragraph", draft)

    def test_percent_encoded_paths_are_decoded(self):
        """An href is a URL: `chapter%201.xhtml` names the member "chapter 1.xhtml". It was looked up
        as written, so every spine file "was missing" and the book could not be converted."""
        plain = self.tmp / "plain.epub"
        make_epub(plain)
        src = self.tmp / "spaces.epub"
        with zipfile.ZipFile(plain) as zin, zipfile.ZipFile(src, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info)
                name = info.filename.replace("/ch", "/chapter ")
                if info.filename.endswith((".opf", ".xhtml")):
                    data = data.replace(b'href="ch', b'href="chapter%20')
                zout.writestr(name, data, compress_type=info.compress_type)
        b, st = self.run_epub(src)
        self.assertEqual(st, "PDF_READY", b.m["validation"])
        draft = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()
        self.assertIn("⟦¶ 3.4⟧", draft)

    def test_print_page_map_is_the_default_scheme(self):
        """With a complete print page map the derived text cites printed pages: ⟦p. n⟧ where each page
        begins (inside paragraphs too), a single skipped number is a blank page at the next page's spot,
        and the full-text checker passes."""
        from bookcap.fwtools import check_fulltext

        src = self.tmp / "paged.epub"
        make_epub(src, pages=[1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13])  # 6 is a blank page
        b, st = self.run_epub(src)
        self.assertEqual(st, "PDF_READY", b.m["validation"])
        pm = b.stage("acquire")["print_page_map"]
        self.assertTrue(pm["complete"], pm)
        self.assertEqual(pm["blank_pages"], [6])
        draft_path = Path(b.m["artifacts"]["full_text_draft"]["path"])
        draft = draft_path.read_text()
        self.assertIn("location_scheme: printed_page", draft)
        self.assertNotIn("⟦¶", draft)
        self.assertIn("⟦p. 6⟧ ⟦p. 7⟧", draft)
        self.assertRegex(draft, r"\w ⟦p\. 3⟧ \w")  # mid-paragraph
        out = self.tmp / "ft.json"
        import contextlib
        import io
        import json

        with contextlib.redirect_stdout(io.StringIO()):
            check_fulltext.main(["check_fulltext", str(draft_path), "--json", str(out)])
        fails = json.loads(out.read_text())["fails"]
        self.assertFalse([f for f in fails if f.startswith("markers")], fails)

    def test_page_break_at_end_of_file(self):
        """A page anchor after a file's last paragraph (common in publisher EPUBs) is kept."""
        from bookcap.routes import epub_source

        p = epub_source._Text({"pgX": ["9"]})
        p.feed('<p>Last words.</p><span id="pgX"/>')
        p.close()
        self.assertEqual(p.marks, [[0, len("Last words."), "9"]])

    def test_incomplete_page_map_falls_back_to_paragraphs(self):
        src = self.tmp / "gappy.epub"
        make_epub(src, pages=[1, 2, 3, 4, 5, 9, 10, 11, 12, 13, 14, 15])
        b, st = self.run_epub(src)
        self.assertEqual(st, "PDF_READY")
        pm = b.stage("acquire")["print_page_map"]
        self.assertFalse(pm["complete"])
        draft = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()
        self.assertIn("location_scheme: paragraph", draft)

    def test_font_obfuscation_only_is_allowed(self):
        src = self.tmp / "fonts.epub"
        make_epub(src, extra={"META-INF/encryption.xml": enc_xml("http://www.idpf.org/2008/embedding")})
        _, st = self.run_epub(src)
        self.assertEqual(st, "PDF_READY")

    def test_protected_epubs_are_skipped(self):
        """FairPlay (sinf.xml), Adobe ADEPT (rights.xml) and encrypted content are skipped, not decrypted."""
        for name, extra in {
            "fairplay": {"META-INF/sinf.xml": "<fairplay/>"},
            "adept": {"META-INF/rights.xml": "<rights/>"},
            "aes": {"META-INF/encryption.xml": enc_xml("http://www.w3.org/2001/04/xmlenc#aes128-cbc")},
        }.items():
            with self.subTest(name):
                src = self.tmp / f"{name}.epub"
                make_epub(src, extra=extra)
                b, st = self.run_epub(src)
                self.assertEqual(st, "SKIPPED")
                self.assertIn("not decrypted", b.m["state_history"][-1]["reason"])


class ShortPageMap(TempWorkspace):
    def test_a_short_page_map_says_why_it_is_not_used(self):
        from bookcap.routes import epub_source

        src = self.tmp / "short.epub"
        make_epub(src, pages=[1, 2, 3, 4])
        pm = epub_source.print_page_map(src)
        self.assertTrue(pm["present"])
        self.assertFalse(pm["complete"])
        self.assertEqual(pm["problems"], ["only 4 arabic page number(s); citing printed pages needs at least 10"])


class EpubMemberCap(unittest.TestCase):
    def test_a_member_over_the_cap_is_refused_before_it_is_read(self):
        import tempfile
        from unittest import mock

        from bookcap.routes import epub_source
        from bookcap.util import BookcapError

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.epub"
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("mimetype", "application/epub+zip")
                z.writestr("big.xhtml", "x" * 2000)
            r = epub_source.EpubReader(p)
            try:
                self.assertEqual(r.read("mimetype"), b"application/epub+zip")
                with mock.patch.object(epub_source, "MAX_MEMBER_BYTES", 1000), self.assertRaises(BookcapError):
                    r.read("big.xhtml")
            finally:
                r.close()


class EpubFolderContainment(unittest.TestCase):
    """An unpacked EPUB folder is read only inside itself, whatever its container.xml or links say."""

    def setUp(self):
        import tempfile

        self.base = Path(tempfile.mkdtemp())
        (self.base / "outside.opf").write_text(
            '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<metadata><dc:title>Outside</dc:title></metadata><manifest/><spine/></package>"
        )
        self.ep = self.base / "book.epub"
        (self.ep / "META-INF").mkdir(parents=True)
        (self.ep / "mimetype").write_text("application/epub+zip")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.base, ignore_errors=True)

    def test_rootfile_outside_the_folder_is_refused(self):
        from bookcap.routes.epub_source import inspect_epub
        from bookcap.util import BookcapError

        (self.ep / "META-INF/container.xml").write_text(
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="../outside.opf"/></rootfiles></container>'
        )
        with self.assertRaises(BookcapError) as cm:
            inspect_epub(self.ep)
        self.assertIn("outside the EPUB folder", str(cm.exception))

    def test_a_folder_without_container_xml_says_so(self):
        """It ended in "FAILED: FileNotFoundError …" with the missing file's full path."""
        from bookcap.routes import epub_source
        from bookcap.util import BookcapError

        with self.assertRaises(BookcapError) as cm:
            epub_source.inspect_epub(self.ep)
        self.assertIn("no META-INF/container.xml", str(cm.exception))
        self.assertIn("unpacked EPUB folder", str(cm.exception))
        with self.assertRaises(KeyError):  # a missing item, as a zipped EPUB says it
            epub_source.EpubReader(self.ep).read("OEBPS/content.opf")

    def test_symlink_out_of_the_folder_is_refused(self):
        from bookcap.routes import epub_source
        from bookcap.util import BookcapError

        (self.ep / "link.opf").symlink_to(self.base / "outside.opf")
        r = epub_source.EpubReader(self.ep)
        self.assertEqual(r.read("mimetype"), b"application/epub+zip")
        with self.assertRaises(BookcapError):
            r.read("link.opf")

    def test_copy_refuses_a_symlink_out_of_the_folder(self):
        from bookcap.routes import epub_source
        from bookcap.util import BookcapError

        (self.ep / "OEBPS").mkdir()
        (self.ep / "OEBPS" / "link.xhtml").symlink_to(self.base / "outside.opf")
        dst = self.base / "copy.epub"
        with self.assertRaises(BookcapError) as cm:
            epub_source.copy_epub(self.ep, dst)
        self.assertIn("outside the EPUB folder", str(cm.exception))
        self.assertFalse(dst.exists())
        self.assertEqual(list(self.base.glob(".copy.epub*")), [])  # no temp file left behind

    def test_copy_packs_links_that_stay_inside_the_folder(self):
        import zipfile

        from bookcap.routes import epub_source

        (self.ep / "OEBPS").mkdir()
        (self.ep / "OEBPS" / "a.xhtml").write_text("<p>a</p>")
        (self.ep / "OEBPS" / "b.xhtml").symlink_to(self.ep / "OEBPS" / "a.xhtml")
        dst = epub_source.copy_epub(self.ep, self.base / "copy.epub")
        with zipfile.ZipFile(dst) as z:
            self.assertEqual(z.namelist()[0], "mimetype")
            self.assertEqual(z.read("OEBPS/b.xhtml"), b"<p>a</p>")

    def test_member_over_the_cap_is_refused(self):
        from unittest import mock

        from bookcap.routes import epub_source
        from bookcap.util import BookcapError

        (self.ep / "big.xhtml").write_text("x" * 2000)
        r = epub_source.EpubReader(self.ep)
        with mock.patch.object(epub_source, "MAX_MEMBER_BYTES", 1000), self.assertRaises(BookcapError):
            r.read("big.xhtml")


if __name__ == "__main__":
    unittest.main()
