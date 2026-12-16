"""Every file type the leak guard refuses is also ignored by Git, so an accident shows up as an ignored
file rather than a refused commit."""

import importlib.util
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("guard", ROOT / "tools" / "check_no_content.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


@unittest.skipUnless(shutil.which("git") and (ROOT / ".git").exists(), "needs a git checkout")
class GitignoreSync(unittest.TestCase):
    def ignored(self, path: str) -> bool:
        r = subprocess.run(
            ["git", "-c", "core.excludesFile=/dev/null", "check-ignore", "-q", "--no-index", path],
            cwd=ROOT,
            capture_output=True,
        )
        return r.returncode == 0

    def test_every_forbidden_extension_is_ignored(self):
        missing = [ext for ext in sorted(guard.FORBIDDEN_EXT) if not self.ignored(f"some/dir/sample{ext}")]
        self.assertEqual(missing, [])

    def test_allowed_data_files_are_not_ignored_and_others_are(self):
        for path in guard.ALLOW_DATA_FILES:
            self.assertFalse(self.ignored(path), path)
            self.assertIn(Path(path).suffix, guard.FORBIDDEN_EXT, path)  # an allow entry is an exception to a refusal
        negations = [
            ln[1:] for ln in (ROOT / ".gitignore").read_text().splitlines() if ln.startswith("!") and "*" not in ln
        ]
        self.assertEqual(sorted(negations), sorted(guard.ALLOW_DATA_FILES))
        for path in ("highlights_export.json", "exports/goodreads_library_export.csv", "reading.tsv", "list.ods"):
            self.assertTrue(self.ignored(path), path)

    def test_workspace_files_at_the_root_are_ignored(self):
        for p in ("config.toml", "library.toml", "inventory.csv", "review.html", "workspace/x", "captures/x"):
            self.assertTrue(self.ignored(p), p)

    def test_no_tracked_file_is_ignored(self):
        r = subprocess.run(
            ["git", "-c", "core.excludesFile=/dev/null", "ls-files", "-ci", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(r.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
