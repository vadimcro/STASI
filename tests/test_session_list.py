# Project: STASI
# Date: 2026-12-29
# Author: Vadim K.Riez

import ctypes as c
from ctypes import wintypes
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows session list bindings")
class SessionListTests(unittest.TestCase):
    def test_session_list_checks_the_original_id_and_releases_the_buffer(self):
        from screentime import session_windows as w
        self.assertEqual(c.sizeof(w.SessionInfo), 24)
        entries = (w.SessionInfo * 2)(w.SessionInfo(1, None, 0), w.SessionInfo(7, None, 4))

        def enumerate_stub(server, reserved, version, result, count):
            self.assertEqual((server, reserved, version), (None, 0, 1))
            c.cast(result, c.POINTER(c.POINTER(w.SessionInfo)))[0] = entries
            c.cast(count, c.POINTER(wintypes.DWORD))[0] = 2
            return True

        with patch.object(w, "enumerate_sessions", enumerate_stub), patch.object(w, "free_sessions") as free:
            self.assertTrue(w.session_exists(7))  # A disconnected session still exists.
            self.assertFalse(w.session_exists(42))
            self.assertEqual(free.call_count, 2)
            self.assertEqual(c.addressof(free.call_args.args[0].contents), c.addressof(entries))

    def test_inconclusive_results_never_count_as_absence(self):
        from screentime import session_windows as w
        for ok in (False, True):
            with patch.object(w, "enumerate_sessions", return_value=ok), patch.object(w, "free_sessions") as free:
                with self.assertRaises(OSError):
                    w.session_exists(7)
                free.assert_not_called()
