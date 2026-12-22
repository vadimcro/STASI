# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

from datetime import datetime, timedelta
import unittest

from screentime.enforcement import NetworkGate, child_sid, last_day_exhausted
from screentime.model import Day, Meter, Signals
from screentime.service import minute

START = datetime(2026, 12, 14, 8)
DATE = START.date().isoformat()
DAY = Day(480, 1260, 5, "network_only")
SCHEDULE = (DAY,) * 7
GAME = Signals("game.exe", 11, 33, 0, None, 1)


class NetworkGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = NetworkGate()
        self.meter = Meter(SCHEDULE, {DATE: 299})

    def sample(self, seconds, signals=GAME, closed=None, restored=False):
        wall = START + timedelta(seconds=seconds)
        day = SCHEDULE[wall.weekday()]
        reading = self.meter.sample(wall, seconds, signals)
        return self.gate.step(wall, seconds, reading, day, signals, closed, restored)

    def exhaust(self):
        self.assertFalse(self.sample(0)[0])
        blocked, notice = self.sample(1)
        self.assertFalse(blocked)
        self.assertTrue(notice.until_closed)
        self.assertEqual((11, 33), self.gate.target)

    def test_grace_exits_when_original_app_closes(self):
        self.exhaust()
        self.assertFalse(self.sample(2, closed=(12, 33))[0])
        blocked, notice = self.sample(3, closed=(11, 33))
        self.assertTrue(blocked)
        self.assertFalse(notice.until_closed)

    def test_grace_is_bounded_when_the_game_stays_open(self):
        self.exhaust()
        self.assertFalse(self.sample(300.99)[0])
        self.assertTrue(self.sample(301)[0])
        self.assertTrue(self.sample(302)[0])

    def test_an_already_exhausted_service_restart_cuts_without_new_grace(self):
        self.meter.usage[DATE] = 300
        blocked, _ = self.sample(10, Signals(online=False))
        self.assertTrue(blocked)
        self.assertIsNone(self.gate.target)

    def test_parent_restore_releases_and_expiration_reapplies(self):
        self.exhaust()
        self.assertTrue(self.sample(2, closed=(11, 33))[0])
        self.assertFalse(self.sample(3, restored=True)[0])
        self.assertFalse(self.sample(15, restored=True)[0])
        self.assertTrue(self.sample(16)[0])

    def test_overnight_cutoff_lifts_at_the_next_allowed_start(self):
        self.exhaust()
        self.assertTrue(self.sample(2, closed=(11, 33))[0])
        self.assertTrue(self.sample(86399)[0])
        self.assertTrue(last_day_exhausted(START + timedelta(days=1), SCHEDULE, self.meter.usage))
        self.assertFalse(self.sample(86400)[0])

    def test_available_allowance_outside_hours_keeps_network_available(self):
        self.assertFalse(self.sample(-1)[0])
        self.assertFalse(self.sample(13 * 3600)[0])


class SetupTests(unittest.TestCase):
    def test_target_sid_has_local_account_shape_and_excludes_built_in_ids(self):
        value = "S-1-5-21-123-456-789-1001"
        self.assertEqual(value, child_sid(value))
        for invalid in ("S-1-5-32-544", "S-1-5-18", "S-1-5-21-123-456-789-500", value + ")"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    child_sid(invalid)

    def test_hours_validate_the_midnight_boundary(self):
        self.assertEqual(minute("21:00"), 1260)
        self.assertEqual(minute("24:00", end=True), 1440)
        with self.assertRaises(ValueError):
            minute("24:00")
