# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Win32 input sensor, GPU counters, and a non-activating warning window."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import PureWindowsPath
import math
import os
import re
import time

from .controller import ControllerMonitor
from .model import Signals

USER = c.WinDLL("user32", use_last_error=True)
KERNEL = c.WinDLL("kernel32", use_last_error=True)
GDI = c.WinDLL("gdi32", use_last_error=True)
WTS = c.WinDLL("wtsapi32", use_last_error=True)
PDH = c.WinDLL("pdh", use_last_error=True)
LRESULT = c.c_ssize_t
UINT_PTR = c.c_size_t
DWORD_PTR = c.c_size_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, UINT_PTR, LRESULT)
PID_PATTERN = re.compile(r"^pid_(\d+)_", re.IGNORECASE)

WM_INPUT = 0x00FF
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_NCHITTEST = 0x0084
WM_MOUSEACTIVATE = 0x0021
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
RID_INPUT = 0x10000003
RIDEV_INPUTSINK = 0x100
PDH_MORE_DATA = 0x800007D2
PDH_FMT_DOUBLE = 0x200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
EXEMPT = {"vlc.exe", "spotify.exe"}
# COLORREF uses BGR byte order. The palettes match composition_overlay.cpp.
NOTICE_COLORS = (
    (0x272019, 0x9BE2A2, 0xD2D6CA),
    (0x2D1F86, 0xAFA9FF, 0xE7E4FF),
    (0x083D8B, 0x68B3FF, 0xDDF2FF),
    (0xFFEEDC, 0x603C15, 0x5E4724),
    (0xCFF5E6, 0x1C4929, 0x2C4F35),
    (0xE6E3FB, 0x2E2378, 0x31295F),
    (0xD6EBFF, 0x0C3D74, 0x1F3659),
    (0xF0EDEC, 0x493829, 0x524539),
)


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = list(arguments)
    return function


class WindowClass(c.Structure):
    _fields_ = [
        ("style", w.UINT), ("procedure", WNDPROC), ("class_extra", c.c_int),
        ("window_extra", c.c_int), ("module", w.HINSTANCE), ("icon", w.HICON),
        ("cursor", w.HANDLE), ("background", w.HBRUSH), ("menu", w.LPCWSTR),
        ("name", w.LPCWSTR),
    ]


class RawDevice(c.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("target", w.HWND)]


