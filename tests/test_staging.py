# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from screentime.development import NetworkTrial, TrialStatus


class Block:
    def __init__(self, sid, fail=False):
        self.sid = sid
        self.fail = fail
        self.active = False
        self.starts = 0
        self.closes = 0

    def start(self):
        self.starts += 1
        if self.fail:
            raise OSError("The filter engine rejected the rule.")
        self.active = True

    def close(self):
        self.closes += 1
        self.active = False


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.trial = NetworkTrial(Block)
        self.trial.start("child-sid", 1000)
        self.filter = self.trial.block

    def test_exact_countdown_and_automatic_restore(self):
        self.assertEqual(self.trial.status, TrialStatus("countdown", 300))
        self.assertEqual(self.trial.update(1299.9), TrialStatus("countdown", 1))
        self.assertFalse(self.filter.active)
        self.assertEqual(self.trial.update(1300), TrialStatus("blocked", 120))
        self.assertTrue(self.filter.active)
        self.assertEqual(self.filter.sid, "child-sid")
        self.assertEqual(self.trial.update(1419.9), TrialStatus("blocked", 1))
        self.assertEqual(self.filter.starts, 1)
        self.assertEqual(self.trial.update(1420), TrialStatus("complete"))
        self.assertFalse(self.filter.active)

    def test_stop_before_cutoff_cancels_future_block(self):
        self.trial.stop()
        self.assertEqual(self.trial.update(1301), TrialStatus("stopped"))
        self.assertEqual(self.filter.starts, 0)

    def test_stop_while_blocked_releases_the_filter(self):
        self.trial.update(1300)
        self.trial.stop()
        self.assertFalse(self.filter.active)
        self.assertEqual(self.filter.closes, 1)

    def test_resuming_after_the_full_window_does_not_block(self):
        self.assertEqual(self.trial.update(1421), TrialStatus("missed"))
        self.assertEqual(self.filter.starts, 0)

    def test_filter_error_is_visible_with_no_retry_or_false_success(self):
        self.filter.fail = True
        result = self.trial.update(1300)
        self.assertEqual(result.phase, "error")
        self.assertIn("rejected", result.error)
        self.assertEqual(self.trial.update(1301), result)
        self.assertFalse(self.filter.active)
        self.assertEqual(self.filter.starts, 1)


