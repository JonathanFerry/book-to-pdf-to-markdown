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


def make_epub(path: Path, chapters: int = 3, extra: dict[str, str] | None = None) -> None:
    items, refs, navs = [], [], []
    files = {}
    for c in range(1, chapters + 1):
        paras = "".join(f"<p>{PARAGRAPHS[(c + k) % len(PARAGRAPHS)]}</p>" for k in range(4))
        files[f"OEBPS/ch{c}.xhtml"] = (f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
                                       f"<head><title>Chapter {c}</title></head><body><h1>Chapter {c}</h1>{paras}</body></html>")
        items.append(f'<item id="c{c}" href="ch{c}.xhtml" media-type="application/xhtml+xml"/>')
        refs.append(f'<itemref idref="c{c}"/>')
        navs.append(f'<li><a href="ch{c}.xhtml">Chapter {c}</a></li>')
    files["OEBPS/nav.xhtml"] = ('<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml" '
                                'xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>'
                                + "".join(navs) + "</ol></nav></body></html>")
    files["OEBPS/content.opf"] = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
                                  'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                                  '<dc:title>Test EPUB</dc:title><dc:creator>Ann Author</dc:creator><dc:identifier id="id">x</dc:identifier>'
                                  '</metadata><manifest><item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
                                  + "".join(items) + "</manifest><spine>" + "".join(refs) + "</spine></package>")
    files["META-INF/container.xml"] = CONTAINER
    files.update(extra or {})
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for k, v in files.items():
            z.writestr(k, v, compress_type=zipfile.ZIP_DEFLATED)


def enc_xml(alg: str) -> str:
    return ('<?xml version="1.0"?><encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData><enc:EncryptionMethod Algorithm="'
            + alg + '"/><enc:CipherData><enc:CipherReference URI="OEBPS/ch1.xhtml"/></enc:CipherData>'
            "</enc:EncryptedData></encryption>")


@unittest.skipUnless(native.is_macos(), "second extraction uses macOS textutil")
class TestEpub(TempWorkspace):
    def run_epub(self, path: Path):
        b, _ = library.register(self.cfg, {"type": "epub", "path": str(path), "title": "Test EPUB", "author": "Ann Author"})
        return b, Pipeline(self.cfg, b, log=lambda s: None).run()

    def test_drm_free_epub_is_preserved(self):
        """A DRM-free EPUB is kept byte for byte as the permanent artifact; every spine file and contents
        entry checks out; a second extraction (textutil) agrees; the derived text uses ⟦¶ c.n⟧ markers."""
        src = self.tmp / "book.epub"
        make_epub(src)
        b, st = self.run_epub(src)
        self.assertEqual(st, "SUMMARY_PENDING", b.m["validation"])
        art = Path(b.m["artifacts"]["permanent_source"]["path"])
        self.assertEqual(art.read_bytes(), src.read_bytes())
        draft = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text()
        self.assertIn("⟦¶ 2.3⟧", draft)
        self.assertIn("location_scheme: paragraph", draft)

    def test_font_obfuscation_only_is_allowed(self):
        src = self.tmp / "fonts.epub"
        make_epub(src, extra={"META-INF/encryption.xml": enc_xml("http://www.idpf.org/2008/embedding")})
        _, st = self.run_epub(src)
        self.assertEqual(st, "SUMMARY_PENDING")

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


if __name__ == "__main__":
    unittest.main()
