# Project: STASI
# Date: 2026-12-28
# Author: Vadim K.Riez

"""Win32 notification icon and a modeless popup on the child's UI thread."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager
import time

from . import windows as win
from .tray import CHILD_TITLE, COLORS
from .tray_art import DARK_INK, LIGHT_INK, monitor_resource, rounded_dib
from .tray_panel import BUTTONS, CHOICES, ICON_SIZE, CLOSE, REQUEST, SOUND, SWITCH, caption, draw_button, draw_panel, placement

SHELL = c.WinDLL("shell32", use_last_error=True)
CALLBACK = 0x8001  # WM_APP + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETFOCUS, NIM_SETVERSION = range(5)
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 1, 2, 4, 0x80
NIN_SELECT, NIN_KEYSELECT = 0x400, 0x401
WM_CONTEXTMENU, WM_LBUTTONUP, WM_RBUTTONUP = 0x7B, 0x202, 0x205
WM_ACTIVATE, WM_COMMAND, WM_DRAWITEM, WM_KEYDOWN = 6, 0x111, 0x2B, 0x100
WM_SETTINGCHANGE, WM_THEMECHANGED, WM_SYSCOLORCHANGE = 0x1A, 0x031A, 0x15
SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 4, 0x10, 0x40
ICON_ID = 1


class IconData(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("hwnd", w.HWND), ("id", w.UINT), ("flags", w.UINT),
        ("callback", w.UINT), ("icon", w.HICON), ("tip", w.WCHAR * 128),
        ("state", w.DWORD), ("mask", w.DWORD), ("info", w.WCHAR * 256),
        ("version", w.UINT), ("title", w.WCHAR * 64), ("info_flags", w.DWORD),
        ("guid", w.DWORD * 4), ("balloon", w.HICON),
    ]


class IconId(c.Structure):
    _fields_ = [("size", w.DWORD), ("hwnd", w.HWND), ("id", w.UINT), ("guid", w.DWORD * 4)]


class DrawItem(c.Structure):
    _fields_ = [
        ("kind", w.UINT), ("id", w.UINT), ("index", w.UINT), ("action", w.UINT),
        ("state", w.UINT), ("hwnd", w.HWND), ("dc", w.HDC), ("area", w.RECT),
        ("data", win.UINT_PTR),
    ]


notify_icon = win.bind(SHELL, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(IconData))
icon_rect = win.bind(SHELL, "Shell_NotifyIconGetRect", w.LONG, c.POINTER(IconId), c.POINTER(w.RECT))
register_message = win.bind(win.USER, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
get_cursor = win.bind(win.USER, "GetCursorPos", w.BOOL, c.POINTER(w.POINT))
monitor_at = win.bind(win.USER, "MonitorFromPoint", w.HANDLE, w.POINT, w.DWORD)
load_cursor = win.bind(win.USER, "LoadCursorW", w.HANDLE, w.HINSTANCE, w.LPVOID)
activate = win.bind(win.USER, "SetForegroundWindow", w.BOOL, w.HWND)
focus = win.bind(win.USER, "SetFocus", w.HWND, w.HWND)
set_text = win.bind(win.USER, "SetWindowTextW", w.BOOL, w.HWND, w.LPCWSTR)
enable_window = win.bind(win.USER, "EnableWindow", w.BOOL, w.HWND, w.BOOL)
create_icon = win.bind(win.USER, "CreateIconFromResourceEx", w.HICON, w.LPVOID, w.DWORD,
                       w.BOOL, w.DWORD, c.c_int, c.c_int, w.UINT)
destroy_icon = win.bind(win.USER, "DestroyIcon", w.BOOL, w.HICON)
draw_icon = win.bind(win.USER, "DrawIconEx", w.BOOL, w.HDC, c.c_int, c.c_int, w.HICON,
                     c.c_int, c.c_int, w.UINT, w.HBRUSH, w.UINT)
system_metric = win.bind(win.USER, "GetSystemMetrics", c.c_int, c.c_int)
draw_dib = win.bind(win.GDI, "SetDIBitsToDevice", c.c_int, w.HDC, c.c_int, c.c_int,
                    w.DWORD, w.DWORD, c.c_int, c.c_int, w.UINT, w.UINT, w.LPVOID, w.LPVOID, w.UINT)
create_dc = win.bind(win.GDI, "CreateCompatibleDC", w.HDC, w.HDC)
delete_dc = win.bind(win.GDI, "DeleteDC", w.BOOL, w.HDC)
bitmap = win.bind(win.GDI, "CreateCompatibleBitmap", w.HBITMAP, w.HDC, c.c_int, c.c_int)
blit = win.bind(win.GDI, "BitBlt", w.BOOL, w.HDC, *(c.c_int,) * 4, w.HDC, c.c_int, c.c_int, w.DWORD)


def _taskbar_ink(previous):
    """Use the child's Windows mode, which can differ from their app mode."""
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            light, kind = winreg.QueryValueEx(key, "SystemUsesLightTheme")
        if kind == winreg.REG_DWORD and light in (0, 1):
            return DARK_INK if light else LIGHT_INK
    except (ImportError, OSError):
        pass
    return previous


