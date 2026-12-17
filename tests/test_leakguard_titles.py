"""Leak guard: reading-list titles are caught in any spelling a commit is likely to use.
Invented titles only."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "guard", Path(__file__).resolve().parent.parent / "tools" / "check_no_content.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

TITLES = sorted(
    {guard.norm(t).strip() for t in ["The Orchard Ledger", "Salt and Lanterns", "The Wren\u2019s Almanac"]},
    key=len,
    reverse=True,
)


class TitleMatching(unittest.TestCase):
    def test_plain_case_and_line_break(self):
        self.assertTrue(guard.title_hits("Rebuilt the orchard\n    # ledger index", TITLES))
        self.assertTrue(guard.title_hits("Fixed SALT AND LANTERNS p. 12", TITLES))

    def test_slug_and_underscore(self):
        self.assertTrue(guard.title_hits("redo the-orchard-ledger --stage ocr", TITLES))
        self.assertTrue(guard.title_hits("def test_salt_and_lanterns_links():", TITLES))

    def test_camel_case(self):
        self.assertTrue(guard.title_hits("class TheOrchardLedger:", TITLES))
        self.assertTrue(guard.title_hits("def theOrchardLedger():", TITLES))
        self.assertTrue(guard.title_hits("SaltAndLanterns.md", TITLES))

    def test_dotted(self):
        self.assertTrue(guard.title_hits("path = 'the.orchard.ledger'", TITLES))
        self.assertTrue(guard.title_hits("Salt.And.Lanterns", TITLES))

    def test_straight_and_curly_apostrophes(self):
        self.assertTrue(guard.title_hits("The Wren's Almanac", TITLES))  # straight, the list has a curly one
        self.assertTrue(guard.title_hits("The Wren\u2019s Almanac", TITLES))
        self.assertTrue(guard.title_hits("the-wrens-almanac", TITLES))
        straight = sorted({guard.norm("The Wren's Almanac").strip()})
        self.assertTrue(guard.title_hits("The Wren\u2019s Almanac", straight))  # and the other way round

    def test_camel_case_file_name_is_refused(self):
        self.assertTrue(guard.path_problems("name", "notes/TheOrchardLedger.md", set(), TITLES))

    def test_no_partial_word_match(self):
        self.assertEqual(guard.title_hits("the orchard ledgers were saltier", TITLES), [])
        self.assertEqual(guard.title_hits("Book 12 p. 40", TITLES), [])
        self.assertEqual(guard.title_hits("TheOrchardLedgers", TITLES), [])
        self.assertEqual(guard.title_hits("the wren almanac", TITLES), [])


class FingerprintRoots(unittest.TestCase):
    """--build-fingerprints with no folders: <workspace>/books, plus library.toml notes_root if set."""

    def roots(self, toml=None):
        with tempfile.TemporaryDirectory() as d:
            if toml is not None:
                Path(d, "library.toml").write_text(toml, encoding="utf-8")
            old, guard.GUARD_DIR = guard.GUARD_DIR, Path(d) / "leakguard"
            try:
                return [str(r).replace(d, "<w>") for r in guard.default_roots()]
            finally:
                guard.GUARD_DIR = old

    def test_workspace_books_only(self):
        self.assertEqual(self.roots(), ["<w>/books"])

    def test_notes_root_from_library_toml(self):
        self.assertEqual(self.roots('notes_root = "/n/notes"\n'), ["<w>/books", "/n/notes"])


class GeneratedBoilerplate(unittest.TestCase):
    def test_drafts_under_either_tool_name_keep_only_the_book_text(self):
        for name in ("book-to-pdf-to-markdown", "personal-book-capture"):
            draft = f'---\nmethod: "{name} 1.1.0, pdf"\n---\nThe body text.\n## Transcription notes\nboilerplate\n'
            self.assertEqual(guard.strip_generated(draft).strip(), "The body text.", name)
        self.assertEqual(guard.strip_generated("plain text"), "plain text")


def _fake(*parts: str) -> str:
    """A fake key joined at run time, so this file never holds a string the guard would flag."""
    return "".join(parts)


class SecretPatterns(unittest.TestCase):
    def secret(self, text):
        return any(p.search(text) for p in guard.SECRET)

    def test_current_key_formats_are_caught(self):
        for key in (
            _fake("sk-", "proj-", "Ab3_" * 12, "xyz"),
            _fake("sk-", "svcacct-", "x" * 40),
            _fake("GOC", "SPX-", "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"),
            _fake("sk_", "live_", "51H", "x" * 40),
            _fake("rk_", "live_", "51H", "x" * 40),
            _fake("https://hooks.", "slack.com/services/T0000/B0000/", "X" * 24),
            _fake("github_", "pat_", "1" * 22, "_", "a" * 59),
            _fake("gh", "p_", "a" * 36),
            _fake("AS", "IA", "ABCDEFGHIJKLMNOP"),
            _fake("aws_secret_", "access_key = ", "A" * 40),
        ):
            self.assertTrue(self.secret(f"value = '{key}'"), key[:12])

    def test_ordinary_text_is_not_a_secret(self):
        for text in ("task-list-for-the-reader", "sk-learn is a library", "sk_test_value", "hooks.slack.com docs"):
            self.assertFalse(self.secret(text), text)


class CommitMessageChecks(unittest.TestCase):
    """Commit messages get the title, denylist and secret checks that files get."""

    def test_denylisted_string_secret_and_title(self):
        deny = {"private.person@example.org"}
        self.assertEqual(guard.message_problems("m", "Fix the page map for Book 12", deny, TITLES), [])
        self.assertTrue(guard.message_problems("m", "Fix upload for Private.Person@example.org", deny, TITLES))
        self.assertTrue(guard.message_problems("m", "Rotate " + _fake("sk_", "live_", "x" * 30), deny, TITLES))
        self.assertTrue(guard.message_problems("m", "Rebuild the orchard ledger", set(), TITLES))

    def test_commit_msg_hook_refuses_a_denylisted_string(self):
        import os
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as d:
            lg = Path(d, "ws", "leakguard")
            lg.mkdir(parents=True)
            (lg / "denylist.txt").write_text("private.person@example.org\n")
            msg = Path(d, "MSG")
            run = [sys.executable, "-I", str(Path(guard.__file__)), "--message", str(msg)]
            env = dict(os.environ, BOOKCAP_HOME=str(Path(d, "ws")))
            msg.write_text("Fix upload for private.person@example.org\n")
            self.assertEqual(subprocess.run(run, env=env, capture_output=True).returncode, 1)
            msg.write_text("Fix upload\n# private.person@example.org in a comment line is ignored\n")
            self.assertEqual(subprocess.run(run, env=env, capture_output=True).returncode, 0)
