# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Local administrator controls for weekly Screen Time protection."""
from concurrent.futures import ThreadPoolExecutor
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import time

from . import APP_NAME
from .event_log import FOREGROUND_EVENTS_NAME, EventLog, clear_events, combined_events, describe_error, export_log_name
from .model import DAYS, ISRAEL_ZONE, MODES, parse_minutes, parse_schedule, weekday_order
from .service import STAGE_NAME, minute
from .staging_windows import elevate_or_verify, standard_accounts, stop_and_disable_service
from .windows import (
    USER, GDI, KERNEL, LRESULT, UINT_PTR, WNDPROC, WindowClass, bind, close_handle, create_font, create_window,
    default_window, delete_object, destroy_window, dispatch_message, get_module, register_class,
    set_dpi_context, show_window, translate_message, unregister_class, update_window,
)

TITLE = APP_NAME
CLASS = "HomeScreenTimeStagingUI"
START = 100
STOP = 101
ACCOUNT = 102
EDIT_WEEK = 105
START_WEEK = 106
BACK = 107
OPEN_LOG = 108
ZONE = 109
METER_READINGS = 110
SAVE_WEEK = 111
OPEN_DASHBOARD = 112
ENABLE_DASHBOARD = 113
DISABLE_DASHBOARD = 114
EXPORT_DASHBOARD_CERT = 115
DASHBOARD_BACK = 116
REVEAL_PASSWORD = 117
EXPORT_LOG = 118
CLEAR_LOG = 119
DIAGNOSTICS = 120
DIAGNOSTICS_BACK = 121
MINUTE_FIELD = 122
WM_TIMER = 0x0113
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WS_CHILD_VISIBLE = 0x50000000
WS_TABSTOP = 0x00010000
METER_STATUS = {
    "active": "Counting active time",
    "afk": "AFK. No recent input",
    "gpu_idle": "Paused. No GPU activity for this window's process",
    "exempt": "Paused. Exempt app",
    "signal_unavailable": "Activity signal unavailable",
}
JOB_OPERATION = {
    "load": "Open Admin panel",
    "weekly": "Start protection",
    "save_week": "Save weekly schedule",
    "dashboard_start": "Enable LAN dashboard and start protection",
    "dashboard_enable": "Enable LAN dashboard",
    "dashboard_disable": "Disable LAN dashboard",
    "dashboard_export": "Export dashboard certificate",
    "stop": "Stop and restore",
}
COMMAND_OPERATION = {
    START: "Start protection",
    STOP: "Stop and restore",
    EDIT_WEEK: "Open weekly schedule",
    START_WEEK: "Start protection",
    OPEN_LOG: "Open event log",
    EXPORT_LOG: "Export log",
    CLEAR_LOG: "Clear logs",
    ZONE: "Change schedule time zone",
    METER_READINGS: "Open meter readings",
    SAVE_WEEK: "Save weekly schedule",
    OPEN_DASHBOARD: "Open LAN dashboard setup",
    ENABLE_DASHBOARD: "Enable LAN dashboard",
    DISABLE_DASHBOARD: "Disable LAN dashboard",
    EXPORT_DASHBOARD_CERT: "Export dashboard certificate",
}

