"""Route E: a readable, DRM-free EPUB — preserved as the permanent artifact.

* DRM check: Apple FairPlay (`META-INF/sinf.xml`), Adobe ADEPT (`META-INF/rights.xml`) or any
  `encryption.xml` entry other than IDPF/Adobe *font obfuscation* means the text is encrypted:
  the book is SKIPPED (never decrypted).
* Structure: container.xml → package (OPF) → every spine item present and parseable; every
  table-of-contents entry (nav or NCX) resolves to a spine file.
* Text: block-level text in spine order (paragraphs, headings, list items, quotations), with the
  summary framework's paragraph markers `⟦¶ c.n⟧` (c = spine position, n = paragraph in it).
* Second extraction (framework QC A2, EPUB variant): macOS `textutil` over the same spine files,
  compared letter by letter (order-independent) with the first.
"""

from __future__ import annotations

import posixpath
import re
import shutil
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

from ..util import BookcapError, Skip, run

FONT_OBFUSCATION = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
BLOCK = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "dt", "dd", "figcaption", "caption",
         "td", "th", "pre", "div", "section", "aside"}
NS = {"opf": "http://www.idpf.org/2007/opf", "c": "urn:oasis:names:tc:opendocument:xmlns:container",
      "ncx": "http://www.daisy.org/z3986/2005/ncx/", "xhtml": "http://www.w3.org/1999/xhtml",
      "dc": "http://purl.org/dc/elements/1.1/", "enc": "http://www.w3.org/2001/04/xmlenc#"}


