# Project: STASI
# Date: 2026-12-28
# Author: Vadim K.Riez

from dataclasses import asdict
import struct
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

from screentime.model import default_schedule
from screentime.tray import COLORS, TrayFeed, child_view
from screentime.tray_art import DARK_INK, LIGHT_INK, monitor_resource, rounded_dib
from screentime.tray_panel import BUTTONS, CLOSE, REQUEST, SOUND, SWITCH, draw_button, draw_panel, placement


def frame(state="active", **changes):
    data = dict(name="Alex", today=0, remaining=4500, allowance=7200, used=2700,
                curfew_in=9000, network="available", paused=False, stopped=False, restore_in=0,
                week=[(i, asdict(day)) for i, day in enumerate(default_schedule())])
    return {"state": state, "tray": data | changes, "sign_out_deadline": None}


class TrayArtTests(unittest.TestCase):
    def test_child_can_queue_only_one_allowed_duration_until_response(self):
        feed = TrayFeed()
        feed.thread = Mock()
        feed.update(frame(request_status=""), 0)
        for invalid in (True, -10, 0, "15", 15.0, 60, {"action": "approve"}):
            feed.ask(invalid)
            self.assertFalse(feed.sending)
        for minutes in (5, 10, 15, 30):
            feed.ask(minutes)
            feed.ask(15)
            self.assertEqual(feed.take_request(), minutes)
            feed.ask(minutes)
            self.assertIsNone(feed.take_request())
            feed.update(frame(request_status="Awaiting parent’s response"), 1)
            feed.ask(5)
            self.assertFalse(feed.sending)
            feed.update(frame(request_status=""), 2)

    def test_sound_toggle_is_independent_of_requests_and_waits_for_confirmation(self):
        feed = TrayFeed()
        feed.thread = Mock()
        feed.update(frame(), 0)
        self.assertTrue(feed.view.overlay_sound)
        feed.toggle_sound()
        feed.toggle_sound()
        self.assertIs(feed.take_sound_change(), False)
        self.assertTrue(feed.saving_sound)
        self.assertIsNone(feed.take_request())
        feed.toggle_sound()
        feed.update(frame(overlay_sound=False, request_status=""), 1)
        self.assertFalse(feed.saving_sound)
        feed.toggle_sound()
        self.assertIs(feed.take_sound_change(), True)
        feed.update(frame(), 2)
        feed.locked = True
        feed.toggle_sound()
        self.assertIsNone(feed.take_sound_change())

    def test_sound_row_has_separate_space_and_visible_state(self):
        x, y, width, height = BUTTONS[SOUND]
        self.assertGreaterEqual(y, 346)
        self.assertLess(y + height, BUTTONS[SWITCH][1])
        for enabled in (True, False):
            painter = Mock()
            draw_button(painter, SOUND, False, False, True, sound=enabled)
            self.assertEqual([call.args[0] for call in painter.text.call_args_list],
                             ["Overlay sounds", "On" if enabled else "Off"])
            self.assertEqual(painter.box.call_args.args[0], 351 if enabled else 331)

    def test_monitor_mask_and_clock_details_at_native_sizes(self):
        for size in (16, 20, 24, 28, 30, 32, 36, 48, 64):
            with self.subTest(size=size):
                data = monitor_resource(COLORS["green"], size)
                self.assertEqual(struct.unpack_from("<IiiHH", data), (40, size, 2 * size, 1, 32))
                pixels = data[40:40 + size * size * 4]
                mask = data[40 + len(pixels):]
                stride = 4 * ((size + 31) // 32)
                self.assertEqual(len(mask), size * stride)
                alpha = pixels[3::4]
                self.assertGreater(len(set(alpha)), 4)
                for i, a in enumerate(alpha):
                    y, x = divmod(i, size)
                    self.assertEqual(bool(mask[y*stride + x//8] & (128 >> (x%8))), a == 0)
                # Monitor top, stand, clock face and minute hand, in the design grid.
                for x, y in ((6, 2), (4, 13.6), (15, 10.7), (11, 9.5)):
                    i = (size - 1 - int(size*y/16)) * size + int(size*x/16)
                    self.assertGreater(alpha[i], 60)
                    self.assertEqual(pixels[4*i:4*i+3], bytes.fromhex(DARK_INK[1:])[::-1])

    def test_status_color_and_outline_are_independent(self):
        for size in (16, 20, 24, 32, 48):
            reference = monitor_resource(COLORS["grey"], size)
            end = 40 + size * size * 4
            for color in COLORS.values():
                for ink in (DARK_INK, LIGHT_INK):
                    icon = monitor_resource(color, size, ink)
                    self.assertEqual(reference[43:end:4], icon[43:end:4])
                    self.assertEqual(reference[end:], icon[end:])
                    i = 40 + 4 * ((size-1-int(6.25*size/16))*size + int(4.5*size/16))
                    self.assertEqual(icon[i:i+4], bytes.fromhex(color[1:])[::-1] + b"\xff")
                    top = 40 + 4 * ((size-1-int(2*size/16))*size + size//2)
                    self.assertEqual(icon[top:top+3], bytes.fromhex(ink[1:])[::-1])

    def test_both_buttons_have_smooth_symmetric_corners_and_solid_interiors(self):
        for scale in (1, 1.25, 1.5, 1.75, 2):
            for key in (SWITCH, REQUEST):
                painter = Mock()
                draw_button(painter, key, False, False, False)
                painter.box.assert_called_once()
                _, _, w, h, color, radius = painter.box.call_args.args
                w, h, radius = [round(v*scale) for v in (w, h, radius)]
                header, pixels = rounded_dib(w, h, radius, color, "#ffffff")
                self.assertEqual(struct.unpack_from("<ii", header, 4), (w, -h))
                self.assertEqual(len(pixels), w*h*4)
                self.assertEqual(pixels[:3], b"\xff"*3)
                self.assertGreater(len(set(pixels[:4*w:4])), 2)
                self.assertEqual(pixels[:4*w], pixels[-4*w:])
                for i in range(0, 4*w*radius, 4*w):
                    row = pixels[i:i+4*w:4]
                    self.assertEqual(row, row[::-1])
                    self.assertEqual(len(set(row[radius:-radius])), 1)
                self.assertEqual(len(set(pixels[4*w*radius:-4*w*radius:4])), 1)

    def test_keyboard_ring_uses_nested_curves_only_for_enabled_controls(self):
        for key in (REQUEST, SWITCH, CLOSE):
            p = Mock()
            draw_button(p, key, True, False, True)
            self.assertEqual(p.box.call_count, 1 if key == REQUEST else 3)
            for call in p.box.call_args_list[1:]:
                self.assertGreater(call.args[5], 0)


class ChildViewTests(unittest.TestCase):
    def test_main_panel_and_week_use_distinct_balances(self):
        view = child_view(frame(allowance=8100, remaining=5400), 14)
        self.assertEqual((view.remaining, view.used, view.allowance), ("01:30:00", "00:45:00", "02:15:00"))
        self.assertAlmostEqual(view.fraction, 2/3)
        self.assertEqual(view.schedule, ("Monday", "08:00 – 21:00", "2h", "Off + sign out"))
        self.assertIn("01:30:00", view.tooltip)
        self.assertTrue(view.tooltip.startswith("SCREEN TIME · "))
        self.assertNotIn("STASI", view.tooltip)
        self.assertIn("21:00", view.tooltip)
        self.assertEqual([row[0] for row in view.week][::6], ["Monday", "Sunday"])
        self.assertEqual(child_view(frame(allowance=0, remaining=0), 0).fraction, 0)
        self.assertEqual(child_view(frame(allowance=86400), 0).allowance, "24:00:00")

    def test_status_precedence_and_earlier_deadline(self):
        for state, extra, expected in (
            ("active", {}, "green"), ("afk", {}, "grey"), ("gpu_idle", {}, "grey"),
            ("exempt", {}, "grey"), ("signal_unavailable", {}, "grey"),
            ("active", {"remaining": 600}, "yellow"), ("active", {"remaining": 300}, "orange"),
            ("afk", {"curfew_in": 240}, "orange"), ("allowance_used", {"remaining": 0}, "red"),
            ("outside_hours", {}, "red"), ("parent_access", {"paused": True}, "blue"),
            ("parent_access", {"stopped": True}, "red"), ("parent_access", {"restore_in": 900}, "blue"),
            ("active", {"network": "blocked"}, "red"), ("active", {"network": "error"}, "red"),
        ):
            with self.subTest(state=state, extra=extra):
                view = child_view(frame(state, **extra), 0)
                self.assertEqual(view.color, expected)
                self.assertLess(len(view.tooltip), 128)
        self.assertIn("04:00", child_view(frame(curfew_in=240), 0).status)

    def test_placement_stays_in_work_area_at_different_taskbar_positions(self):
        for bounds in ((0, 0, 1920, 1040), (-1280, 40, 0, 720), (48, -1080, 1920, 0), (0, 0, 600, 384)):
            left, top, right, bottom = bounds
            for dpi in (96, 120, 144, 192, 288):
                for point in ((left-20, top+10), (right-10, bottom+20), (right-15, top-12)):
                    x, y, w, h, _ = placement(bounds, point, dpi)
                    self.assertTrue(left <= x < x+w <= right and top <= y < y+h <= bottom)

    def test_both_views_have_room_for_all_days_and_buttons(self):
        view = child_view(frame(), 0)
        for weekly in (True, False):
            painter = Mock()
            draw_panel(painter, view, weekly)
            texts = [call.args[0] for call in painter.text.call_args_list]
            self.assertIn("SCREEN TIME", texts)
            self.assertNotIn("STASI", texts)
            title, child = [call.args for call in painter.text.call_args_list[:2]]
            self.assertLess(title[1] + title[3], child[1])
            self.assertLess(child[1] + child[3], BUTTONS[CLOSE][0])
            for call in painter.text.call_args_list:
                _, _, y, _, h = call.args[:5]
                self.assertLessEqual(y+h, BUTTONS[SWITCH][1])
            for label in ([row[0] for row in view.week] if weekly else [view.remaining, view.used, view.allowance]):
                self.assertIn(label, texts)

    def test_tray_failure_does_not_restart_or_break_helper(self):
        feed = TrayFeed()
        with patch("screentime.tray.Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("no UI thread")
            feed.update(frame(), 0)
            feed.update(frame(), 1)
            self.assertTrue(feed.status.startswith("Unavailable"))
            thread.assert_called_once()
        feed.close()


@unittest.skipUnless(sys.platform == "win32", "Win32 shell integration")
class TrayWindowsTests(unittest.TestCase):
    def setUp(self):
        from screentime import tray_windows as shell
        self.shell = shell
        self.feed = TrayFeed()
        self.feed.view = child_view(frame(), 0)
        self.popup = shell.ChildPopup(self.feed)
        self.popup.hwnd = 100
        self.popup.buttons = {SWITCH: 101, REQUEST: 102, CLOSE: 103, SOUND: 104}

    def test_shell_structures_icons_and_disabled_button(self):
        import ctypes as c
        shell = self.shell
        self.assertEqual(c.sizeof(shell.IconData), 976)
        self.assertEqual(c.sizeof(shell.IconId), 40)
        self.assertEqual(c.sizeof(shell.DrawItem), 64)
        for color in shell.COLORS.values():
            for size in (16, 24, 32):
                handle = shell._monitor_icon(color, size)
                self.assertTrue(handle)
                self.assertTrue(shell.destroy_icon(handle))
        with patch.object(shell.win, "register_class", return_value=1), patch.object(
            shell.win, "create_window", side_effect=[100, 101, 102, 103, 104, 105, 110, 115, 130],
        ) as create:
            self.popup.create()
            request = next(args for args, _ in create.call_args_list if args[2] == "Request extra time")
            self.assertTrue(request[3] & 0x08000000)
            self.assertFalse(request[3] & 0x10000)

    def test_sound_button_handles_on_and_off_from_both_views(self):
        s, popup = self.shell, self.popup
        popup.visible = True
        with patch.object(s, "set_text") as label, patch.object(s.win, "invalidate"), patch.object(popup, "_notify", return_value=True):
            for weekly in (False, True):
                popup.weekly = weekly
                popup._message(100, s.WM_COMMAND, SOUND, 104)
                self.assertIs(self.feed.take_sound_change(), weekly)
                self.feed.view = child_view(frame(overlay_sound=weekly), 0)
                self.feed.sound_in_flight = False
                popup.refresh(10)
                label.assert_called_with(104, "Overlay sounds, " + ("On" if weekly else "Off"))
            popup.selection = 5
            popup._click(SOUND)
            self.assertIsNone(self.feed.take_sound_change())

    def test_picker_cancel_and_send(self):
        s, popup = self.shell, self.popup
        popup.buttons.update({n: 100 + n for n in s.CHOICES})
        popup.visible, popup.request_status = True, ""
        popup.view = self.feed.view = child_view(frame(request_status=""), 0)
        with patch.multiple(s, set_text=Mock(), enable_window=Mock(), focus=Mock()), patch.multiple(
            s.win, show_window=Mock(), invalidate=Mock(),
        ):
            popup._click(REQUEST)
            self.assertEqual(popup.selection, 15)
            popup._click(SWITCH)
            self.assertIsNone(popup.selection)
            self.assertFalse(self.feed.sending)
            popup._click(REQUEST)
            popup._click(30)
            popup._click(REQUEST)
            self.assertEqual(self.feed.take_request(), 30)
            self.assertEqual(popup.request_status, "Sending…")
            self.assertIsNone(popup.selection)

    def test_owner_draw_pixels_in_a_windows_memory_bitmap(self):
        import ctypes as c
        from ctypes import wintypes as w
        s = self.shell
        get_dc = s.win.bind(s.win.USER, "GetDC", w.HDC, w.HWND)
        release = s.win.bind(s.win.USER, "ReleaseDC", c.c_int, w.HWND, w.HDC)
        pixel = s.win.bind(s.win.GDI, "GetPixel", w.DWORD, w.HDC, c.c_int, c.c_int)
        screen = get_dc(None)
        self.assertTrue(screen)
        self.addCleanup(release, None, screen)
        dc = s.create_dc(screen)
        self.assertTrue(dc)
        self.addCleanup(s.delete_dc, dc)
        image = s.bitmap(screen, 178, 42)
        self.assertTrue(image)
        self.addCleanup(s.win.delete_object, image)
        self.addCleanup(s.win.select_object, dc, s.win.select_object(dc, image))
        item = s.DrawItem(hwnd=101, dc=dc, state=16, area=w.RECT(0, 0, 178, 42))
        for keyboard in (True, False):
            self.popup.keyboard_focus = keyboard
            self.assertEqual(self.popup._message(100, s.WM_DRAWITEM, SWITCH, c.addressof(item)), 1)
            self.assertEqual(pixel(dc, 0, 0), 0xFFFFFF)
            self.assertEqual(pixel(dc, 89, 0), s._rgb("#206449"))
            self.assertEqual(pixel(dc, 89, 2), 0xFFFFFF if keyboard else s._rgb("#206449"))

    def test_registration_retries_and_restores_after_explorer_restart(self):
        s, popup = self.shell, self.popup
        actions = []
        def notify(action, data):
            actions.append(action)
            return len(actions) > 2
        with patch.object(s, "notify_icon", notify), patch.object(popup, "_icon", return_value=1):
            popup.refresh(0)
            popup.refresh(1)
            self.assertEqual(actions, [s.NIM_ADD, s.NIM_MODIFY])
            popup.refresh(5)
            popup.refresh(6)
            self.assertEqual(actions[2:], [s.NIM_ADD, s.NIM_SETVERSION])
            self.feed.view = child_view(frame(remaining=21), 7)
            popup.refresh(7)
            self.assertEqual(actions[-1], s.NIM_MODIFY)
            popup._message(100, popup.taskbar_created, 0, 0)
            popup.refresh(8)
            self.assertEqual(actions[-2:], [s.NIM_ADD, s.NIM_SETVERSION])
            self.assertEqual(self.feed.status, "Ready")

    def test_windows_mode_is_read_only_and_invalid_settings_keep_last_outline(self):
        registry = MagicMock()
        with patch.dict(sys.modules, {"winreg": registry}):
            for value, expected in [(0, LIGHT_INK), (1, DARK_INK), (2, LIGHT_INK)]:
                registry.QueryValueEx.return_value = value, registry.REG_DWORD
                self.assertEqual(self.shell._taskbar_ink(LIGHT_INK), expected)
            self.assertEqual(registry.QueryValueEx.call_args.args[1], "SystemUsesLightTheme")
            registry.OpenKey.side_effect = PermissionError()
            self.assertEqual(self.shell._taskbar_ink(DARK_INK), DARK_INK)
            registry.SetValueEx.assert_not_called()

    def test_theme_change_refreshes_idle_icon_and_keeps_header_dark(self):
        s, popup = self.shell, self.popup
        popup.view = self.feed.view = child_view(frame("afk"), 0)
        with patch.object(s, "_taskbar_ink", side_effect=[LIGHT_INK, DARK_INK, LIGHT_INK]) as theme, \
             patch.object(s, "_monitor_icon", side_effect=[11, 22]) as create, \
             patch.object(s, "system_metric", return_value=24), \
             patch.object(s, "notify_icon", return_value=True) as notify, \
             patch.object(s.win, "default_window", return_value=0):
            popup.refresh(0)
            self.assertEqual(popup._icon(24), 22)  # White header, even on a dark taskbar.
            popup.refresh(1)
            theme.assert_called_once()
            notify.reset_mock()
            popup._message(100, s.WM_SETTINGCHANGE, 0, 0)
            popup.refresh(2)
            self.assertEqual(notify.call_args.args[0], s.NIM_MODIFY)
            self.assertEqual(popup.tray_ink, DARK_INK)
            popup.refresh(17)  # Missed theme broadcast
            self.assertEqual(popup.tray_ink, LIGHT_INK)
            self.assertEqual(create.call_count, 2)
            self.assertEqual(notify.call_count, 2)

    def test_closing_the_session_removes_the_icon_and_releases_handles(self):
        s, popup = self.shell, self.popup
        popup.icons = {"grey": 39, "red": 40}
        with patch.object(popup, "_notify") as notify, patch.object(s.win, "destroy_window") as destroy, \
             patch.object(s, "destroy_icon") as release, patch.object(s.win, "unregister_class"):
            popup.close()
            notify.assert_called_once_with(s.NIM_DELETE)
            destroy.assert_called_once_with(100)
            self.assertEqual([args[0] for args, _ in release.call_args_list], [39, 40])

    def test_click_keyboard_and_disabled_command_paths(self):
        s, popup = self.shell, self.popup
        with patch.object(popup, "show") as show, patch.object(popup, "hide") as hide:
            for event in (s.NIN_KEYSELECT, s.NIN_SELECT, s.WM_LBUTTONUP):
                popup._message(100, s.CALLBACK, 0, (1 << 16) | event)
                show.assert_called_with(False)
                self.assertEqual(popup.keyboard_focus, event == s.NIN_KEYSELECT)
            popup._message(100, s.CALLBACK, 0, s.WM_CONTEXTMENU)
            show.assert_called_with(True)
            show.reset_mock()
            popup._message(100, s.WM_COMMAND, REQUEST, 102)
            show.assert_not_called()
            hide.assert_not_called()
            popup._message(100, s.WM_COMMAND, SWITCH, 101)
            show.assert_called_once_with(True)
            popup._message(100, s.WM_ACTIVATE, 0, 0)
            hide.assert_called_once()
        self.assertFalse(self.feed.stop.is_set())
        self.assertIsNone(self.feed.status)

    def test_own_popup_never_consumes_time_or_becomes_a_save_target(self):
        import os
        win = self.shell.win
        desktop = win.Desktop.__new__(win.Desktop)
        desktop.locked = False
        with patch.object(desktop, "_target", return_value=(100, os.getpid())):
            signals = desktop.sample()
        self.assertEqual(signals.window, 100)
        self.assertEqual(signals.pid, 0)
        self.assertTrue(signals.exempt)