class RawHeader(c.Structure):
    _fields_ = [("kind", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("param", UINT_PTR)]


class RawMouse(c.Structure):
    _fields_ = [
        ("flags", w.USHORT), ("buttons", w.DWORD), ("raw_buttons", w.DWORD),
        ("x", w.LONG), ("y", w.LONG), ("extra", w.DWORD),
    ]


class Paint(c.Structure):
    _fields_ = [
        ("dc", w.HDC), ("erase", w.BOOL), ("area", w.RECT), ("restore", w.BOOL),
        ("update", w.BOOL), ("reserved", w.BYTE * 32),
    ]


class Monitor(c.Structure):
    _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


class CounterValue(c.Union):
    _fields_ = [("float_value", c.c_double), ("long_value", w.LONG), ("large_value", c.c_int64)]


class CounterItem(c.Structure):
    _fields_ = [("name", w.LPWSTR), ("status", w.DWORD), ("value", CounterValue)]


get_module = bind(KERNEL, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
register_class = bind(USER, "RegisterClassW", w.ATOM, c.POINTER(WindowClass))
unregister_class = bind(USER, "UnregisterClassW", w.BOOL, w.LPCWSTR, w.HINSTANCE)
create_window = bind(
    USER, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
    c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID,
)
destroy_window = bind(USER, "DestroyWindow", w.BOOL, w.HWND)
default_window = bind(USER, "DefWindowProcW", LRESULT, w.HWND, w.UINT, UINT_PTR, LRESULT)
show_window = bind(USER, "ShowWindow", w.BOOL, w.HWND, c.c_int)
position_window = bind(
    USER, "SetWindowPos", w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT,
)
layer_attributes = bind(USER, "SetLayeredWindowAttributes", w.BOOL, w.HWND, w.DWORD, w.BYTE, w.DWORD)
invalidate = bind(USER, "InvalidateRect", w.BOOL, w.HWND, c.POINTER(w.RECT), w.BOOL)
validate = bind(USER, "ValidateRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
update_window = bind(USER, "UpdateWindow", w.BOOL, w.HWND)
peek_message = bind(USER, "PeekMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
translate_message = bind(USER, "TranslateMessage", w.BOOL, c.POINTER(w.MSG))
dispatch_message = bind(USER, "DispatchMessageW", LRESULT, c.POINTER(w.MSG))
register_input = bind(USER, "RegisterRawInputDevices", w.BOOL, c.POINTER(RawDevice), w.UINT, w.UINT)
raw_input = bind(USER, "GetRawInputData", w.UINT, w.HANDLE, w.UINT, w.LPVOID, c.POINTER(w.UINT), w.UINT)
foreground_window = bind(USER, "GetForegroundWindow", w.HWND)
window_pid = bind(USER, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
is_window = bind(USER, "IsWindow", w.BOOL, w.HWND)
open_process = bind(KERNEL, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
image_name = bind(KERNEL, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
close_handle = bind(KERNEL, "CloseHandle", w.BOOL, w.HANDLE)
monitor_from_window = bind(USER, "MonitorFromWindow", w.HANDLE, w.HWND, w.DWORD)
monitor_info = bind(USER, "GetMonitorInfoW", w.BOOL, w.HANDLE, c.POINTER(Monitor))
get_dpi = bind(USER, "GetDpiForWindow", w.UINT, w.HWND)
set_dpi_context = bind(USER, "SetProcessDpiAwarenessContext", w.BOOL, w.HANDLE)
client_rect = bind(USER, "GetClientRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
begin_paint = bind(USER, "BeginPaint", w.HDC, w.HWND, c.POINTER(Paint))
end_paint = bind(USER, "EndPaint", w.BOOL, w.HWND, c.POINTER(Paint))
fill_rect = bind(USER, "FillRect", c.c_int, w.HDC, c.POINTER(w.RECT), w.HBRUSH)
draw_text = bind(USER, "DrawTextW", c.c_int, w.HDC, w.LPCWSTR, c.c_int, c.POINTER(w.RECT), w.UINT)
solid_brush = bind(GDI, "CreateSolidBrush", w.HBRUSH, w.DWORD)
delete_object = bind(GDI, "DeleteObject", w.BOOL, w.HGDIOBJ)
select_object = bind(GDI, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ)
text_color = bind(GDI, "SetTextColor", w.DWORD, w.HDC, w.DWORD)
background_mode = bind(GDI, "SetBkMode", c.c_int, w.HDC, c.c_int)
create_font = bind(
    GDI, "CreateFontW", w.HFONT, *(c.c_int,) * 5, *(w.DWORD,) * 8, w.LPCWSTR,
)
register_session = bind(WTS, "WTSRegisterSessionNotification", w.BOOL, w.HWND, w.DWORD)
unregister_session = bind(WTS, "WTSUnRegisterSessionNotification", w.BOOL, w.HWND)
open_query = bind(PDH, "PdhOpenQueryW", w.DWORD, w.LPCWSTR, DWORD_PTR, c.POINTER(w.HANDLE))
add_counter = bind(PDH, "PdhAddEnglishCounterW", w.DWORD, w.HANDLE, w.LPCWSTR, DWORD_PTR, c.POINTER(w.HANDLE))
collect_data = bind(PDH, "PdhCollectQueryData", w.DWORD, w.HANDLE)
counter_array = bind(
    PDH, "PdhGetFormattedCounterArrayW", w.DWORD, w.HANDLE, w.DWORD,
    c.POINTER(w.DWORD), c.POINTER(w.DWORD), w.LPVOID,
)
close_query = bind(PDH, "PdhCloseQuery", w.DWORD, w.HANDLE)


def process_name(pid):
    if not pid:
        return ""
    handle = open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buffer = c.create_unicode_buffer(32768)
        length = w.DWORD(len(buffer))
        if image_name(handle, 0, buffer, c.byref(length)):
            return PureWindowsPath(buffer.value).name
        return ""
    finally:
        close_handle(handle)


def pid_of(window):
    pid = w.DWORD()
    if window:
        window_pid(window, c.byref(pid))
    return pid.value


class Gpu:
    def __init__(self):
        self.query = w.HANDLE()
        self.counter = w.HANDLE()
        if open_query(None, 0, c.byref(self.query)) == 0:
            status = add_counter(
                self.query, r"\GPU Engine(*)\Utilization Percentage", 0, c.byref(self.counter),
            )
            if status == 0:
                collect_data(self.query)
            else:
                self.close()

    def collect(self, pid):
        if not self.counter or collect_data(self.query) != 0:
            return None
        size, count = w.DWORD(), w.DWORD()
        status = counter_array(self.counter, PDH_FMT_DOUBLE, c.byref(size), c.byref(count), None)
        if status != PDH_MORE_DATA or not size.value or size.value > 32 * 1024 * 1024:
            return None
        buffer = c.create_string_buffer(size.value)
        if counter_array(self.counter, PDH_FMT_DOUBLE, c.byref(size), c.byref(count), buffer) != 0:
            return None
        peak = 0.0
        valid = False
        for item in c.cast(buffer, c.POINTER(CounterItem))[:count.value]:
            value = item.value.float_value
            match = PID_PATTERN.match(item.name or "")
            if item.status in (0, 1) and match and math.isfinite(value):
                valid = True
                if int(match[1]) == pid:
                    peak = max(peak, value)
        return peak if valid else None

    def close(self):
        if self.query:
            close_query(self.query)
        self.query = w.HANDLE()
        self.counter = w.HANDLE()


def _controller_target():
    window = foreground_window() or 0
    return window, pid_of(window)


class Desktop:
    """All Win32 messages and sampling run on the interactive thread."""

    CLASS = "HomeScreenTimePilot"

    def __init__(self, *, composed=False, capture_activity=True, initially_topmost=False):
        set_dpi_context(-4)
        self.module = get_module(None)
        self.class_name = self.CLASS + "InitiallyTopmost" if initially_topmost else self.CLASS
        self.hwnd = None
        self.gpu = None
        self.controller = None
        self.composed = composed
        self.renderer = None
        self.session_registered = False
        self.procedure = WNDPROC(self._window_proc)
        self.raw_buffer = c.create_string_buffer(128)
        self.position = (0, 0)
        self.context = (0, 0)
        self.name = ""
        self.key_at = self.mouse_at = None
        self.locked = False
        self.notice = None
        self.last_raise = 0.0
        self.overlay_anchor = 0
        self.scale = 1
        window_class = WindowClass(procedure=self.procedure, module=self.module, name=self.class_name)
        if not register_class(c.byref(window_class)):
            raise c.WinError(c.get_last_error())
        try:
            ex_style = 0x08000000 | 0x00000080 | 0x00000020  # NOACTIVATE, TOOLWINDOW, TRANSPARENT
            ex_style |= 0x00200000 if composed else 0x00080000  # NOREDIRECTIONBITMAP or LAYERED
            if initially_topmost:
                ex_style |= 0x00000008  # WS_EX_TOPMOST
            self.hwnd = create_window(
                ex_style, self.class_name, "Screen time warning", 0x80000000, 0, 0, 1, 1,
                None, None, self.module, None,
            )
            if not self.hwnd:
                raise c.WinError(c.get_last_error())
            if composed:
                from .composition import CompositionRenderer

                self.renderer = CompositionRenderer(self.hwnd)
            elif not layer_attributes(self.hwnd, 0, 255, 2):
                raise c.WinError(c.get_last_error())
            if capture_activity:
                devices = (RawDevice * 2)(
                    RawDevice(1, 2, RIDEV_INPUTSINK, self.hwnd),
                    RawDevice(1, 6, RIDEV_INPUTSINK, self.hwnd),
                )
                if not register_input(devices, len(devices), c.sizeof(RawDevice)):
                    raise c.WinError(c.get_last_error())
                self.gpu = Gpu()
                self.controller = ControllerMonitor(_controller_target)
                self.controller.start()
            self.session_registered = bool(register_session(self.hwnd, 0))
        except BaseException:
            self.close()
            raise

    def _target(self):
        window = foreground_window() or 0
        pid = pid_of(window)
        if self.context != (window, pid):
            self.context = window, pid
            self.name = process_name(pid)
            self.key_at = self.mouse_at = None
        return window, pid

    def _input(self, handle):
        size = w.UINT(len(self.raw_buffer))
        nread = raw_input(handle, RID_INPUT, self.raw_buffer, c.byref(size), c.sizeof(RawHeader))
        if nread == 0xFFFFFFFF or nread < c.sizeof(RawHeader) or self.locked:
            return
        header = RawHeader.from_buffer(self.raw_buffer)
        offset = c.sizeof(RawHeader)
        if not self._target()[1]:
            return
        now = time.monotonic()
        if header.kind == 1 and nread >= offset + 4:
            # Only inspect the make/break flag. Key codes are never retained.
            if not c.c_ushort.from_buffer(self.raw_buffer, offset + 2).value & 1:
                self.key_at = now
        elif header.kind == 0 and nread >= offset + c.sizeof(RawMouse):
            mouse = RawMouse.from_buffer(self.raw_buffer, offset)
            if mouse.flags & 1:
                moved = (mouse.x, mouse.y) != self.position
                self.position = mouse.x, mouse.y
            else:
                moved = bool(mouse.x or mouse.y)
            if moved or mouse.buttons & 0xFFFF:
                self.mouse_at = now

    def _window_proc(self, hwnd, message, param, detail):
        if message == WM_INPUT:
            self._input(detail)
        elif message == WM_PAINT:
            if self.composed:
                validate(hwnd, None)
            else:
                self._paint(hwnd)
            return 0
        elif self.composed and message == WM_NCHITTEST:
            return -1  # HTTRANSPARENT
        elif self.composed and message == WM_MOUSEACTIVATE:
            return 3  # MA_NOACTIVATE
        elif message == WM_CLOSE:
            return 0
        elif message == WM_WTSSESSION_CHANGE and param in (WTS_SESSION_LOCK, WTS_SESSION_UNLOCK):
            self.locked = param == WTS_SESSION_LOCK
            if self.controller:
                self.controller.reset(self.locked)
            self.key_at = self.mouse_at = None
            if self.locked:
                self.hide()
        return default_window(hwnd, message, param, detail)

    def pump(self):
        message = w.MSG()
        for _ in range(2048):
            if not peek_message(c.byref(message), None, 0, 0, 1):
                break
            translate_message(c.byref(message))
            dispatch_message(c.byref(message))
        now = time.monotonic()
        if self.notice and now - self.last_raise >= 0.25:
            window = foreground_window() or self.overlay_anchor
            if window != self.overlay_anchor:
                self._place(window)
            else:
                position_window(self.hwnd, -1, 0, 0, 0, 0, 0x0010 | 0x0001 | 0x0002 | 0x0040)
            self.last_raise = now

    def sample(self):
        window, pid = self._target()
        if self.locked:
            return Signals()
        if pid == os.getpid():
            # Reading the tray is exempt. This helper must never become the
            # game the service waits for the child to close during save grace.
            return Signals(foreground="STASI", window=window, exempt=True)
        excepted = self.name.lower() in EXEMPT
        connected, last = self.controller.sample((window, pid), time.monotonic())
        return Signals(
            foreground=self.name, window=window, pid=pid, keyboard_at=self.key_at,
            mouse_at=self.mouse_at, gpu=self.gpu.collect(pid), exempt=excepted,
            online=not window or bool(self.name),
            controller_connected=connected, controller_at=last,
        )

    def show(self, notice, window):
        if self.locked:
            return False
        self.notice = notice
        self._place(foreground_window() or window)
        self.last_raise = time.monotonic()
        return True

    def update_notice(self, notice):
        if self.notice is None:
            return
        self.notice = notice
        if self.renderer:
            rect = w.RECT()
            if client_rect(self.hwnd, c.byref(rect)) and rect.right and rect.bottom:
                self.renderer.draw(rect.right, rect.bottom, round(self.scale * 96), notice)
        else:
            invalidate(self.hwnd, None, False)
            update_window(self.hwnd)

    def _place(self, window):
        monitor = Monitor(size=c.sizeof(Monitor))
        if not monitor_info(monitor_from_window(window or self.hwnd, 2), c.byref(monitor)):
            if self.composed:
                raise c.WinError(c.get_last_error())
            return
        self.overlay_anchor = window
        dpi = get_dpi(window or self.hwnd) or 96
        self.scale = dpi / 96
        width = min(int(662.5 * self.scale), monitor.work.right - monitor.work.left)
        height = int(131.25 * self.scale)
        x = monitor.work.left + (monitor.work.right - monitor.work.left - width) // 2
        y = monitor.work.top + int(22 * self.scale)
        if self.renderer:
            self.renderer.draw(width, height, dpi, self.notice)
        placed = position_window(self.hwnd, -1, x, y, width, height, 0x0010 | 0x0040)
        if self.composed:
            if not placed:
                raise c.WinError(c.get_last_error())
        else:
            invalidate(self.hwnd, None, False)
            update_window(self.hwnd)

    def _paint(self, hwnd):
        paint = Paint()
        dc = begin_paint(hwnd, c.byref(paint))
        if not dc:
            return
        try:
            rect = w.RECT()
            client_rect(hwnd, c.byref(rect))
            background_color, accent_color, detail_color = NOTICE_COLORS[self.notice.palette if self.notice else 0]
            background = solid_brush(background_color)
            accent = solid_brush(accent_color)
            try:
                fill_rect(dc, c.byref(rect), background)
                line = w.RECT(0, 0, rect.right, max(2, int(3 * self.scale)))
                fill_rect(dc, c.byref(line), accent)
            finally:
                delete_object(background)
                delete_object(accent)
            if self.notice:
                background_mode(dc, 1)
                title_color = accent_color if self.notice.tone else 0xF6F7F5
                self._text(dc, self.notice.title, rect.right, 23, 30, 700, title_color)
                self._text(dc, self.notice.detail, rect.right, 71, 20, 600, detail_color)
        finally:
            end_paint(hwnd, c.byref(paint))

    def _text(self, dc, text, width, top, size, weight, color):
        font = create_font(-int(size * self.scale), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        previous = select_object(dc, font)
        try:
            text_color(dc, color)
            side = int(30 * self.scale)
            area = w.RECT(side, int(top * self.scale), width - side, int((top + 40) * self.scale))
            draw_text(dc, text, len(text), c.byref(area), 0x20 | 0x800 | 0x8000)
        finally:
            if previous:
                select_object(dc, previous)
            delete_object(font)

    def hide(self):
        self.notice = None
        if self.hwnd:
            show_window(self.hwnd, 0)

    def alive(self, window, pid):
        return bool(window and is_window(window) and pid_of(window) == pid)

    def close(self):
        if self.controller:
            self.controller.close()
        if self.renderer:
            self.renderer.close()
            self.renderer = None
        if self.gpu:
            self.gpu.close()
        if self.hwnd:
            if self.session_registered:
                unregister_session(self.hwnd)
            destroy_window(self.hwnd)
            self.hwnd = None
        unregister_class(self.class_name, self.module)
