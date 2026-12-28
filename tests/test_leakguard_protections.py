"""Leak guard: file types, disguised files, exports, credentials, personal paths, authors and the whole history.
Every secret here is made up and put together at run time, so this file holds none."""

from __future__ import annotations

import os
import subprocess
import sys

from tests.helpers import TempWorkspace
from tests.test_gitignore_sync import ROOT, guard
from tests.test_pipeline_batch import GuardedRepo


def refused(name: str, data: bytes | str = b"x = 1\n") -> list[str]:
    return guard.check([(name, data.encode() if isinstance(data, str) else data)])


class Files(TempWorkspace):
    def setUp(self):
        super().setUp()
        (self.tmp / "guard").mkdir()
        old, guard.GUARD_DIR = guard.GUARD_DIR, self.tmp / "guard"  # not this machine's own lists
        self.addCleanup(setattr, guard, "GUARD_DIR", old)

    def test_books_and_exports_in_any_format(self):
        for name in (
            "novel.txt", "novel.kfx", "novel.fb2", "chapter1.xhtml", "saved page.html", "talk.srt", "listen.m4b",
            "scan.jp2", "photo.avif", "books.tar.xz", "library.parquet", "BKLibrary.sqlite3", "Books.plist",
            "loan.acsm", "NOVEL.TXT",
        ):  # fmt: skip
            with self.subTest(name):
                self.assertIn("is never committed", " ".join(refused(name)))
        for name in guard.ALLOW_DATA_FILES:
            self.assertEqual(refused(name), [])
        self.assertTrue(refused("other/requirements.txt"))  # the exception is that path, not that name

    def test_credential_files_by_name(self):
        for name in (
            "id_ed25519", "keys/id_rsa", ".netrc", "home/.aws/config", ".ssh/known_hosts", "service_account.py",
            "service-account-key", "cookies", "store.jks", "vault.kdbx", ".npmrc", "My Clippings.md",
        ):  # fmt: skip
            with self.subTest(name):
                self.assertTrue(refused(name))
        for name in ("docs/cookie-notes.md", "bookcap/identity.py", "tests/test_accounts.py"):
            self.assertEqual(refused(name), [])

    def test_a_renamed_file_is_known_by_its_content(self):
        for data, what in (
            (b"\x1f\x8b\x08" + b"a" * 9, "gzip"),
            (b"7z\xbc\xaf\x27\x1c", "7-Zip"),
            (b"Rar!\x1a\x07", "RAR"),
            (b"bplist00", "property list"),
            (b"RIFF\x10\x10\x10\x10WEBP", "WebP"),
            (b"{\\rtf1 text}", "RTF"),
        ):
            with self.subTest(what):
                self.assertIn(what, " ".join(refused("docs/notes.md", data)))

    def test_a_docs_image_must_be_an_image_without_private_text(self):
        png = b"\x89PNG\r\n\x1a\n"
        self.assertEqual(refused("docs/img/demo.png", png), [])
        self.assertIn("not a .png image", " ".join(refused("docs/img/demo.png", b"%PDF-1.4 a book")))
        self.assertIn("not a .jpg image", " ".join(refused("docs/img/demo.jpg", png)))
        (self.tmp / "guard" / "denylist.txt").write_text("private person\n")
        got = refused("docs/img/demo.png", png + b"tEXtAuthor\0Private Person")
        self.assertIn("denylisted string", " ".join(got))

    def test_exported_book_text_under_an_ordinary_name(self):
        head = '---\ntitle: "Demo"\ndoc_type: "book_full_text"\n---\n'
        self.assertIn("made by this tool", " ".join(refused("docs/chapter.md", head + "Text.\n")))
        clip = "Demo (A. Tester)\n- Your Highlight on page 3 | Added on Monday\n\nText.\n==========\n"
        self.assertIn("Kindle", " ".join(refused("docs/quotes.md", clip)))
        mark = "\u27e6PDF {0} \u00b7 p. {0}\u27e7 Text.\n"
        self.assertEqual(refused("docs/format.md", "".join(mark.format(n) for n in range(1, 11))), [])
        self.assertIn(
            "page markers", " ".join(refused("docs/format.md", "".join(mark.format(n) for n in range(1, 60))))
        )

    def test_secrets(self):
        a = "aB3" * 20
        for secret in (
            "glpat-" + a[:24],
            "pypi-" + a,
            "SG." + a[:22] + "." + a[:43],
            "1//0" + a[:40],
            ".".join(("eyJ" + a[:20], "eyJ" + a[:20], a[:30])),
            "https://reader:" + "s3cretpass" + "@example.org/feed",
        ):
            with self.subTest(secret[:6]):
                self.assertIn("looks like a secret", " ".join(refused("conf.py", f'VALUE = "{secret}"\n')))
        for fine in ("https://example.org:8080/a@b", "http://localhost:8000/", "sg.example.org"):
            self.assertEqual(refused("conf.py", f'VALUE = "{fine}"\n'), [])

    def test_paths_and_links_that_name_a_person_or_a_private_file(self):
        home, drive = "/Users/", "https://drive.google" + ".com/file/d/"
        for text in (home + "pat.reader/Books", "/home" + "/patreader/books", "C:\\Users" + "\\Pat\\Books"):
            with self.subTest(text):
                self.assertIn("home folder", " ".join(refused("docs/setup.md", text)))
        self.assertIn("Google Drive", " ".join(refused("docs/setup.md", drive + "1" + "aB3x" * 8 + "/view")))
        for text in ("~/Books", home + "you/Books", home + "<name>/Books", drive + "FILE_ID"):
            self.assertEqual(refused("docs/setup.md", text), [])


