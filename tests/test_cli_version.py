"""`bin/bookcap --version` and CITATION.cff say the version, and the contrib library build answers `--help` without reading a
workspace or a spreadsheet."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bookcap import cli
from bookcap.config import REPO_ROOT


class Versions(unittest.TestCase):
    def test_version(self):
        from bookcap import __version__

        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as e:
            cli.main(["--version"])
        self.assertEqual(e.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"bookcap {__version__}")

    def test_citation_names_the_version(self):
        from bookcap import __version__

        self.assertIn(f'version: "{__version__}"', (REPO_ROOT / "CITATION.cff").read_text(encoding="utf-8"))

    def test_build_library_help(self):
        """`--help` prints the usage and does nothing else (no workspace or spreadsheet needed)."""
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(
                [sys.executable, str(REPO_ROOT / "contrib" / "library" / "build_library.py"), "--help"],
                capture_output=True,
                text=True,
                timeout=120,
                env={"BOOKCAP_HOME": str(Path(td) / "none"), "PATH": "/usr/bin:/bin"},
            )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("usage: build_library.py", r.stdout)
        self.assertNotIn("openpyxl", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