class EpubReader:
    """Reads a zipped .epub or an unpacked .epub directory."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.zip = None if self.path.is_dir() else zipfile.ZipFile(self.path)

    def names(self) -> set[str]:
        if self.zip:
            return set(self.zip.namelist())
        return {str(p.relative_to(self.path)).replace("\\", "/") for p in self.path.rglob("*") if p.is_file()}

    def read(self, name: str) -> bytes:
        if self.zip:
            return self.zip.read(name)
        return (self.path / name).read_bytes()

    def close(self) -> None:
        if self.zip:
            self.zip.close()


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.cur: list[str] = []
        self.tag_stack: list[str] = []
        self.skip = 0

    def _flush(self, tag="p"):
        t = re.sub(r"\s+", " ", "".join(self.cur)).strip()
        if t:
            self.blocks.append((tag, t))
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        if tag in BLOCK:
            self._flush(self.tag_stack[-1] if self.tag_stack else "p")
            self.tag_stack.append(tag)
        if tag == "br":
            self.cur.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        if tag in BLOCK:
            self._flush(tag)
            if self.tag_stack:
                self.tag_stack.pop()

    def handle_data(self, data):
        if not self.skip:
            self.cur.append(data)

    def close(self):
        super().close()
        self._flush()


def inspect_epub(path: Path) -> dict:
    r = EpubReader(path)
    try:
        names = r.names()
        if "META-INF/sinf.xml" in names:
            raise Skip("EPUB is protected by Apple FairPlay DRM; it is not decrypted (restriction respected)")
        if "META-INF/rights.xml" in names:
            raise Skip("EPUB carries Adobe ADEPT DRM; it is not decrypted (restriction respected)")
        if "META-INF/encryption.xml" in names:
            enc = ET.fromstring(r.read("META-INF/encryption.xml"))
            algs = {m.get("Algorithm") for m in enc.iter("{http://www.w3.org/2001/04/xmlenc#}EncryptionMethod")}
            if algs - FONT_OBFUSCATION:
                raise Skip(f"EPUB content is encrypted ({sorted(a for a in algs if a)}); it is not decrypted")
        cont = ET.fromstring(r.read("META-INF/container.xml"))
        rootfile = cont.find(".//c:rootfile", NS).get("full-path")
        opf = ET.fromstring(r.read(rootfile))
        base = posixpath.dirname(rootfile)
        manifest = {it.get("id"): it for it in opf.find("opf:manifest", NS)}
        spine = []
        missing = []
        for ref in opf.find("opf:spine", NS):
            item = manifest.get(ref.get("idref"))
            if item is None:
                missing.append(ref.get("idref"))
                continue
            href = posixpath.normpath(posixpath.join(base, item.get("href")))
            if href not in names:
                missing.append(href)
            spine.append({"idref": ref.get("idref"), "href": href, "linear": ref.get("linear", "yes")})
        md = opf.find("opf:metadata", NS)
        title = (md.findtext("dc:title", default="", namespaces=NS) or "").strip()
        creator = (md.findtext("dc:creator", default="", namespaces=NS) or "").strip()
        toc = _toc_targets(r, opf, manifest, base, names)
        spine_hrefs = {s["href"] for s in spine}
        unresolved = [t for t in toc if t not in spine_hrefs]
        return {"rootfile": rootfile, "spine": spine, "missing": missing, "title": title, "creator": creator,
                "toc_entries": len(toc), "toc_unresolved": unresolved[:50]}
    except (KeyError, ET.ParseError, AttributeError) as e:
        raise BookcapError(f"EPUB structure is unreadable: {e}") from e
    finally:
        r.close()


def _toc_targets(r, opf, manifest, base, names) -> list[str]:
    out = []
    nav = next((it for it in manifest.values() if "nav" in (it.get("properties") or "").split()), None)
    if nav is not None:
        href = posixpath.normpath(posixpath.join(base, nav.get("href")))
        doc = r.read(href).decode("utf-8", errors="replace")
        for m in re.finditer(r'<a[^>]+href="([^"#]+)', doc):
            out.append(posixpath.normpath(posixpath.join(posixpath.dirname(href), m.group(1))))
        return out
    ncx_id = opf.find("opf:spine", NS).get("toc")
    if ncx_id and ncx_id in manifest:
        href = posixpath.normpath(posixpath.join(base, manifest[ncx_id].get("href")))
        ncx = ET.fromstring(r.read(href))
        for c in ncx.iter("{http://www.daisy.org/z3986/2005/ncx/}content"):
            src = c.get("src", "").split("#")[0]
            out.append(posixpath.normpath(posixpath.join(posixpath.dirname(href), src)))
    return out


def spine_text(path: Path, spine: list[dict]) -> list[list[tuple[str, str]]]:
    r = EpubReader(path)
    try:
        out = []
        for s in spine:
            p = _Text()
            p.feed(r.read(s["href"]).decode("utf-8", errors="replace"))
            p.close()
            out.append(p.blocks)
        return out
    finally:
        r.close()


def second_extraction(path: Path, spine: list[dict]) -> list[str]:
    """Independent text via macOS textutil, one string per spine item."""
    r = EpubReader(path)
    out = []
    try:
        with tempfile.TemporaryDirectory() as td:
            for i, s in enumerate(spine):
                src = Path(td) / f"s{i}.html"
                src.write_bytes(r.read(s["href"]))
                res = run(["textutil", "-convert", "txt", "-stdout", str(src)], timeout=120, check=False)
                out.append(res.stdout if res.returncode == 0 else "")
    finally:
        r.close()
    return out


def copy_epub(src: Path, dst: Path) -> Path:
    """Preserve the EPUB: a zipped file is copied byte for byte; an unpacked directory is
    packed in the standard order (mimetype first, stored)."""
    from ..util import atomic_copy
    if src.is_file():
        atomic_copy(src, dst)
        return dst
    tmp = dst.with_name(f".{dst.name}.tmp")
    with zipfile.ZipFile(tmp, "w") as z:
        z.write(src / "mimetype", "mimetype", compress_type=zipfile.ZIP_STORED)
        for p in sorted(src.rglob("*")):
            rel = str(p.relative_to(src)).replace("\\", "/")
            if p.is_file() and rel != "mimetype":
                z.write(p, rel, compress_type=zipfile.ZIP_DEFLATED)
    tmp.replace(dst)
    return dst