class History(GuardedRepo):
    def guard(self, *args) -> tuple[int, str]:
        r = subprocess.run(
            [sys.executable, "-I", str(ROOT / "tools/check_no_content.py"), *args],
            cwd=self.repo,
            capture_output=True,
            text=True,
            env=dict(os.environ, BOOKCAP_HOME=str(self.tmp / "ws")),
        )
        return r.returncode, r.stdout + r.stderr

    def deny(self, text: str):
        d = self.tmp / "ws" / "leakguard"
        d.mkdir(parents=True, exist_ok=True)
        (d / "denylist.txt").write_text(text + "\n")

    def test_a_file_removed_long_ago_is_still_found(self):
        self.commit({"ok.py": b"x = 1\n"})
        self.assertEqual(self.guard("--history")[0], 0)
        self.commit({"book.pdf": b"%PDF-1.4"})
        self.commit(remove=["book.pdf"])
        self.assertEqual(self.guard("--all")[0], 0)  # the files there now are clean
        code, out = self.guard("--history")
        self.assertEqual(code, 1)
        self.assertIn("book.pdf", out)

    def test_a_partial_history_is_not_a_pass(self):
        self.commit({"book.pdf": b"%PDF-1.4"})
        self.commit(remove=["book.pdf"])
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", "--depth", "1", self.repo.as_uri(), str(clone)], check=True)
        self.repo = clone
        code, out = self.guard("--history")
        self.assertEqual(code, 1)
        self.assertIn("shallow", out)

    def test_the_same_content_under_a_refused_name(self):
        """Each content was checked once, under the first name it had."""
        first = self.commit({"notes.md": b"chapter notes\n"})
        self.git("mv", "notes.md", "AI Summary - Demo.md")
        tip = self.commit(msg="rename")
        self.git("mv", "AI Summary - Demo.md", "notes.md")
        back = self.commit(msg="rename back")
        self.assertIn("AI Summary", self.guard("--history")[1])
        self.assertEqual(self.push(back)[0], 1)
        self.assertEqual(self.push(tip, remote=first)[0], 1)

    def test_a_denylisted_author_or_tag_message(self):
        self.commit({"ok.py": b"x = 1\n"})
        self.git("config", "user.email", "pat@work.example")
        tip = self.commit({"b.py": b"y = 1\n"})
        self.assertEqual(self.push(tip)[0], 0)
        self.git("tag", "-a", "v1", "-m", "for the Secret Project")
        tag = self.git("rev-parse", "v1")
        self.assertEqual(self.push(tag, ref="refs/tags/v1")[0], 0)
        self.deny("pat@work.example")
        for code, out in (self.push(tip), self.guard("--history")):
            self.assertEqual(code, 1)
            self.assertIn("author or committer is on the denylist", out)
        self.deny("secret project")
        code, out = self.push(tag, ref="refs/tags/v1")
        self.assertEqual(code, 1)
        self.assertIn("tag refs/tags/v1", out)