@unittest.skipUnless(sys.platform == "win32", "The staging panel uses native Windows APIs")
class StagingWindowsTests(unittest.TestCase):
    def test_certificate_export_and_renewal(self):
        import ssl
        from screentime import dashboard_setup_windows as setup

        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            address = "192.168.1.50"
            with (
                patch.object(setup, "DASHBOARD_CONFIG", data / "lan-dashboard.json"),
                patch.object(setup, "_installation_data", return_value=data),
                patch.object(setup, "known_folder", return_value=Path(tmp)),
                patch.object(setup, "_firewall"),
                patch.object(setup.socket, "socket"),
                patch.object(setup, "time") as clock,
            ):
                clock.time.return_value = 1_800_000_000
                first = setup.prepare_dashboard(address, "a temporary test password")
                setup.apply_dashboard(first)
                public_root = first.identity_paths(data)[0]
                exported = setup.export_dashboard_certificate()
                self.assertEqual(exported, Path(tmp) / f"Screen Time {address}.cer")
                original = exported.read_bytes()
                self.assertEqual(original, ssl.PEM_cert_to_DER_cert(public_root.read_text("ascii")))
                clock.time.return_value += 360 * 86400 - 1
                self.assertEqual(setup.prepare_dashboard(address, ""), first)
                self.assertNotEqual(setup.prepare_dashboard("192.168.1.51", "").identity, first.identity)
                clock.time.return_value += 1
                setup.enable_saved_dashboard()
                self.assertEqual(setup.export_dashboard_certificate().read_bytes(), original)
                renewed = setup.prepare_dashboard(address, "")
                self.assertNotEqual(renewed.identity, first.identity)
                self.assertEqual(renewed.verifier, first.verifier)
                setup.apply_dashboard(renewed)
                self.assertNotEqual(setup.export_dashboard_certificate().read_bytes(), original)

    def test_native_types_load_and_duplicate_names_get_distinct_labels(self):
        from ctypes import sizeof
        from screentime.protection_check_windows import ServiceStatusProcess
        from screentime.session_windows import SessionHeader
        from screentime.staging_windows import Account, AccountInfo, ServiceStatus
        from screentime import APP_NAME
        from screentime.staging_panel import Panel, SaveDialog, TITLE

        self.assertEqual(sizeof(AccountInfo), 40)
        self.assertEqual(TITLE, APP_NAME)
        self.assertEqual(sizeof(ServiceStatus), 28)
        self.assertEqual(sizeof(ServiceStatusProcess), 36)
        self.assertEqual(SessionHeader.session.offset, 8)
        self.assertEqual(SessionHeader.state.offset, 12)
        self.assertEqual(SessionHeader.flags.offset, 16)
        self.assertEqual(Account("Admin", "Alex", "child-sid").label, "Alex  (Windows name: Admin)")
        self.assertTrue(callable(Panel.run))
        self.assertEqual(sizeof(SaveDialog), 152)

    def test_admin_panel_lock_blocks_another_handle_and_can_be_reopened(self):
        from screentime.staging_service_windows import admin_panel_instance

        with TemporaryDirectory() as folder, patch(
            "screentime.staging_service_windows._installation_data", return_value=Path(folder),
        ):
            with admin_panel_instance() as first:
                self.assertTrue(first)
                with admin_panel_instance() as second:
                    self.assertFalse(second)
            with admin_panel_instance() as reopened:
                self.assertTrue(reopened)

    def test_dashboard_enable_validates_then_starts_protection_then_applies_settings(self):
        from screentime import dashboard_setup_windows
        from screentime.staging_panel import Panel

        panel = Panel.__new__(Panel)
        selected = object()
        settings = object()
        steps = Mock()
        steps.prepare.return_value = settings
        panel._prepare_protection = steps.start
        with patch.object(dashboard_setup_windows, "prepare_dashboard", steps.prepare), patch.object(
            dashboard_setup_windows, "apply_dashboard", steps.apply,
        ):
            steps.prepare.side_effect = ValueError("Invalid dashboard settings.")
            with self.assertRaises(ValueError):
                panel._enable_dashboard(selected, "192.168.1.10", "", start=True)
            steps.start.assert_not_called()
            steps.apply.assert_not_called()

            steps.reset_mock(side_effect=True)
            self.assertEqual(panel._enable_dashboard(selected, "192.168.1.10", "", start=True), (settings, None))
            self.assertEqual([record[0] for record in steps.mock_calls], ["prepare", "start", "apply"])

            steps.reset_mock()
            steps.apply.side_effect = OSError("Firewall rule failed.")
            saved, error = panel._enable_dashboard(selected, "192.168.1.10", "", start=True)
            self.assertIsNone(saved)
            self.assertIsInstance(error, OSError)
            steps.start.assert_called_once_with(selected)

            steps.reset_mock(side_effect=True)
            self.assertEqual(panel._enable_dashboard(selected, "192.168.1.10", "", start=False), (settings, None))
            steps.start.assert_not_called()

    def test_explicit_start_reenables_saved_dashboard_with_existing_identity(self):
        from screentime import dashboard_setup_windows, staging_service_windows
        from screentime.dashboard_settings import DashboardSettings
        from screentime.staging_panel import Panel

        panel = Panel.__new__(Panel)
        steps = Mock()
        panel._prepare_protection = steps.start
        saved = DashboardSettings(False, "192.168.1.10", "salt", "verifier", "identity", 0)
        steps.load.return_value = saved
        with patch.object(dashboard_setup_windows, "load_dashboard_settings", steps.load), patch.object(
            dashboard_setup_windows, "_firewall", steps.firewall,
        ), patch.object(dashboard_setup_windows, "write_json", steps.save), patch.object(
            staging_service_windows, "stage_status", return_value={"dashboard_url": saved.url},
        ):
            self.assertIsNone(panel._start_with_dashboard("child", "schedule", "zone"))
            self.assertEqual([call[0] for call in steps.mock_calls], ["start", "load", "firewall", "save"])
            steps.firewall.assert_called_once_with("192.168.1.10")
            steps.save.assert_called_once_with(
                dashboard_setup_windows.DASHBOARD_CONFIG, saved.payload() | {"enabled": True}, retry_replace=True,
            )
            steps.reset_mock()
            steps.load.return_value = None
            self.assertIsNone(panel._start_with_dashboard("child", "schedule", "zone"))
            steps.firewall.assert_not_called()
