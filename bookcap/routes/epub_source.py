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

import os
import posixpath
import re
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from ..util import BookcapError, Skip, run

# Largest EPUB member read into memory. A real book's largest file (a full-page image, a long chapter)
# is a few megabytes; a member past this is a damaged or hostile file, not a book.
MAX_MEMBER_BYTES = 256 * 1024 * 1024

FONT_OBFUSCATION = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
BLOCK = {
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "blockquote",
    "dt",
    "dd",
    "figcaption",
    "caption",
    "td",
    "th",
    "pre",
    "div",
    "section",
    "aside",
}
NS = {
    "opf": "http://www.idpf.org/2007/opf",
    "c": "urn:oasis:names:tc:opendocument:xmlns:container",
    "ncx": "http://www.daisy.org/z3986/2005/ncx/",
    "xhtml": "http://www.w3.org/1999/xhtml",
    "dc": "http://purl.org/dc/elements/1.1/",
    "enc": "http://www.w3.org/2001/04/xmlenc#",
}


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
            size = self.zip.getinfo(name).file_size  # zipfile never reads past the size recorded here
            if size > MAX_MEMBER_BYTES:
                raise BookcapError(f"EPUB member {name} is {size:,} bytes (limit {MAX_MEMBER_BYTES:,})")
            return self.zip.read(name)
        root = self.path.resolve()
        f = (root / name).resolve()
        if not f.is_relative_to(root):
            raise BookcapError(f"EPUB member {name} points outside the EPUB folder")
        if not f.is_file():
            raise KeyError(f"there is no item named {name!r} in the EPUB folder")  # as zipfile says
        size = f.stat().st_size
        if size > MAX_MEMBER_BYTES:
            raise BookcapError(f"EPUB member {name} is {size:,} bytes (limit {MAX_MEMBER_BYTES:,})")
        return f.read_bytes()

    def close(self) -> None:
        if self.zip:
            self.zip.close()


class _Text(HTMLParser):
    def __init__(self, anchors: dict[str, list[str]] | None = None):
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.cur: list[str] = []
        self.tag_stack: list[str] = []
        self.skip = 0
        self.anchors = anchors or {}  # element id -> print page labels (two for a blank page)
        self.marks: list[list] = []  # [block index, char offset in that block, label]
        self._page_pending: list[tuple[int, str]] = []
        self.found: set[str] = set()

    def _norm_len(self) -> int:
        return len(re.sub(r"\s+", " ", "".join(self.cur)).lstrip())

    def _flush(self, tag="p"):
        t = re.sub(r"\s+", " ", "".join(self.cur)).strip()
        if t:
            for off, lab in self._page_pending:
                self.marks.append([len(self.blocks), min(off, len(t)), lab])
            self._page_pending = []
            self.blocks.append((tag, t))
        # with no text yet, pending page marks carry over to the next block (offset 0)
        else:
            self._page_pending = [(0, lab) for _, lab in self._page_pending]
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if self.anchors:
            el_id = dict(attrs).get("id")
            if el_id in self.anchors:
                self.found.add(el_id)
                if tag in BLOCK:
                    self._flush(self.tag_stack[-1] if self.tag_stack else "p")
                for lab in self.anchors[el_id]:
                    self._page_pending.append((self._norm_len(), lab))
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
        for _, lab in self._page_pending:  # a page break after the last text of the file
            self.marks.append([max(0, len(self.blocks) - 1), len(self.blocks[-1][1]) if self.blocks else 0, lab])
        self._page_pending = []


def _resolve(base: str, href: str) -> str:
    """The zip member an EPUB href names, relative to `base`. Hrefs are URLs: "chapter%201.xhtml" names
    the file "chapter 1.xhtml" (spaces and non-ASCII names are percent-encoded)."""
    return posixpath.normpath(posixpath.join(base, unquote(href)))


def _rootfile(container: ET.Element) -> str:
    """Where container.xml says the package document is."""
    el = container.find(".//c:rootfile", NS)
    where = el.get("full-path") if el is not None else None
    if not where:
        raise BookcapError("this EPUB's META-INF/container.xml names no package document: it is not a complete EPUB")
    return where


def _part(opf: ET.Element, name: str) -> ET.Element:
    """A part every package document has: its metadata, manifest or spine."""
    el = opf.find(f"opf:{name}", NS)
    if el is None:
        raise BookcapError(f"this EPUB's package document has no {name}: it is not a complete EPUB")
    return el


def _href(item: ET.Element) -> str:
    href = item.get("href")
    if href is None:
        raise BookcapError(f"this EPUB's manifest gives no file for its item {item.get('id')!r}")
    return href


