"""contrib/highlights: the refresh's inputs come from library.toml or flags and are reported clearly when absent,
and a note's `extracted:` date is the day its content was extracted. Invented paths and text only."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HL = REPO / "contrib" / "highlights"
sys.path.insert(0, str(HL))
import extracted_date  # noqa: E402

NOTE = "---\ntitle: The Glass Orchard\nsource: apple_books\nextracted:\n---\n\n# The Glass Orchard\n\nA highlight.\n"


class ExtractedDate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.installed = Path(self.tmp.name) / "The Glass Orchard.md"

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_note_gets_today(self):
        self.assertIn("\nextracted: 2027-01-05\n", extracted_date.stamp(NOTE, self.installed, today="2027-01-05"))

    def test_unchanged_note_keeps_its_date(self):
        self.installed.write_text(extracted_date.stamp(NOTE, self.installed, today="2026-11-21"), encoding="utf-8")
        again = extracted_date.stamp(NOTE, self.installed, today="2027-01-05")
        self.assertEqual(again, self.installed.read_text(encoding="utf-8"))  # byte-identical: not "changed"

    def test_changed_note_gets_today(self):
        self.installed.write_text(extracted_date.stamp(NOTE, self.installed, today="2026-11-21"), encoding="utf-8")
        changed = extracted_date.stamp(NOTE + "\nAnother highlight.\n", self.installed, today="2027-01-05")
        self.assertIn("\nextracted: 2027-01-05\n", changed)


class RefreshInputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        self.backup = self.ws / "backup"
        for sub in ("AEAnnotation", "BKLibrary", "books"):
            (self.backup / sub).mkdir(parents=True)
        xlsx = self.ws / "notes" / "source" / "booklist-2027-01-01" / "Book List.xlsx"
        xlsx.parent.mkdir(parents=True)
        xlsx.write_bytes(b"")  # only its presence is checked before the inputs below
        self.env = {**os.environ, "BOOKCAP_HOME": str(self.ws)}

    def tearDown(self):
        self.tmp.cleanup()

    def refresh(self, *args, toml=""):
        (self.ws / "library.toml").write_text(toml, encoding="utf-8")
        return subprocess.run(
            [
                sys.executable,
                "-I",
                str(HL / "refresh_highlights.py"),
                str(self.backup),
                "--work",
                str(self.ws / "w"),
                *args,
            ],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
        )

    def test_not_a_backup(self):
        self.backup = self.ws  # a folder without AEAnnotation/ and BKLibrary/
        r = self.refresh()
        self.assertIn("is not an Apple Books backup", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_inventory(self):
        r = self.refresh()
        self.assertIn("Apple Books inventory export not found", r.stderr)
        self.assertIn("inventory_csv", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_configured_optional_input_that_is_missing(self):
        (self.ws / "inventory.csv").write_text("tab,entry_id,title_line,category,state,words\n", encoding="utf-8")
        r = self.refresh(
            toml=f'inventory_csv = "{self.ws}/inventory.csv"\nimage_highlight_rows = "{self.ws}/nope.tsv"\n'
        )
        self.assertIn(f"{self.ws}/nope.tsv not found (set by library.toml image_highlight_rows)", r.stderr)
        r = self.refresh(
            "--toc-baseline", str(self.ws / "gone.json"), toml=f'inventory_csv = "{self.ws}/inventory.csv"\n'
        )
        self.assertIn("gone.json not found (set by --toc-baseline)", r.stderr)

    def test_inventory_with_wrong_columns(self):
        bad = self.ws / "inventory.csv"
        bad.write_text("title,words\nThe Glass Orchard,10\n", encoding="utf-8")
        r = subprocess.run(
            [sys.executable, "-I", str(HL / "inventory_ibooks.py"), "a.sqlite", "b.sqlite", str(bad), "out.json"],
            capture_output=True,
            text=True,
            env=self.env,
        )
        self.assertIn("missing column(s) category, entry_id, state, tab, title_line", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_inventory_with_a_non_integer_entry_id_or_missing_arguments(self):
        bad = self.ws / "inventory.csv"
        bad.write_text(
            "tab,entry_id,title_line,category,state,words\nTab 1,12a,The Glass Orchard,Fiction,read,10\n",
            encoding="utf-8",
        )
        hl = str(HL / "inventory_ibooks.py")
        r = subprocess.run(
            [sys.executable, "-I", hl, "a.sqlite", "b.sqlite", str(bad), "out.json"],
            capture_output=True,
            text=True,
            env=self.env,
        )
        self.assertIn("entry_id and words must be whole numbers (rows with entry_id '12a')", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        r = subprocess.run([sys.executable, "-I", hl, "a.sqlite"], capture_output=True, text=True, env=self.env)
        self.assertIn("usage: inventory_ibooks.py", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
