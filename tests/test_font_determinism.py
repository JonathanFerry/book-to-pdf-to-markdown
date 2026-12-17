"""The invisible OCR font is the same in every workspace: fontTools stamped the current time into its head
table, so the same book gave different PDF bytes in two workspaces (or after the font cache was cleared)."""

import io
import os
import time
from unittest import mock

from fontTools.ttLib import TTFont

from bookcap import pdfbuild
from tests.helpers import TempWorkspace


class FontDeterminism(TempWorkspace):
    def font_in(self, ws):
        with mock.patch.dict(os.environ, {"BOOKCAP_HOME": str(self.tmp / ws)}):
            data = pdfbuild.glyphless_font_bytes()
            self.assertEqual((self.tmp / ws / "cache" / "glyphless.ttf").read_bytes(), data)  # cached
            self.assertEqual(pdfbuild.glyphless_font_bytes(), data)  # and read back
        return data

    def test_same_font_bytes_in_two_workspaces(self):
        first = self.font_in("ws1")
        with mock.patch.object(time, "time", return_value=time.time() + 86400 * 400):  # a year on
            second = self.font_in("ws2")
        self.assertEqual(first, second)
        head = TTFont(io.BytesIO(first))["head"]
        self.assertEqual((head.created, head.modified), (pdfbuild._FONT_TIMESTAMP, pdfbuild._FONT_TIMESTAMP))

    def test_a_workspace_keeps_the_font_it_already_has(self):
        """An older workspace's cached font (with its own date) stays: its books' PDFs don't change."""
        cache = self.tmp / "ws3" / "cache" / "glyphless.ttf"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"an older font")
        with mock.patch.dict(os.environ, {"BOOKCAP_HOME": str(self.tmp / "ws3")}):
            self.assertEqual(pdfbuild.glyphless_font_bytes(), b"an older font")
