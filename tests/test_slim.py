"""contrib/library/slim.py (dry runs only): a book is slimmed only when it is finished and the Drive copy has
the same SHA-256, not merely the same size; --apply with nothing selected refuses instead of claiming to trash."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SLIM = REPO / "contrib" / "library" / "slim.py"


class Slim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name)
        self.drive = ws / "drive"
        self.drive.mkdir()
        (ws / "library.toml").write_text(f'drive_pdfs = "{self.drive}"\ncache = "{ws}/cache"\n', encoding="utf-8")
        self.books = ws / "books"
        self.env = {**os.environ, "BOOKCAP_HOME": str(ws)}
        self.env.pop("LIBRARY_WORKSPACE", None)
        self.pdf = self.book("glass-orchard-0000aaaa", "PDF_READY")

    def tearDown(self):
        self.tmp.cleanup()

    def book(self, rec, state):
        d = self.books / rec / "output"
        d.mkdir(parents=True)
        pdf = d / "The Glass Orchard by A. Author.pdf"
        pdf.write_bytes(b"%PDF-1.7 invented " + rec.encode() + bytes(range(256)) * 4)
        (d.parent / "manifest.json").write_text(json.dumps({"state": state, "pdf": {"path": str(pdf)}}))
        return pdf

    def slim(self, *args):
        return subprocess.run(
            [sys.executable, str(SLIM), *args], capture_output=True, text=True, env=self.env, timeout=60
        )

    def test_same_size_other_file_is_not_the_book(self):
        data = bytearray(self.pdf.read_bytes())
        data[-1] ^= 0xFF  # same size, different content
        (self.drive / "Some Other Book.pdf").write_bytes(bytes(data))
        out = self.slim().stdout
        self.assertIn("glass-orchard-0000aaaa: SHA-256 differs from Drive copy Some Other Book.pdf", out)
        self.assertIn("total would go: 0.00 GB", out)
        self.assertIn("->  Some Other Book.pdf", self.slim("--size-only").stdout)  # the old, size-only match

    def test_identical_drive_copy_is_accepted(self):
        (self.drive / "The Glass Orchard by A. Author.pdf").write_bytes(self.pdf.read_bytes())
        self.assertIn("glass-orchard-0000aaaa  ->  The Glass Orchard by A. Author.pdf", self.slim().stdout)
        self.assertEqual(self.slim("--verify").returncode, 0)  # the old flag is still accepted

    def test_unfinished_book_is_never_slimmed(self):
        pdf = self.book("lantern-river-0000bbbb", "FAILED")
        (self.drive / "Lantern River.pdf").write_bytes(pdf.read_bytes())
        self.assertIn("lantern-river-0000bbbb: not finished (state FAILED)", self.slim().stdout)

    def test_apply_with_nothing_selected_refuses(self):
        r = self.slim("--apply")
        self.assertEqual(r.returncode, 2)
        self.assertIn("nothing was trashed", r.stderr)
        self.assertNotIn("total trashed", r.stdout)


if __name__ == "__main__":
    unittest.main()