message_box = bind(USER, "MessageBoxW", c.c_int, w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
get_message = bind(USER, "GetMessageW", c.c_int, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
dialog_message = bind(USER, "IsDialogMessageW", w.BOOL, w.HWND, c.POINTER(w.MSG))
post_quit = bind(USER, "PostQuitMessage", None, c.c_int)
set_timer = bind(USER, "SetTimer", UINT_PTR, w.HWND, UINT_PTR, w.UINT, w.LPVOID)
kill_timer = bind(USER, "KillTimer", w.BOOL, w.HWND, UINT_PTR)
set_text = bind(USER, "SetWindowTextW", w.BOOL, w.HWND, w.LPCWSTR)
get_text = bind(USER, "GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
send = bind(USER, "SendMessageW", LRESULT, w.HWND, w.UINT, UINT_PTR, LRESULT)
enable = bind(USER, "EnableWindow", w.BOOL, w.HWND, w.BOOL)
get_dpi_for_system = bind(USER, "GetDpiForSystem", w.UINT)
get_brush = bind(USER, "GetSysColorBrush", w.HBRUSH, c.c_int)
get_color = bind(USER, "GetSysColor", w.DWORD, c.c_int)
set_background = bind(GDI, "SetBkMode", c.c_int, w.HDC, c.c_int)
set_color = bind(GDI, "SetTextColor", w.DWORD, w.HDC, w.DWORD)
load_cursor = bind(USER, "LoadCursorW", w.HANDLE, w.HINSTANCE, w.LPVOID)
create_mutex = bind(KERNEL, "CreateMutexW", w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)

class SaveDialog(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("owner", w.HWND), ("instance", w.HINSTANCE),
        ("filter", w.LPCWSTR), ("custom", w.LPWSTR), ("custom_size", w.DWORD),
        ("filter_index", w.DWORD), ("file", w.LPWSTR), ("file_size", w.DWORD),
        ("file_title", w.LPWSTR), ("file_title_size", w.DWORD),
        ("initial_dir", w.LPCWSTR), ("title", w.LPCWSTR), ("flags", w.DWORD),
        ("offset", w.WORD), ("extension_offset", w.WORD), ("default_extension", w.LPCWSTR),
        ("data", w.LPARAM), ("hook", w.LPVOID), ("template", w.LPCWSTR),
        ("reserved", w.LPVOID), ("reserved_size", w.DWORD), ("extended_flags", w.DWORD),
    ]


common_dialogs = c.WinDLL("comdlg32")
save_file_name = bind(common_dialogs, "GetSaveFileNameW", w.BOOL, c.POINTER(SaveDialog))
dialog_error = bind(common_dialogs, "CommDlgExtendedError", w.DWORD)


def _record_admin_error(operation, error):
    try:
        from .staging_service_windows import record_admin_error

        record_admin_error(f"{operation} failed. {describe_error(error)}")
    except (ImportError, OSError, ValueError):
        pass  # Preserve the original error when the diagnostic log cannot be written.


def previously_selected():
    from .staging_service_windows import DEPLOYED

    root = DEPLOYED.parent
    for service in (STAGE_NAME, "HomeScreenTime"):
        try:
            return json.loads((root / service / "data" / "target.json").read_text(encoding="utf-8"))["sid"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return None


class Panel:
    def __init__(self, parent_sid):
        self.parent_sid = parent_sid
        self.accounts = []
        self.job = None
        self.weekly_running = False
        self.dashboard_start_error = None
        self.editing_week = False
        self.editing_dashboard = False
        self.diagnostics_open = False
        self.reveal_until = 0.0
        self.result = ""
        self.displayed = None
        self.widgets_ready = False
        self.fonts = []
        self.module = get_module(None)
        self.hwnd = None
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.proc = WNDPROC(self._message)
        set_dpi_context(-4)
        self.scale = (get_dpi_for_system() or 96) / 96

    def run(self):
        definition = WindowClass(
            procedure=self.proc, module=self.module, cursor=load_cursor(None, 32512),
            background=get_brush(5), name=CLASS,
        )
        if not register_class(c.byref(definition)):
            raise c.WinError(c.get_last_error())
        try:
            self.hwnd = create_window(
                0, CLASS, TITLE, 0x02CA0000, -2147483648, -2147483648,
                self._px(600), self._px(468), None, None, self.module, None,
            )
            if not self.hwnd:
                raise c.WinError(c.get_last_error())
            self._build()
            self.widgets_ready = True
            self._load_accounts()
            if not set_timer(self.hwnd, 1, 250, None):
                raise c.WinError(c.get_last_error())
            show_window(self.hwnd, 1)
            update_window(self.hwnd)
            self._loop()
        finally:
            self.worker.shutdown(wait=True)
            if self.hwnd:
                destroy_window(self.hwnd)
            for font in self.fonts:
                delete_object(font)
            unregister_class(CLASS, self.module)

    def _loop(self):
        message = w.MSG()
        while True:
            status = get_message(c.byref(message), None, 0, 0)
            if status == 0:
                return
            if status == -1:
                raise c.WinError(c.get_last_error())
            if not dialog_message(self.hwnd, c.byref(message)):
                translate_message(c.byref(message))
                dispatch_message(c.byref(message))

    def _px(self, value):
        return round(value * self.scale)

    def _font(self, size, weight=400):
        font = create_font(-self._px(size), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        if not font:
            raise c.WinError(c.get_last_error())
        self.fonts.append(font)
        return font

    def _add(self, kind, text, x, y, width, height, font, style=0, identifier=0):
        handle = create_window(
            0, kind, text, WS_CHILD_VISIBLE | style, self._px(x), self._px(y),
            self._px(width), self._px(height), self.hwnd, identifier or None, self.module, None,
        )
        if not handle:
            raise c.WinError(c.get_last_error())
        send(handle, 0x0030, font, 1)
        return handle

    def _build(self):
        ui = self._font(16)
        clock = self._font(42, 600)
        label = self._font(16, 600)
        self._add("STATIC", "Child’s Windows account", 24, 18, 520, 22, label)
        self.combo = self._add("COMBOBOX", "", 24, 47, 528, 210, ui, 0x00200003 | WS_TABSTOP, ACCOUNT)
        self.start_button = self._add("BUTTON", "Start protection", 24, 94, 176, 42, ui, WS_TABSTOP, START)
        self.stop_button = self._add("BUTTON", "Stop and restore", 391, 94, 161, 42, ui, WS_TABSTOP, STOP)
        self.timer = self._add("STATIC", "—", 24, 161, 510, 54, clock)
        self.status = self._add("STATIC", "", 26, 220, 525, 110, ui)
        self.week_button = self._add("BUTTON", "Weekly schedule", 24, 335, 165, 36, ui, WS_TABSTOP, EDIT_WEEK)
        self.log_button = self._add("BUTTON", "Open event log", 200, 335, 155, 36, ui, WS_TABSTOP, OPEN_LOG)
        diagnostics = self._add("BUTTON", "Diagnostics", 366, 335, 173, 36, ui, WS_TABSTOP, DIAGNOSTICS)
        self.dashboard_button = self._add("BUTTON", "LAN dashboard", 24, 381, 165, 34, ui, WS_TABSTOP, OPEN_DASHBOARD)
        export_log = self._add("BUTTON", "Export log…", 200, 381, 155, 34, ui, WS_TABSTOP, EXPORT_LOG)
        self.clear_log_button = self._add("BUTTON", "Clear logs…", 366, 381, 173, 34, ui, WS_TABSTOP, CLEAR_LOG)
        self.main_controls = (
            self.start_button, self.stop_button,
            self.timer, self.status, self.week_button, self.log_button, diagnostics,
            self.dashboard_button, export_log, self.clear_log_button,
        )
        self._build_week(ui, label)
        self._build_dashboard(ui, label)
        self.diagnostic_text = self._add("EDIT", "", 24, 123, 528, 235, ui, 0x00A00844 | WS_TABSTOP)
        self.diagnostic_controls = (
            self._add("STATIC", "Diagnostics · Last child desktop check", 24, 91, 528, 24, label),
            self.diagnostic_text,
            self._add("BUTTON", "Meter readings", 24, 378, 165, 36, ui, WS_TABSTOP, METER_READINGS),
            self._add("BUTTON", "Back", 455, 378, 97, 36, ui, WS_TABSTOP, DIAGNOSTICS_BACK),
        )
        for handle in self.diagnostic_controls:
            show_window(handle, 0)

    def _diagnostics(self, visible):
        from .staging_service_windows import stage_status

        if visible:
            status = stage_status()
            rows = list(status.get("alerts", []))
            for key in ("service_error", "network_error", "dashboard_error", "agent_error", "log_error"):
                if status.get(key):
                    rows.append(status[key])
            checks = status.get("desktop_checks", {})
            if checks:
                rows.append("Denied means the child account could not obtain access.")
                rows.extend(f"{name} — {result}" for name, result in checks.items())
            else:
                rows.append("Start protection and sign in as the child to collect checks.")
            set_text(self.diagnostic_text, "\r\n".join(rows))
        self.diagnostics_open = visible
        for handle in self.main_controls:
            show_window(handle, 0 if visible else 8)
        for handle in self.diagnostic_controls:
            show_window(handle, 8 if visible else 0)
        self._render()

    def _build_week(self, ui, label):
        self.week_controls = []
        self.week_rows = []
        self.zone_keys = []
        zone_label = self._add("STATIC", "Time zone", 24, 86, 100, 23, label)
        self.zone_picker = self._add("COMBOBOX", "", 123, 81, 429, 240, ui, 0x00200003 | WS_TABSTOP, ZONE)
        self.week_controls.extend((zone_label, self.zone_picker))
        for title, x, width in (
            ("Day", 24, 96), ("From", 123, 65), ("Until", 199, 65),
            ("Minutes", 275, 73), ("At expiry", 355, 197),
        ):
            self.week_controls.append(self._add("STATIC", title, x, 118, width, 22, label))
        for index, name in enumerate(DAYS):
            y = 142 + 28 * index
            name_label = self._add("STATIC", name, 24, y + 3, 96, 24, ui)
            fields = (
                self._add("EDIT", "", 123, y, 65, 25, ui, 0x00800080 | WS_TABSTOP),
                self._add("EDIT", "", 199, y, 65, 25, ui, 0x00800080 | WS_TABSTOP),
                self._add("EDIT", "", 275, y, 65, 25, ui, 0x00802080 | WS_TABSTOP, MINUTE_FIELD),
            )
            # ES_NUMBER filters typing only. Keep space for invalid pasted
            # strings so validation can reject them instead of clipping to 4.
            for field in fields:
                send(field, 0x00C5, 64, 0)
            mode = self._add("COMBOBOX", "", 355, y, 197, 116, ui, 0x00200003 | WS_TABSTOP)
            for title in ("Cut Internet", "Cut Internet, then sign out", "Sign out after warning"):
                entry = c.create_unicode_buffer(title)
                send(mode, 0x0143, 0, c.addressof(entry))
            self.week_rows.append((name_label, *fields, mode))
            self.week_controls.extend((name_label, *fields, mode))
        self.save_week_button = self._add("BUTTON", "Save", 24, 344, 100, 36, ui, WS_TABSTOP, SAVE_WEEK)
        self.start_week_button = self._add("BUTTON", "Save and start protection", 136, 344, 200, 36, ui, WS_TABSTOP, START_WEEK)
        self.week_back_button = self._add("BUTTON", "Back", 348, 344, 94, 36, ui, WS_TABSTOP, BACK)
        self.week_feedback = self._add("STATIC", "", 24, 385, 528, 24, ui)
        self.week_controls.extend((self.save_week_button, self.start_week_button, self.week_back_button, self.week_feedback))
        self._show_week(False)

    def _show_week(self, visible):
        self.editing_week = visible
        for handle in self.main_controls:
            show_window(handle, 0 if visible else 8)
        for handle in self.week_controls:
            show_window(handle, 8 if visible else 0)

    def _build_dashboard(self, ui, label):
        ip_label = self._add("STATIC", "This PC’s home-network IPv4 address", 24, 87, 520, 24, label)
        self.dashboard_address = self._add("EDIT", "", 24, 114, 220, 28, ui, 0x00800080 | WS_TABSTOP)
        send(self.dashboard_address, 0x00C5, 15, 0)
        password_label = self._add("STATIC", "Parent password (at least 14 characters)", 24, 155, 520, 24, label)
        self.dashboard_password = self._add("EDIT", "", 24, 182, 368, 28, ui, 0x008000A0 | WS_TABSTOP)
        send(self.dashboard_password, 0x00C5, 128, 0)
        eye_font = create_font(-self._px(19), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI Symbol")
        if eye_font:
            self.fonts.append(eye_font)
        self.reveal_password = self._add("BUTTON", "👁", 400, 181, 44, 29, eye_font or ui, WS_TABSTOP, REVEAL_PASSWORD)
        password_help = self._add("STATIC", "Leave blank to keep the existing password.", 24, 216, 528, 24, ui)
        url_label = self._add("STATIC", "Dashboard address (read only)", 24, 247, 520, 24, label)
        self.dashboard_url = self._add("EDIT", "", 24, 273, 368, 28, ui, 0x00800880 | WS_TABSTOP)
        self.dashboard_enable = self._add("BUTTON", "Enable and start", 24, 314, 169, 34, ui, WS_TABSTOP, ENABLE_DASHBOARD)
        disable_button = self._add("BUTTON", "Disable", 202, 314, 84, 34, ui, WS_TABSTOP, DISABLE_DASHBOARD)
        export = self._add("BUTTON", "Export certificate", 295, 314, 151, 34, ui, WS_TABSTOP, EXPORT_DASHBOARD_CERT)
        back = self._add("BUTTON", "Back", 455, 314, 97, 34, ui, WS_TABSTOP, DASHBOARD_BACK)
        self.dashboard_feedback = self._add("STATIC", "", 24, 358, 528, 62, ui)
        self.dashboard_actions = (disable_button, export, back)
        self.dashboard_controls = (
            ip_label, self.dashboard_address, password_label, self.dashboard_password, self.reveal_password, password_help,
            url_label, self.dashboard_url, self.dashboard_enable, *self.dashboard_actions, self.dashboard_feedback,
        )
        for handle in self.dashboard_controls:
            show_window(handle, 0)

    def _open_dashboard_setup(self):
        from .dashboard_setup_windows import DASHBOARD_CONFIG, default_address
        from .dashboard_settings import load_dashboard_settings
        from .staging_service_windows import stage_status

        current = load_dashboard_settings(DASHBOARD_CONFIG)
        set_text(self.dashboard_address, current.address if current else default_address())
        set_text(self.dashboard_password, "")
        self._mask_dashboard_password()
        set_text(self.dashboard_url, current.url if current and current.enabled else "")
        status = stage_status()
        feedback = status.get("dashboard_error")
        if not feedback:
            if status.get("dashboard_url") and self.weekly_running:
                feedback = "Export the certificate for any new parent devices."
            elif self.weekly_running:
                feedback = "Enable or update applies these settings to the running service."
            else:
                feedback = "Enable and start uses the saved weekly schedule."
        set_text(self.dashboard_feedback, feedback)
        self._show_dashboard_setup(True)

    def _show_dashboard_setup(self, visible):
        self.editing_dashboard = visible
        for handle in self.main_controls:
            show_window(handle, 0 if visible else 8)
        for handle in self.dashboard_controls:
            show_window(handle, 8 if visible else 0)
        if not visible:
            set_text(self.dashboard_password, "")
            self._mask_dashboard_password()
        self._render()

    def _dashboard_job(self, identifier):
        from .dashboard_setup_windows import disable_dashboard, export_dashboard_certificate

        if self.job or not self.editing_dashboard:
            return
        if identifier == ENABLE_DASHBOARD:
            start = not self.weekly_running
            selected = self._selection()
            if start and (selected is None or not self._confirm_start(selected)):
                return
            address = c.create_unicode_buffer(16)
            password = c.create_unicode_buffer(129)
            get_text(self.dashboard_address, address, len(address))
            get_text(self.dashboard_password, password, len(password))
            self.job = "dashboard_start" if start else "dashboard_enable", self.worker.submit(
                self._enable_dashboard, selected, address.value.strip(), password.value, start=start,
            )
            set_text(self.dashboard_password, "")
            self._mask_dashboard_password()
        elif identifier == DISABLE_DASHBOARD:
            self.job = "dashboard_disable", self.worker.submit(disable_dashboard)
        else:
            self.job = "dashboard_export", self.worker.submit(export_dashboard_certificate)
        set_text(self.dashboard_feedback, "Updating dashboard setup…")
        self._render()

    def _mask_dashboard_password(self):
        self.reveal_until = 0.0
        send(self.dashboard_password, 0x00CC, ord("•"), 0)  # EM_SETPASSWORDCHAR

    def _show_dashboard_password(self):
        if self.reveal_until:
            self._mask_dashboard_password()
        else:
            send(self.dashboard_password, 0x00CC, 0, 0)
            self.reveal_until = time.monotonic() + 3

    def _edit_week(self):
        from .clock_windows import windows_time_zones
        from .staging_service_windows import weekly_settings

        selected = self._selection()
        if selected is None:
            return
        schedule, _, zone = weekly_settings(selected.sid)
        if not self.zone_keys:
            self.zone_keys = sorted({entry.key for entry in windows_time_zones() if entry.key}, key=str.casefold)
            if not self.zone_keys:
                raise OSError("Windows did not provide any schedule time zones.")
            for key in self.zone_keys:
                entry = c.create_unicode_buffer("Israel (Jerusalem)" if key == ISRAEL_ZONE else key)
                send(self.zone_picker, 0x0143, 0, c.addressof(entry))
        if zone not in self.zone_keys:
            zone = ISRAEL_ZONE if ISRAEL_ZONE in self.zone_keys else self.zone_keys[0]
        send(self.zone_picker, 0x014E, self.zone_keys.index(zone), 0)
        values = []
        for day in schedule:
            start_h, start_m = divmod(day.start, 60)
            end_h, end_m = divmod(day.end, 60)
            values.append((f"{start_h:02d}:{start_m:02d}", f"{end_h:02d}:{end_m:02d}",
                           str(day.allowance), MODES.index(day.mode)))
        self._display_week(values, zone)
        set_text(self.week_feedback, "")
        self._show_week(True)
        self._render()

    def _display_week(self, values, zone):
        self.week_order = weekday_order(zone)
        for (name, start, end, allowance, mode), weekday in zip(self.week_rows, self.week_order):
            begin, finish, minutes, action = values[weekday]
            set_text(name, DAYS[weekday])
            set_text(start, begin)
            set_text(end, finish)
            set_text(allowance, minutes)
            send(mode, 0x014E, action, 0)

    def _displayed_week_values(self):
        values = [None] * len(DAYS)
        for (_, start, end, allowance, mode), weekday in zip(self.week_rows, self.week_order):
            fields = []
            for field in (start, end, allowance):
                buffer = c.create_unicode_buffer(65)
                get_text(field, buffer, len(buffer))
                fields.append(buffer.value)
            values[weekday] = (*fields, send(mode, 0x0147, 0, 0))
        return values

    def _selected_zone(self):
        index = send(self.zone_picker, 0x0147, 0, 0)
        if not 0 <= index < len(self.zone_keys):
            raise ValueError("Select a schedule time zone.")
        return self.zone_keys[index]

    def _weekly_form(self):
        zone = self._selected_zone()
        schedule = []
        for name, (start, end, allowance, action) in zip(DAYS, self._displayed_week_values()):
            try:
                amount = parse_minutes(allowance)
            except ValueError as error:
                raise ValueError(f"{name} — {error}") from error
            try:
                schedule.append({
                    "start": minute(start), "end": minute(end, end=True),
                    "allowance": amount, "mode": MODES[action] if action >= 0 else None,
                })
            except ValueError as error:
                raise ValueError(f"{name} requires 24-hour times and a whole number of minutes.") from error
        return parse_schedule(schedule), zone

    def _save_week(self):
        selected = self._selection()
        if self.job or not self.editing_week or selected is None:
            return
        schedule, zone = self._weekly_form()
        set_text(self.week_feedback, "Saving weekly schedule…")
        self.job = "save_week", self.worker.submit(self._save_week_settings, selected, schedule, zone)
        self._render()

    def _save_week_settings(self, selected, schedule, zone):
        from .staging_service_windows import save_weekly_schedule

        self._verify_child(selected)
        save_weekly_schedule(selected.sid, schedule, zone)

    def _confirm_start(self, selected):
        return message_box(
            self.hwnd, f"Start protection for {selected.label}? It runs after reboot. Outside allowed hours, "
            "Internet access pauses and the child is warned before sign-out. "
            "Use Stop and restore from Admin to end enforcement.",
            TITLE, 0x0134,
        ) == 6

    def _start_week(self, *, from_editor=False):
        selected = self._selection()
        if self.job or selected is None or from_editor != self.editing_week or self.editing_dashboard:
            return
        schedule, zone = self._weekly_form() if from_editor else (None, None)
        if not self._confirm_start(selected):
            return
        if from_editor:
            self._show_week(False)
        self.result = "Starting protection…"
        self.job = "weekly", self.worker.submit(
            self._start_with_dashboard, selected, schedule, zone,
        )
        self._render()

    def _open_log(self):
        from .staging_service_windows import ADMIN_ERROR_LOG, EVENT_LOG

        logs = [EVENT_LOG] if EventLog(EVENT_LOG).read() else []
        apps = EVENT_LOG.with_name(FOREGROUND_EVENTS_NAME)
        if EventLog(apps).read(month=datetime.now().strftime("%Y-%m")):
            logs.append(apps)
        if EventLog(ADMIN_ERROR_LOG).read(month=datetime.now().strftime("%Y-%m")):
            logs.append(ADMIN_ERROR_LOG)
        if not logs:
            message_box(self.hwnd, "No events have been recorded.", TITLE, 0x40)
            return
        notepad = Path(os.environ["SystemRoot"]) / "System32" / "notepad.exe"
        for path in logs:
            subprocess.Popen([str(notepad), str(path)])

    def _export_log(self):
        from .staging_service_windows import ADMIN_ERROR_LOG, EVENT_LOG

        today = datetime.now()
        report = combined_events(EventLog(EVENT_LOG), EventLog(ADMIN_ERROR_LOG), today)
        if not report:
            message_box(self.hwnd, "No events have been recorded.", TITLE, 0x40)
            return
        filename = c.create_unicode_buffer(export_log_name(today), 32768)
        form = SaveDialog(
            size=c.sizeof(SaveDialog), owner=self.hwnd, filter="Text files (*.txt)\0*.txt\0\0",
            filter_index=1, file=c.cast(filename, w.LPWSTR), file_size=len(filename),
            title=f"Export {APP_NAME} log", default_extension="txt",
            flags=0x800 | 0x8 | 0x2,  # Require an existing folder, keep the current directory, confirm overwrite.
        )
        if save_file_name(c.byref(form)):
            destination = Path(filename.value)
            if destination.resolve().is_relative_to(EVENT_LOG.parent.parent.resolve()):
                raise ValueError("Choose a folder outside the STASI installation, such as Downloads.")
            destination.write_text(report + "\n", encoding="utf-8-sig")
        elif error := dialog_error():
            raise OSError(f"Windows could not open the log export dialog (0x{error:04X}).")

    def _clear_logs(self):
        from .staging_service_windows import EVENT_LOG

        if self.job or message_box(
            self.hwnd, "Permanently clear the service, foreground app and Admin error logs?", TITLE, 0x0134,
        ) != 6:
            return
        clear_events(EVENT_LOG.parent)
        message_box(self.hwnd, "The current logs were cleared.", TITLE, 0x40)

    def _open_meter_readings(self):
        from .staging_service_windows import stage_status

        rows = []
        for reading in reversed(stage_status().get("meter_readings", [])):
            minutes, seconds = divmod(reading["remaining"], 60)
            keyboard = "recent" if reading["keyboard"] else "idle"
            mouse = "recent" if reading["mouse"] else "idle"
            pad = {None: "not detected", True: "recent", False: "idle"}[reading.get("controller")]
            gpu = {None: "unavailable", True: "active", False: "idle"}[reading["gpu_active"]]
            state = METER_STATUS.get(reading["state"], "Activity signal unavailable")
            rows.append(
                f"{reading['time']}   {reading['app']}\n"
                f"{state}. {minutes}:{seconds:02d} left.\n"
                f"Keyboard {keyboard} · Mouse {mouse} · Controller {pad} · Foreground GPU {gpu}"
            )
        message = "\n\n".join(rows) or "Start protection and use the child’s desktop."
        message_box(self.hwnd, message, "Recent meter readings", 0x40)

    def _load_accounts(self):
        self.result = "Reading standard Windows accounts…"
        self.job = "load", self.worker.submit(self._startup)
        self._render()

    def _startup(self):
        from .staging_service_windows import weekly_running

        return standard_accounts(self.parent_sid), weekly_running()

    def _selection(self):
        index = send(self.combo, 0x0147, 0, 0)
        return self.accounts[index] if 0 <= index < len(self.accounts) else None

    def _fill_accounts(self, accounts):
        self.accounts = accounts
        selected = previously_selected()
        index = 0 if len(accounts) == 1 else -1
        for number, account in enumerate(accounts):
            buffer = c.create_unicode_buffer(account.label)
            send(self.combo, 0x0143, 0, c.addressof(buffer))
            if selected == account.sid:
                index = number
        send(self.combo, 0x014E, index, 0)
        self.result = (
            "Protection is stopped. Review the weekly schedule or choose Start protection."
            if accounts else
            "Windows found no enabled standard account. Sign in as the parent and check the child's account type."
        )

    def _verify_child(self, selected):
        if not any(account.sid == selected.sid for account in standard_accounts(self.parent_sid)):
            raise PermissionError("This account is no longer an enabled standard user. Reopen the panel and choose again.")

    def _prepare_protection(self, selected, schedule=None, zone=None):
        from .staging_service_windows import start_integrated_test, weekly_settings

        self._verify_child(selected)
        if schedule is None:
            schedule, _, zone = weekly_settings(selected.sid)
        start_integrated_test(
            selected.sid, weekly=schedule, zone=zone,
            child_name=selected.full_name or selected.name,
        )

    def _start_with_dashboard(self, selected, schedule, zone):
        from .dashboard_setup_windows import enable_saved_dashboard
        from .staging_service_windows import stage_status

        self._prepare_protection(selected, schedule, zone)
        try:
            url = enable_saved_dashboard()
            if url is not None:
                deadline = time.monotonic() + 12
                status = {}
                while time.monotonic() < deadline:
                    status = stage_status()
                    if status.get("dashboard_url") == url:
                        return None
                    time.sleep(.2)
                raise OSError(status.get("dashboard_error") or "The LAN dashboard did not report that it was listening.")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return error
        return None

    def _enable_dashboard(self, selected, address, password, *, start):
        from .dashboard_setup_windows import apply_dashboard, prepare_dashboard

        settings = prepare_dashboard(address, password)
        if start:
            self._prepare_protection(selected)
        try:
            apply_dashboard(settings)
        except (OSError, subprocess.SubprocessError) as error:
            if not start:
                raise
            return None, error
        return settings, None

    def _stop(self):
        if self.job:
            return
        self.result = "Stopping protection and restoring Internet access…"
        self.job = "stop", self.worker.submit(self._stop_services)
        self._render()

    @staticmethod
    def _stop_services():
        stop_and_disable_service(STAGE_NAME)
        stop_and_disable_service()
        from .parent_controls import CONTROLS_NAME, clear_request_on_stop
        from .staging_service_windows import WEEKLY_SETTINGS
        clear_request_on_stop(WEEKLY_SETTINGS.with_name(CONTROLS_NAME))

    def _tick(self):
        if self.reveal_until and time.monotonic() >= self.reveal_until:
            self._mask_dashboard_password()
        if self.job and self.job[1].done():
            action, job = self.job
            self.job = None
            try:
                value = job.result()
                if action == "load":
                    accounts, self.weekly_running = value
                    self._fill_accounts(accounts)
                elif action == "weekly":
                    self.weekly_running = True
                    self.dashboard_start_error = str(value) if value else None
                    if value:
                        _record_admin_error("Restore LAN dashboard access", value)
                elif action == "save_week":
                    from .staging_service_windows import stage_status

                    message = "Saved."
                    if self.weekly_running:
                        try:
                            if not stage_status().get("live_weekly_settings"):
                                message = "Saved. Restart protection once to update the service."
                        except (OSError, ValueError):
                            pass  # The settings were saved even if service status is unavailable.
                    set_text(self.week_feedback, message)
                elif action in ("dashboard_enable", "dashboard_start"):
                    settings, error = value
                    if action == "dashboard_start":
                        self.weekly_running = True
                    if error:
                        _record_admin_error("Enable LAN dashboard", error)
                        set_text(self.dashboard_feedback, f"Protection is running. Dashboard setup failed. {error}")
                    else:
                        self.dashboard_start_error = None
                        set_text(self.dashboard_url, settings.url)
                        set_text(self.dashboard_feedback, "Dashboard enabled. Export the certificate for any new parent devices.")
                elif action == "dashboard_disable":
                    self.dashboard_start_error = None
                    set_text(self.dashboard_url, "")
                    set_text(self.dashboard_feedback, "LAN dashboard disabled.")
                elif action == "dashboard_export":
                    set_text(self.dashboard_feedback, f"Certificate saved in Downloads as {value.name}.")
                elif action == "stop":
                    self.weekly_running = False
                    self.result = "Protection stopped. Internet access restored and automatic startup disabled."
            except Exception as error:
                _record_admin_error(JOB_OPERATION.get(action, "Run Admin task"), error)
                if action == "save_week":
                    set_text(self.week_feedback, "Could not save the weekly schedule.")
                    message_box(self.hwnd, str(error), TITLE, 0x10)
                if action.startswith("dashboard_"):
                    set_text(self.dashboard_feedback, str(error))
                if action == "weekly":
                    self.weekly_running = False
                self.result = str(error)
        self._render()

    def _protection_status(self):
        from .staging_service_windows import stage_status

        status = stage_status()
        if status.get("service_error"):
            self.weekly_running = False
            return 0, status["service_error"]
        if status.get("weekly_error"):
            return status.get("remaining", 0), f"The service could not load the saved schedule. {status['weekly_error']}"
        if status.get("stage") in ("complete", "expired", "stopped"):
            self.weekly_running = False
            return 0, "Protection stopped. Network rules removed."
        if not status or status.get("stage") == "starting":
            return 0, "Starting protection…"
        network = status.get("network")
        sign_out_seconds = status.get("sign_out_seconds")
        if status.get("alerts"):
            return sign_out_seconds if sign_out_seconds is not None else status.get("remaining", 0), " ".join(status["alerts"])
        if sign_out_seconds is not None and network != "error":
            return sign_out_seconds, "Final save warning. Windows will sign out the child when this timer ends."
        if network == "blocked":
            message = status.get("sign_out_status") or "Weekly schedule is enforcing the network cutoff."
            return 0, message
        if network == "save_grace":
            return status.get("grace_seconds", 0), "Save grace. Access pauses when the game closes or this timer ends."
        error = status.get("network_error") or status.get("agent_error")
        if error:
            return status.get("remaining", 0), f"Protection diagnostic: {error}"
        error = self.dashboard_start_error or status.get("dashboard_error")
        if error:
            return status.get("remaining", 0), f"Protection is running. LAN dashboard could not start. {error}"
        if not status.get("telemetry_connected"):
            return status.get("remaining", 0), "Protection is running. Waiting for the child’s desktop."
        activity = METER_STATUS.get(status.get("state"), "Paused")
        app = status.get("foreground") or "no foreground app"
        return status.get("remaining", 0), f"{activity}. Foreground app is {app}."

    def _render(self):
        clock, message = "—", self.result
        if self.weekly_running and not self.job:
            seconds, message = self._protection_status()
            minutes, remainder = divmod(seconds, 60)
            if self.weekly_running:
                clock = f"{minutes:02d}:{remainder:02d}"
            self.result = message
        if self.displayed != (clock, message, self.weekly_running):
            self.displayed = clock, message, self.weekly_running
            set_text(self.timer, clock)
            set_text(self.status, message)
            set_text(self.start_button, "Restart protection" if self.weekly_running else "Start protection")
            set_text(self.dashboard_enable, "Enable or update" if self.weekly_running else "Enable and start")
        idle = not self.job
        child_selected = self._selection() is not None
        enable(self.combo, idle and not self.weekly_running and not self.editing_week
               and not self.editing_dashboard and not self.diagnostics_open)
        enable(self.start_button, idle and child_selected)
        enable(self.stop_button, idle)
        enable(self.week_button, idle and child_selected)
        enable(self.dashboard_button, idle)
        enable(self.clear_log_button, idle)
        for button in (self.save_week_button, self.start_week_button, self.week_back_button, *self.dashboard_actions):
            enable(button, idle)
        enable(self.dashboard_enable, idle and (self.weekly_running or child_selected))
        enable(self.reveal_password, idle)

    def _message(self, hwnd, message, param, detail):
        try:
            if message == WM_TIMER:
                self._tick()
                return 0
            if message == WM_COMMAND and self.widgets_ready:
                identifier = param & 0xFFFF
                if identifier == START:
                    self._start_week()
                elif identifier == EDIT_WEEK:
                    self._edit_week()
                elif identifier == START_WEEK:
                    self._start_week(from_editor=True)
                elif identifier == SAVE_WEEK:
                    self._save_week()
                elif identifier == BACK:
                    if self.job:
                        return 0
                    self._show_week(False)
                    self._render()
                elif identifier == OPEN_LOG:
                    self._open_log()
                elif identifier == EXPORT_LOG:
                    self._export_log()
                elif identifier == CLEAR_LOG:
                    self._clear_logs()
                elif identifier in (DIAGNOSTICS, DIAGNOSTICS_BACK):
                    self._diagnostics(identifier == DIAGNOSTICS)
                elif identifier == MINUTE_FIELD and param >> 16 == 0x0300 and self.editing_week:
                    feedback = ""
                    for name, (_, _, amount, _) in zip(DAYS, self._displayed_week_values()):
                        try:
                            parse_minutes(amount)
                        except ValueError as error:
                            feedback = f"{name} — {error}"
                            break
                    set_text(self.week_feedback, feedback)
                elif identifier == METER_READINGS:
                    self._open_meter_readings()
                elif identifier == OPEN_DASHBOARD:
                    self._open_dashboard_setup()
                elif identifier == REVEAL_PASSWORD and self.editing_dashboard and not self.job:
                    self._show_dashboard_password()
                elif identifier in (ENABLE_DASHBOARD, DISABLE_DASHBOARD, EXPORT_DASHBOARD_CERT):
                    self._dashboard_job(identifier)
                elif identifier == DASHBOARD_BACK and not self.job:
                    self._show_dashboard_setup(False)
                elif identifier == ZONE and param >> 16 == 1:  # CBN_SELCHANGE
                    self._display_week(self._displayed_week_values(), self._selected_zone())
                elif identifier == STOP:
                    self._stop()
                elif identifier == ACCOUNT:
                    self._render()
                return 0
            if message == WM_CLOSE:
                destroy_window(hwnd)
                return 0
            if message == WM_DESTROY:
                kill_timer(hwnd, 1)
                self.hwnd = None
                post_quit(0)
                return 0
            if message == 0x0138:  # WM_CTLCOLORSTATIC
                set_background(param, 1)
                set_color(param, get_color(8))
                return get_brush(5)
        except Exception as error:
            operation = "Refresh Admin panel"
            if message == WM_COMMAND:
                operation = COMMAND_OPERATION.get(param & 0xFFFF, "Use Admin panel")
            _record_admin_error(operation, error)
            message_box(hwnd, str(error), TITLE, 0x10)
            if message == WM_TIMER:
                kill_timer(hwnd, 1)
                destroy_window(hwnd)
            return 0
        return default_window(hwnd, message, param, detail)


def main():
    instance = None
    try:
        parent_sid = elevate_or_verify()
        if not parent_sid:
            return
        instance = create_mutex(None, False, "Local\\HomeScreenTimeStagingPanel")
        error = c.get_last_error()
        if not instance:
            raise c.WinError(error)
        if error == 183:
            message_box(None, "The Admin panel is already open.", TITLE, 0x40)
            return
        from .staging_service_windows import admin_panel_instance

        with admin_panel_instance() as acquired:
            if not acquired:
                message_box(None, "The Admin panel is already open on this PC.", TITLE, 0x40)
                return
            Panel(parent_sid).run()
    except Exception as error:
        _record_admin_error("Open Admin panel", error)
        message_box(None, str(error), TITLE, 0x10)
    finally:
        if instance:
            close_handle(instance)


if __name__ == "__main__":
    main()
