"""Window titles go into AppleScript string literals through one escaper, so a title with a backslash or a
double quote still makes a script that compiles and names the same window."""

import shutil
import subprocess
import sys
import unittest

from bookcap.books_queue import applescript_string as queue_escaper
from bookcap.capture.macos import overlay_script
from bookcap.util import applescript_string

TITLES = ["Notes\\", 'A "Quoted" Title', 'Ends with \\"', "Plain"]


class AppleScriptEscaping(unittest.TestCase):
    def test_one_escaper(self):
        self.assertIs(queue_escaper, applescript_string)

    def test_overlay_script_escapes_the_title(self):
        s = overlay_script("Books", 'Notes\\ "x"')
        self.assertIn('window "Notes\\\\ \\"x\\""', s)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("osacompile"), "needs macOS osacompile")
    def test_overlay_script_compiles_for_awkward_titles(self):
        for t in TITLES:
            r = subprocess.run(
                ["osacompile", "-o", "/dev/null", "-e", overlay_script("Books", t)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(r.returncode, 0, (t, r.stderr))


if __name__ == "__main__":
    unittest.main()
