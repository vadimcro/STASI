# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from screentime.activity_log import ActivityLog, period_start, summarize


def local_at(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc)


class ActivityReports(unittest.TestCase):
    def test_partial_grant_near_the_daily_cap_keeps_seconds(self):
        report = summarize([("grant", 200, 200, 1.5, "")], 150, local_at)
        self.assertEqual(report["granted_seconds"], 90)
        self.assertEqual(report["grants"], 1)

    def test_intervals_are_grouped_with_exact_used_time_and_parent_totals(self):
        rows = [
            ("active", 100, 370, 270, "game.exe"),
            ("active", 390, 430, 40, "firefox.exe"),
            ("afk", 445, 505, 60, ""),
            ("afk", 505, 525, 20, ""),
            ("grant", 600, 600, 12, ""),
            ("pause", 620, 620, 0, ""),
            ("active", 800, 922, 122, "game.exe"),
        ]
        report = summarize(rows, 150, local_at)
        self.assertEqual([row["seconds"] for row in report["chunks"]], [122, 260])
        self.assertEqual(report["active_seconds"], 382)
        self.assertEqual(report["apps"][0], {"name": "game.exe", "seconds": 342})
        self.assertEqual([row["seconds"] for row in report["afk"]], [80])
        self.assertEqual((report["grants"], report["granted_minutes"], report["pauses"]), (1, 12, 1))

    def test_month_boundary_data_survives_and_reports_are_per_child(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "events.sqlite3"
            epoch = datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc).timestamp()
            log = ActivityLog(path, "one")
            log.observe(epoch, 1, "game.exe", False)
            log.observe(epoch + 2, 2, "game.exe", False)
            log.parent_action(epoch + 3, "grant", 5)
            log.flush(epoch + 4)
            self.assertEqual(log.report(epoch + 10, 3, local_at)["active_seconds"], 3)
            self.assertEqual(log.report(epoch + 10, 3, local_at)["granted_minutes"], 5)
            self.assertEqual(ActivityLog(path, "two").report(epoch + 10, 3, local_at)["active_seconds"], 0)
            start = period_start(epoch + 10, 3, local_at)
            self.assertEqual(local_at(start).date().isoformat(), "2026-11-29")