def inspect_epub(path: Path) -> dict:
    r = EpubReader(path)
    try:
        names = r.names()
        if "META-INF/container.xml" not in names:
            what = "folder" if r.zip is None else "file"
            raise BookcapError(
                f"this EPUB {what} has no META-INF/container.xml, the file that says where the book's contents "
                f"are: it is not a complete EPUB"
                + (
                    " (an unpacked EPUB folder holds mimetype, META-INF/ and the content folder)"
                    if r.zip is None
                    else ""
                )
            )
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
        rootfile = _rootfile(cont)
        opf = ET.fromstring(r.read(rootfile))
        base = posixpath.dirname(rootfile)
        manifest = {it.get("id"): it for it in _part(opf, "manifest")}
        spine = []
        missing = []
        for ref in _part(opf, "spine"):
            item = manifest.get(ref.get("idref"))
            if item is None:
                missing.append(ref.get("idref"))
                continue
            href = _resolve(base, _href(item))
            if href not in names:
                missing.append(href)
            spine.append({"idref": ref.get("idref"), "href": href, "linear": ref.get("linear", "yes")})
        md = _part(opf, "metadata")
        title = (md.findtext("dc:title", default="", namespaces=NS) or "").strip()
        creator = (md.findtext("dc:creator", default="", namespaces=NS) or "").strip()
        toc = _toc_targets(r, opf, manifest, base, names)
        spine_hrefs = {s["href"] for s in spine}
        unresolved = [t for t in toc if t not in spine_hrefs]
        return {
            "rootfile": rootfile,
            "spine": spine,
            "missing": missing,
            "title": title,
            "creator": creator,
            "toc_entries": len(toc),
            "toc_unresolved": unresolved[:50],
        }
    except (KeyError, ET.ParseError, AttributeError) as e:
        raise BookcapError(f"EPUB structure is unreadable: {e}") from e
    finally:
        r.close()


def _toc_targets(r, opf, manifest, base, names) -> list[str]:
    out = []
    nav = next((it for it in manifest.values() if "nav" in (it.get("properties") or "").split()), None)
    if nav is not None:
        href = _resolve(base, _href(nav))
        doc = r.read(href).decode("utf-8", errors="replace")
        for m in re.finditer(r'<a[^>]+href="([^"#]+)', doc):
            out.append(_resolve(posixpath.dirname(href), m.group(1)))
        return out
    ncx_id = _part(opf, "spine").get("toc")
    if ncx_id and ncx_id in manifest:
        href = _resolve(base, _href(manifest[ncx_id]))
        ncx = ET.fromstring(r.read(href))
        for c in ncx.iter("{http://www.daisy.org/z3986/2005/ncx/}content"):
            src = c.get("src", "").split("#")[0]
            out.append(_resolve(posixpath.dirname(href), src))
    return out


def spine_text(path: Path, spine: list[dict], page_map: dict | None = None):
    """Block text per spine item. With a print page map, also returns each item's page marks
    ([block, offset, label]) and the number of map targets found in the files."""
    r = EpubReader(path)
    by_file: dict[str, dict[str, list[str]]] = {}
    for t in (page_map or {}).get("targets", []):
        by_file.setdefault(t["href"], {}).setdefault(t["id"], []).append(t["label"])
    try:
        out, marks, found = [], [], 0
        for s in spine:
            p = _Text(by_file.get(s["href"]))
            p.feed(r.read(s["href"]).decode("utf-8", errors="replace"))
            p.close()
            out.append(p.blocks)
            marks.append(p.marks)
            found += sum(len(by_file[s["href"]][i]) for i in p.found)
        if page_map is None:
            return out
        return out, marks, found
    finally:
        r.close()


ROMAN = re.compile(r"^[ivxlcdm]+$", re.I)


