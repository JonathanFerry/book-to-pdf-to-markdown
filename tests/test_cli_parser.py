"""The command line, built by one helper per group of commands: every command keeps its help text,
its handler and its defaults, and `--help` lists the commands in the same order."""

import argparse
import contextlib
import io
import unittest

from bookcap import cli
from bookcap_contrib import cli as contrib_cli

ORDER = [
    "doctor",
    "add-pdf",
    "add-epub",
    "add-photos",
    "add-books",
    "run",
    "resume",
    "redo",
    "regress",
    "books-queue",
    "rebuild-pages",
    "redo-page",
    "recapture",
    "strip-lines",
    "accept",
    "status",
    "show",
    "batch",
    "review",
    "meta",
    "structure",
    "qa",
    "scorecard",
    "check-pdf",
]


def subcommands(p):
    return next(a for a in p._actions if isinstance(a, argparse._SubParsersAction))


class CliParser(unittest.TestCase):
    def setUp(self):
        self.p = cli.build_parser()
        self.sub = subcommands(self.p)

    def test_commands_in_order_each_with_help(self):
        self.assertEqual(list(self.sub.choices), ORDER)
        helps = {c.dest: c.help for c in self.sub._choices_actions}
        self.assertEqual(set(helps), set(ORDER))
        self.assertTrue(all(h for h in helps.values()))
        out = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(out):
            self.p.parse_args(["--help"])
        self.assertIn("check every page of a built book", out.getvalue())

    def test_every_command_has_a_handler(self):
        def leaves(p, prefix):
            sp = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
            if not sp:
                yield prefix, p
                return
            for name, child in sp[0].choices.items():
                yield from leaves(child, prefix + [name])

        for path, leaf in leaves(self.p, []):
            self.assertTrue(callable(leaf.get_default("fn")), path)

    def test_defaults(self):
        cases = {
            ("run", "b"): {"until": None},  # config.toml decides: PDF_READY, or SUMMARY_PENDING with the hand-off
            ("resume", "b"): {"until": None},
            ("regress",): {"workers": 3, "update": False},
            ("qa", "b"): {"sample": 8},
            ("scorecard", "--out", "o"): {"workers": 6},
            ("review", "export", "b"): {"size": 25},
            ("add-books", "--title", "t", "--authorized", "mine"): {"profile": "books", "start": "beginning"},
            ("batch", "run", "n"): {"until": None, "approve": False},
        }
        for argv, want in cases.items():
            a = self.p.parse_args(list(argv))
            for k, v in want.items():
                self.assertEqual(getattr(a, k), v, (argv, k))

    def test_required_arguments_still_required(self):
        for argv in (
            ["accept", "b"],
            ["redo", "b"],
            ["add-pdf", "x.pdf"],
            ["add-books", "--title", "t"],
            ["recapture", "b"],
        ):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.p.parse_args(argv)

    def test_verbose_is_off_by_default_and_logs_to_stderr_when_on(self):
        self.assertFalse(self.p.parse_args(["status"]).verbose)
        self.assertTrue(self.p.parse_args(["-v", "status"]).verbose)
        import logging

        log = logging.getLogger("bookcap")
        before = list(log.handlers), log.level
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                cli._verbose_logging()
                log.handlers[-1].stream = err
                logging.getLogger("bookcap.qa").debug("no QA notes")
        finally:
            log.handlers[:], log.level = before[0], before[1]
        self.assertIn("DEBUG bookcap.qa: no QA notes", err.getvalue())


class ContribParser(unittest.TestCase):
    """The library workflow's commands live in contrib/; bin/bookcap forwards them there."""

    def test_commands_defaults_and_the_core_pointer(self):
        p = contrib_cli.build_parser()
        self.assertEqual(list(subcommands(p).choices), list(cli.CONTRIB_COMMANDS))
        a = p.parse_args(["produce", "b"])
        self.assertEqual((a.runner, a.until, a.note), ("session", "READY_FOR_APPROVAL", ""))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            p.parse_args(["approve", "b"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["produce", "b"]), 2)
        self.assertIn("contrib", err.getvalue())

    def test_bin_bookcap_forwards_exactly_these_commands(self):
        from pathlib import Path

        script = (Path(cli.__file__).resolve().parent.parent / "bin" / "bookcap").read_text()
        line = next(ln for ln in script.splitlines() if ") exec" in ln and "bookcap-contrib" in ln)
        self.assertEqual(line.strip().split(")")[0].split("|"), list(cli.CONTRIB_COMMANDS))
