# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

import unittest
from dataclasses import replace

from screentime.overlay_diagnostics import Window, overlaps, placement


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.warning = Window(1, "python.exe", (20, 30, 550, 135), True, True, False, 10)
        self.app = Window(2, "firefox.exe", (0, 0, 1920, 1040), True, False, False, 10)

    def test_overlap_uses_screen_coordinates_including_negative_monitors(self):
        self.assertTrue(overlaps((-1060, 20, -530, 125), (-1280, 0, 0, 1040)))
        self.assertFalse(overlaps((0, 0, 10, 10), (10, 0, 20, 10)))
        self.assertFalse(overlaps(None, (10, 0, 20, 10)))

    def test_stack_distinguishes_actual_order_from_topmost_style(self):
        self.assertIn("above the foreground", placement(self.warning, self.app, [1, 2]))
        self.assertIn("behind the foreground", placement(self.warning, self.app, [2, 1]))
        self.assertIn("did not expose both", placement(self.warning, self.app, [1]))

    def test_wrong_monitor_and_non_overlapping_windows_are_reported(self):
        self.assertIn("different displays", placement(self.warning, replace(self.app, monitor=11), [1, 2]))
        offscreen = replace(self.app, rect=(1200, 0, 1920, 1040))
        self.assertIn("does not overlap", placement(self.warning, offscreen, [1, 2]))

    def test_hidden_and_cloaked_styles_take_priority(self):
        self.assertIn("is hidden", placement(replace(self.warning, visible=False), self.app, [1, 2]))
        self.assertIn("is cloaked", placement(replace(self.warning, cloaked=True), self.app, [1, 2]))