def print_page_map(path: Path) -> dict:
    """The publisher's print page map (EPUB 3 nav page-list, or the NCX pageList): one target per
    printed page, pointing at an anchor in the text. Reports whether it is complete enough to be the
    book's citation scheme: every target is an anchor in a spine file, and the arabic labels run
    without gaps or repeats (roman front matter may precede them)."""
    r = EpubReader(path)
    try:
        names = r.names()
        cont = ET.fromstring(r.read("META-INF/container.xml"))
        rootfile = _rootfile(cont)
        opf = ET.fromstring(r.read(rootfile))
        base = posixpath.dirname(rootfile)
        manifest = {it.get("id"): it for it in _part(opf, "manifest")}
        raw: list[tuple[str, str]] = []
        source = None
        nav = next((it for it in manifest.values() if "nav" in (it.get("properties") or "").split()), None)
        if nav is not None:
            href = _resolve(base, _href(nav))
            doc = r.read(href).decode("utf-8", errors="replace")
            m = re.search(r'<nav\b[^>]*epub:type="[^"]*\bpage-list\b[^"]*"[^>]*>(.*?)</nav>', doc, re.S)
            if m:
                source = "nav page-list"
                for a in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', m.group(1), re.S):
                    raw.append(
                        (
                            _resolve(posixpath.dirname(href), a.group(1).split("#")[0])
                            + "#"
                            + (a.group(1).split("#", 1)[1] if "#" in a.group(1) else ""),
                            re.sub(r"<[^>]+>|\s+", "", a.group(2)),
                        )
                    )
        if not raw:
            ncx_id = _part(opf, "spine").get("toc")
            if ncx_id and ncx_id in manifest:
                href = _resolve(base, _href(manifest[ncx_id]))
                ncx = ET.fromstring(r.read(href))
                q = "{http://www.daisy.org/z3986/2005/ncx/}"
                for pt in ncx.iter(q + "pageTarget"):
                    content = pt.find(q + "content")
                    src = (content.get("src") or "") if content is not None else ""
                    lab = "".join((pt.findtext(f"{q}navLabel/{q}text") or "").split())
                    raw.append(
                        (
                            _resolve(posixpath.dirname(href), src.split("#")[0])
                            + "#"
                            + (src.split("#", 1)[1] if "#" in src else ""),
                            lab,
                        )
                    )
                if raw:
                    source = "ncx pageList"
    except (KeyError, ET.ParseError, AttributeError):
        return {"present": False, "complete": False, "targets": [], "problems": ["page map unreadable"]}
    finally:
        r.close()
    targets, problems = [], []
    for ref, lab in raw:
        f, _, frag = ref.partition("#")
        if f not in names or not frag:
            problems.append(f"target {lab!r} does not point at an anchor in the book ({ref})")
            continue
        targets.append({"href": f, "id": frag, "label": lab})
    # A single skipped number is a blank printed page (the verso before a chapter): it is given the
    # same position as the page after it. Anything else is a gap the map cannot account for.
    blank, filled, last = [], [], None
    for t in targets:
        if t["label"].isdigit():
            n = int(t["label"])
            if last is not None and n == last + 2:
                blank.append(n - 1)
                filled.append({**t, "label": str(n - 1)})
            elif last is not None and n != last + 1:
                problems.append(f"page {n} follows page {last}")
            last = n
        filled.append(t)
    targets = filled
    arabic = [int(t["label"]) for t in targets if t["label"].isdigit()]
    odd = [t["label"] for t in targets if not t["label"].isdigit() and not ROMAN.match(t["label"])]
    if odd:
        problems.append(f"{len(odd)} label(s) are neither arabic nor roman, e.g. {odd[:3]}")
    if raw and len(arabic) < 10:
        problems.append(f"only {len(arabic)} arabic page number(s); citing printed pages needs at least 10")
    complete = bool(len(arabic) >= 10 and not problems)
    return {
        "present": bool(raw),
        "source": source,
        "complete": complete,
        "targets": targets,
        "count": len(raw),
        "arabic": [arabic[0], arabic[-1]] if arabic else None,
        "blank_pages": blank,
        "problems": problems[:20],
    }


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
    packed in the standard order (mimetype first, stored). A member that resolves outside the folder (a
    symlink pointing elsewhere) is refused, as EpubReader.read refuses it."""
    from ..util import atomic_copy, fsync_dir

    if src.is_file():
        atomic_copy(src, dst)
        return dst
    root = src.resolve()

    def member(p: Path) -> Path:
        f = p.resolve()
        if not f.is_relative_to(root):
            raise BookcapError(f"EPUB member {p.relative_to(src)} points outside the EPUB folder")
        return f

    tmp = dst.with_name(f".{dst.name}.tmp")
    try:
        with open(tmp, "wb") as fh:
            with zipfile.ZipFile(fh, "w") as z:
                z.write(member(src / "mimetype"), "mimetype", compress_type=zipfile.ZIP_STORED)
                for p in sorted(src.rglob("*")):
                    rel = str(p.relative_to(src)).replace("\\", "/")
                    if p.is_file() and rel != "mimetype":
                        z.write(member(p), rel, compress_type=zipfile.ZIP_DEFLATED)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(dst)
        fsync_dir(dst.parent)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dst