def _monitor_icon(color, size, outline=DARK_INK):
    data = monitor_resource(color, size, outline)
    icon = create_icon((c.c_ubyte * len(data)).from_buffer(data), len(data), True, 0x30000, size, size, 0)
    if not icon:
        raise c.WinError(c.get_last_error())
    return icon


def _rgb(color):
    return int.from_bytes(bytes.fromhex(color[1:]), "little")


@contextmanager
def _buffer(dc, width, height):
    """Present the complete panel or owner-drawn control in a single copy."""
    buffer = create_dc(dc)
    image = bitmap(dc, width, height)
    try:
        if not buffer or not image:
            yield dc
            return
        old = win.select_object(buffer, image)
        try:
            yield buffer
            blit(dc, 0, 0, width, height, buffer, 0, 0, 0xCC0020)
        finally:
            win.select_object(buffer, old)
    finally:
        if image:
            win.delete_object(image)
        if buffer:
            delete_dc(buffer)


class Painter:
    def __init__(self, dc, scale, icon=None):
        self.dc, self.scale, self.handle = dc, scale, icon
        win.background_mode(dc, 1)

    def px(self, n):
        return round(n * self.scale)

    def rect(self, x, y, width, height):
        return w.RECT(self.px(x), self.px(y), self.px(x + width), self.px(y + height))

    def text(self, value, x, y, width, height, size, color, weight=400, align="left"):
        font = win.create_font(-self.px(size), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        previous = win.select_object(self.dc, font)
        try:
            win.text_color(self.dc, _rgb(color))
            area = self.rect(x, y, width, height)
            flags = 0x8824 | {"left": 0, "center": 1, "right": 2}[align]  # Single line, no mnemonics
            win.draw_text(self.dc, value, -1, c.byref(area), flags)
        finally:
            win.select_object(self.dc, previous)
            win.delete_object(font)

    def box(self, x, y, width, height, color, radius=0, background="#ffffff", progress=None):
        area = self.rect(x, y, width, height)
        if radius:
            cx, cy = area.right - area.left, area.bottom - area.top
            if progress:
                fraction, fill = progress
                progress = (round(fraction * cx), fill)
            header, pixels = rounded_dib(cx, cy, self.px(radius), color, background, progress)
            if draw_dib(self.dc, area.left, area.top, cx, cy, 0, 0, 0, cy, pixels, header, 0):
                return
        brush = win.solid_brush(_rgb(color))
        try:
            win.fill_rect(self.dc, c.byref(area), brush)
        finally:
            win.delete_object(brush)

    def icon(self, x, y, size):
        draw_icon(self.dc, self.px(x), self.px(y), self.handle, self.px(size), self.px(size), 0, None, 3)


class ChildPopup:
    CLASS = "STASI.ChildTime"

    def __init__(self, feed):
        self.feed = feed
        self.module = win.get_module(None)
        self.taskbar_created = register_message("TaskbarCreated")
        self.callback = win.WNDPROC(self._message)
        self.hwnd = None
        self.buttons = {}
        self.icons = {}
        self.view = feed.view
        self.visible = self.weekly = False
        self.sound_state = self._sound_state()
        self.selection = None
        self.request_status = self.view.request_status
        self.keyboard_focus = False
        self.scale = 1
        self.published = None
        self.retry_at = 0
        self.tray_ink = LIGHT_INK
        self.theme_check_at = 0

    def create(self):
        cls = win.WindowClass(style=0x20000, procedure=self.callback, module=self.module,
                              cursor=load_cursor(None, 32512), name=self.CLASS)
        if not win.register_class(c.byref(cls)):
            raise c.WinError(c.get_last_error())
        # Hidden top-level window receives TaskbarCreated even when the popup is closed.
        self.hwnd = win.create_window(0x88, self.CLASS, CHILD_TITLE, 0x82000000,
                                      0, 0, 1, 1, None, None, self.module, None)
        if not self.hwnd:
            raise c.WinError(c.get_last_error())
        for key in (*BUTTONS, *CHOICES):
            style = 0x5001000B  # WS_CHILD | VISIBLE | TABSTOP | BS_OWNERDRAW
            if key in CHOICES:
                style &= ~0x10000000  # Hidden outside the picker.
            if key == REQUEST and self.request_status:
                style = 0x5800000B
            button = win.create_window(0, "BUTTON", caption(key, False), style,
                                       0, 0, 1, 1, self.hwnd, key, self.module, None)
            if not button:
                raise c.WinError(c.get_last_error())
            self.buttons[key] = button

    def _icon(self, size, outline=DARK_INK):
        key = (self.view.color, size, outline)
        if key not in self.icons:
            self.icons[key] = _monitor_icon(COLORS[self.view.color], size, outline)
        return self.icons[key]

    def _notify(self, action):
        data = IconData(size=c.sizeof(IconData), hwnd=self.hwnd, id=ICON_ID)
        if action in (NIM_ADD, NIM_MODIFY):
            data.flags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
            size = system_metric(49) or 16  # SM_CXSMICON, system taskbar DPI
            data.callback, data.icon, data.tip = CALLBACK, self._icon(size, self.tray_ink), self.view.tooltip
        elif action == NIM_SETVERSION:
            data.version = 4
        return notify_icon(action, c.byref(data))

    def _sound_state(self):
        return self.view.overlay_sound, self.feed.saving_sound, self.view.sound_error

    def refresh(self, now):
        if self.visible and self.feed.locked:
            self.hide()
        if self.view != self.feed.view:
            self.view = self.feed.view
            if self.visible:
                win.invalidate(self.hwnd, None, False)
        if self.sound_state != self._sound_state():
            self.sound_state = self._sound_state()
            if self.visible:
                set_text(self.buttons[SOUND], caption(SOUND, self.weekly, None, "", *self.sound_state))
                win.invalidate(self.buttons[SOUND], None, False)
        status = "Sending…" if self.feed.sending else self.view.request_status
        if status != self.request_status:
            self.request_status = status
            if self.visible:
                self._buttons(None if status else self.selection)
        if now >= self.theme_check_at:
            self.tray_ink = _taskbar_ink(self.tray_ink)
            self.theme_check_at = now + 15  # Also recover from a missed settings broadcast.
        signature = self.view.color, self.view.tooltip, self.tray_ink
        if self.published == signature or now < self.retry_at:
            return
        if self.published is not None and self._notify(NIM_MODIFY):
            self.published = signature
            return
        # Explorer may be starting, restarting or not responding. Retry at a bounded rate.
        self.published = None
        if self._notify(NIM_ADD) or self._notify(NIM_MODIFY):
            self._notify(NIM_SETVERSION)
            self.published = signature
            self.feed.status = "Ready"
        else:
            self.retry_at = now + 5
            self.feed.status = "Waiting for Windows Explorer"

    def _placement(self):
        point, rect = w.POINT(), w.RECT()
        item = IconId(size=c.sizeof(IconId), hwnd=self.hwnd, id=ICON_ID)
        if icon_rect(c.byref(item), c.byref(rect)) == 0:
            point = w.POINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        elif not get_cursor(c.byref(point)):
            raise c.WinError(c.get_last_error())
        info = win.Monitor(size=c.sizeof(win.Monitor))
        if not win.monitor_info(monitor_at(point, 2), c.byref(info)):
            raise c.WinError(c.get_last_error())
        if not self.visible:
            # Position the hidden window on the right monitor before measuring its DPI.
            win.position_window(self.hwnd, None, point.x, point.y, 1, 1, SWP_NOACTIVATE | SWP_NOZORDER)
        r = info.work
        return placement((r.left, r.top, r.right, r.bottom), (point.x, point.y), win.get_dpi(self.hwnd) or 96)

    def _buttons(self, selection):
        self.selection = selection
        enable_window(self.buttons[REQUEST], not self.request_status)
        for key, button in self.buttons.items():
            if key in CHOICES:
                win.show_window(button, 5 if selection else 0)
            elif key == SOUND:
                win.show_window(button, 0 if selection else 5)
            set_text(button, caption(key, self.weekly, selection, self.request_status, *self.sound_state))
            win.invalidate(button, None, False)
        win.invalidate(self.hwnd, None, False)

    def show(self, weekly):
        if self.feed.locked:
            return
        x, y, width, height, self.scale = self._placement()
        self.weekly = weekly
        self.request_status = "Sending…" if self.feed.sending else self.view.request_status
        self._buttons(None)
        for key, button in self.buttons.items():
            left, top, wide, high = CHOICES[key] if key in CHOICES else BUTTONS[key]
            # Match the painted control size and mirror the outside margins.
            cx, cy = round(wide * self.scale), round(high * self.scale)
            x0 = width - round(BUTTONS[SWITCH][0] * self.scale) - cx if key == REQUEST else round(left * self.scale)
            win.position_window(button, None, x0, round(top * self.scale), cx, cy,
                                SWP_NOZORDER | SWP_NOACTIVATE)
        self.visible = True
        win.position_window(self.hwnd, -1, x, y, width, height, SWP_SHOWWINDOW)
        activate(self.hwnd)
        focus(self.buttons[SWITCH])
        win.invalidate(self.hwnd, None, False)
        win.invalidate(self.buttons[SWITCH], None, False)

    def hide(self):
        if self.visible:
            self.visible = False
            win.show_window(self.hwnd, 0)

    def _paint(self, hwnd):
        paint, rect = win.Paint(), w.RECT()
        dc = win.begin_paint(hwnd, c.byref(paint))
        try:
            if not dc or not win.client_rect(hwnd, c.byref(rect)) or not self.visible:
                return
            with _buffer(dc, rect.right, rect.bottom) as buffer:
                icon = self._icon(round(ICON_SIZE * self.scale))
                draw_panel(Painter(buffer, self.scale, icon), self.view, self.weekly, self.selection)
        finally:
            win.end_paint(hwnd, c.byref(paint))

    def _click(self, key):
        if key == CLOSE:
            self.hide()
        elif key == SOUND and self.visible and not self.selection:
            self.feed.toggle_sound()
        elif key == SWITCH:
            if self.selection:
                self._buttons(None)
            else:
                self.show(not self.weekly)
        elif key == REQUEST and not self.request_status and self.visible:
            if self.selection:
                self.feed.ask(self.selection)
                self.request_status = "Sending…" if self.feed.sending else self.feed.view.request_status
                self._buttons(None)
                focus(self.buttons[SWITCH])
            else:
                self._buttons(15)
                focus(self.buttons[15])
        elif key in CHOICES and self.selection:
            self._buttons(key)

    def _message(self, hwnd, msg, param, detail):
        try:
            if msg == CALLBACK:
                event = detail & 0xFFFF
                if event in (NIN_SELECT, NIN_KEYSELECT, WM_LBUTTONUP, WM_CONTEXTMENU, WM_RBUTTONUP):
                    self.keyboard_focus = event == NIN_KEYSELECT
                    self.show(event in (WM_CONTEXTMENU, WM_RBUTTONUP))
                return 0
            if msg in (WM_SETTINGCHANGE, WM_THEMECHANGED, WM_SYSCOLORCHANGE):
                self.theme_check_at = 0
            if msg and msg in (self.taskbar_created, 0x007E, 0x02E0):  # Explorer, display or DPI changed
                self.theme_check_at = 0
                self.published = None
                self.retry_at = 0
                return 0
            if msg == win.WM_CLOSE or (msg == WM_ACTIVATE and not (param & 0xFFFF)):
                self.hide()
                return 0
            if msg == WM_COMMAND:
                if param in self.buttons and detail == self.buttons[param]:
                    self._click(param)
                return 0
            if msg == WM_DRAWITEM and param in self.buttons and detail:
                item = c.cast(detail, c.POINTER(DrawItem)).contents
                if item.hwnd == self.buttons[param]:
                    focused = self.keyboard_focus and bool(item.state & 16)
                    with _buffer(item.dc, item.area.right, item.area.bottom) as buffer:
                        draw_button(Painter(buffer, self.scale), param, self.weekly, item.state & 1, focused,
                                    self.selection, self.request_status, *self.sound_state)
                    return 1
            if msg == win.WM_PAINT:
                self._paint(hwnd)
                return 0
            if msg == 0x14:  # WM_ERASEBKGND
                return 1
        except Exception as error:
            # Never let exceptions escape a ctypes window procedure.
            self.feed.failed(error)
            return 0
        return win.default_window(hwnd, msg, param, detail)

    def pump(self):
        msg = w.MSG()
        for _ in range(100):
            if not win.peek_message(c.byref(msg), None, 0, 0, 1):
                break
            if msg.message == 0x201 and self.keyboard_focus:  # WM_LBUTTONDOWN
                self.keyboard_focus = False
                for button in self.buttons.values():
                    win.invalidate(button, None, False)
            if msg.message == WM_KEYDOWN and self.visible:
                if msg.wParam == 27:  # Escape
                    self.hide()
                    self._notify(NIM_SETFOCUS)
                    continue
                keys = list(CHOICES) if self.selection else [SOUND]
                keys.append(SWITCH)
                if not self.request_status:
                    keys.append(REQUEST)
                keys.append(CLOSE)
                handles = [self.buttons[key] for key in keys]
                if msg.wParam == 9 and msg.hWnd in handles:
                    self.keyboard_focus = True
                    focus(handles[(handles.index(msg.hWnd) + 1) % len(handles)])
                    continue
                if msg.wParam == 13 and msg.hWnd in handles:
                    self._click(keys[handles.index(msg.hWnd)])
                    continue
            win.translate_message(c.byref(msg))
            win.dispatch_message(c.byref(msg))

    def close(self):
        if self.hwnd:
            self._notify(NIM_DELETE)
            win.destroy_window(self.hwnd)
        for icon in self.icons.values():
            destroy_icon(icon)
        win.unregister_class(self.CLASS, self.module)


def run(feed):
    popup = ChildPopup(feed)
    try:
        popup.create()
        while not feed.stop.is_set():
            popup.pump()
            popup.refresh(time.monotonic())
            feed.stop.wait(0.04)
    finally:
        popup.close()
