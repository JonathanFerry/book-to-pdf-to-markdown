"""bin/bookcap picks an interpreter that can import bookcap, with or without the repo's .venv."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class BinLauncher(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # a checkout without .venv: the launcher scripts plus the package, linked in
        self.root = self.tmp / "checkout"
        (self.root / "bin").mkdir(parents=True)
        for name in ("bookcap", "pick-python.sh"):
            shutil.copy2(REPO / "bin" / name, self.root / "bin" / name)
        (self.root / "bookcap").symlink_to(REPO / "bookcap")
        self.path_dir = self.tmp / "path"
        self.path_dir.mkdir()

    def run_bookcap(self, python3: Path | None, **env_extra) -> subprocess.CompletedProcess:
        if python3 is not None:  # a wrapper, not a symlink: a venv's python needs its own path to find the venv
            w = self.path_dir / "python3"
            w.write_text(f'#!/bin/sh\nexec "{python3}" "$@"\n')
            w.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "BOOKCAP_PYTHON", "PYTHONPATH")}
        env["PATH"] = f"{self.path_dir}:/usr/bin:/bin"
        env.update(env_extra)
        return subprocess.run(
            ["bash", str(self.root / "bin" / "bookcap"), "--help"], env=env, capture_output=True, text=True
        )

    def test_python3_that_can_import_bookcap_is_used(self):
        r = self.run_bookcap(Path(sys.executable))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("usage: bookcap", r.stdout)

    def test_bookcap_python_wins(self):
        r = self.run_bookcap(None, BOOKCAP_PYTHON=sys.executable)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_clear_error_when_no_interpreter_can_import_it(self):
        stub = self.tmp / "stub-python"
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
        r = self.run_bookcap(stub)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no Python 3.12+ that can import bookcap", r.stderr)
        self.assertIn("-m venv", r.stderr)


if __name__ == "__main__":
    unittest.main()
