"""Settings that grant permission must say exactly what they mean.

A quoted "false" is a non-empty string, which Python treats as true; such values are refused before
anything is registered, queued or uploaded. All files are generated in a temporary workspace.
"""

from __future__ import annotations

import io
from contextlib import redirect_stderr
from pathlib import Path

from PIL import Image

from bookcap import cli, config, library, queue
from bookcap.util import BookcapError
from tests.helpers import TempWorkspace


class ConfigValues(TempWorkspace):
    def write_config(self, text: str) -> Path:
        self.cfg.home.mkdir(parents=True, exist_ok=True)
        p = self.cfg.home / "config.toml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_real_booleans_are_kept(self):
        self.write_config("uploads_enabled = false\n")
        self.assertIs(config.load_config(self.cfg.home).uploads_enabled, False)
        self.write_config("uploads_enabled = true\n")
        self.assertIs(config.load_config(self.cfg.home).uploads_enabled, True)

    def test_missing_upload_setting_is_off(self):
        self.write_config("")
        self.assertIs(config.load_config(self.cfg.home).uploads_enabled, False)

    def test_quoted_or_numeric_upload_flag_is_refused(self):
        for bad in ('"false"', '"true"', "0", "1", "[]"):
            with self.subTest(value=bad):
                self.write_config(f"uploads_enabled = {bad}\n")
                with self.assertRaises(config.ConfigError) as cm:
                    config.load_config(self.cfg.home)
                msg = str(cm.exception)
                self.assertIn("uploads_enabled", msg)
                self.assertIn("config.toml", msg)

    def test_errors_never_repeat_the_value(self):
        self.write_config('uploads_enabled = "zq-private-value-7"\n')
        with self.assertRaises(config.ConfigError) as cm:
            config.load_config(self.cfg.home)
        self.assertNotIn("zq-private-value-7", str(cm.exception))

    def test_limits_need_numbers_in_range(self):
        cases = {
            'max_ocr_workers = "4"': "whole number",
            "max_ocr_workers = 0": "above zero",
            "max_ocr_workers = 2.5": "whole number",
            "tool_timeout_s = -1": "above zero",
            "low_confidence_page = 1.5": "between 0 and 1",
            "max_retries = true": "whole number",
            'verify_mode = "always"': "one of",
        }
        for line, expect in cases.items():
            with self.subTest(line=line):
                self.write_config(f"[limits]\n{line}\n")
                with self.assertRaises(config.ConfigError) as cm:
                    config.load_config(self.cfg.home)
                self.assertIn(expect, str(cm.exception))
        self.write_config(
            "[limits]\nmax_ocr_workers = 4\ntool_timeout_s = 600\nmax_retries = 0\n"
            'verify_mode = "every"\nlow_confidence_page = 0.9\n'
        )
        c = config.load_config(self.cfg.home)
        self.assertEqual((c.limits.max_ocr_workers, c.limits.tool_timeout_s, c.limits.verify_mode), (4, 600.0, "every"))

    def test_cli_reports_a_bad_config_without_a_traceback(self):
        self.write_config('uploads_enabled = "false"\n')
        err = io.StringIO()
        with redirect_stderr(err):
            code = cli.main(["doctor"])
        self.assertEqual(code, 2)
        self.assertIn("uploads_enabled", err.getvalue())
        self.assertIn("error:", err.getvalue())


class UnenforcedLimits(TempWorkspace):
    def test_an_unenforced_limit_loads_with_a_note(self):
        import contextlib
        import io

        self.cfg.home.mkdir(parents=True, exist_ok=True)
        (self.cfg.home / "config.toml").write_text("[limits]\ntool_timeout_s = 60\nmax_agent_usd_per_batch = 5\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cfg = config.load_config(self.cfg.home)
        self.assertEqual(cfg.limits.tool_timeout_s, 60)
        self.assertIn("'tool_timeout_s' is accepted but not enforced", err.getvalue())
        self.assertIn("'max_agent_usd_per_batch' is accepted but not enforced", err.getvalue())

    def test_every_unenforced_name_is_a_real_limit(self):
        from dataclasses import fields

        self.assertLessEqual(set(config.UNENFORCED), {f.name for f in fields(config.Limits)})


class BatchValues(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.pdf = self.tmp / "demo.pdf"
        Image.new("RGB", (160, 240), "white").save(self.pdf, "PDF")

    def batch(self, header: str, job: str = "") -> Path:
        p = self.tmp / "batch.toml"
        p.write_text(
            f'[batch]\nname = "demo"\n{header}\n[[book]]\nsource = "pdf"\ntitle = "Demo"\n'
            f'path = "{self.pdf.as_posix()}"\n{job}',
            encoding="utf-8",
        )
        return p

    def test_quoted_approval_is_refused_before_anything_is_registered(self):
        for bad in ('"false"', '"true"', "1"):
            with self.subTest(value=bad):
                with self.assertRaises(config.ConfigError):
                    queue.add_batch(self.cfg, self.batch(f"approved = {bad}"))
                self.assertEqual(library.all_books(self.cfg), [])
                self.assertFalse((self.cfg.queue_dir / "batches.json").exists())

    def test_real_booleans_and_missing_approval(self):
        self.assertIs(queue.add_batch(self.cfg, self.batch("approved = false"))["approved"], False)
        self.assertIs(queue.add_batch(self.cfg, self.batch("approved = true"))["approved"], True)
        self.assertIs(queue.add_batch(self.cfg, self.batch(""))["approved"], False)

    def test_blank_or_non_text_authorization_is_refused(self):
        for bad in ('"   "', '""', "true"):
            with self.subTest(value=bad):
                with self.assertRaises(BookcapError):
                    queue.add_batch(self.cfg, self.batch("approved = true", f"authorized = {bad}\n"))
                self.assertEqual(library.all_books(self.cfg), [])

    def test_blank_capture_authorization_is_refused_by_register(self):
        with self.assertRaises(BookcapError):
            library.register(self.cfg, {"type": "apple_books", "title": "Demo"}, {}, {"note": "   "})

    def test_photo_page_range_must_be_ordered_and_positive(self):
        for bad in ("[0, 10]", "[20, 10]", '["1", "9"]', "[1]"):
            with self.subTest(value=bad):
                with self.assertRaises(BookcapError):
                    queue.add_batch(self.cfg, self.batch("approved = true", f"expected_printed_range = {bad}\n"))
        queue.check_page_range([1, 240])

    def test_stored_approval_is_checked_when_the_batch_runs(self):
        from bookcap.util import atomic_write_json
        import argparse

        atomic_write_json(
            self.cfg.queue_dir / "batches.json", {"batches": {"demo": {"books": [], "approved": "false"}}}
        )
        with self.assertRaises(BookcapError):
            cli.cmd_batch_run(self.cfg, argparse.Namespace(name="demo", until="PDF_READY", approve=False))
