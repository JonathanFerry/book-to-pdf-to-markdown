"""The library scripts explain a missing input or a wrong command line instead of ending in a traceback."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "contrib" / "library"


class ContribUsage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name)
        (ws / "library.toml").write_text(f'cache = "{ws}/cache"\ndrive_library = "{ws}/nope"\n', encoding="utf-8")
        self.env = {**os.environ, "BOOKCAP_HOME": str(ws)}

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, name, *args):
        r = subprocess.run(
            [sys.executable, str(LIB / name), *args], capture_output=True, text=True, env=self.env, timeout=60
        )
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotEqual(r.returncode, 0)
        return r.stderr

    def test_page_and_check_without_arguments(self):
        self.assertIn("usage: page.py BOOK_ID PAGE", self.run_script("page.py"))
        self.assertIn("usage: page.py BOOK_ID PAGE", self.run_script("page.py", "glass-orchard", "twelve"))
        self.assertIn("usage: check.py BOOK_ID PAGE", self.run_script("check.py", "glass-orchard", "12"))

    def test_highlight_scripts_without_arguments(self):
        """Four highlight scripts ended in "ValueError: not enough values to unpack"."""
        for name in ("extract_books.py", "verify_books.py", "new_book_checks.py", "build_writeups.py"):
            with self.subTest(name=name):
                r = subprocess.run(
                    [sys.executable, "-I", str(LIB.parent / "highlights" / name)],
                    capture_output=True,
                    text=True,
                    env=self.env,
                    timeout=60,
                )
                self.assertNotIn("Traceback", r.stderr)
                self.assertNotEqual(r.returncode, 0)
                self.assertTrue(r.stderr.startswith(f"usage: python3 -I {name} <"), r.stderr)

    def test_build_library_without_openpyxl(self):
        """It ended in a ModuleNotFoundError traceback."""
        script = LIB / "build_library.py"
        (Path(self.env["BOOKCAP_HOME"]) / "books").mkdir()
        code = f"import runpy, sys; sys.modules['openpyxl'] = None; sys.argv = [{str(script)!r}]; runpy.run_path(sys.argv[0], run_name='__main__')"  # fmt: skip
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pip install -r requirements-optional.txt", r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)

    def test_master_before_any_build(self):
        self.assertIn("run build_library.py first", self.run_script("build_master.py"))


if __name__ == "__main__":
    unittest.main()
