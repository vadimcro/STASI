# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Sample Win32 window placement, without reading pixels or window titles."""
import ctypes as c
from ctypes import wintypes as w

from .overlay_diagnostics import Window, overlaps, placement, rect_text
from .windows import USER, bind, foreground_window, is_window, monitor_from_window, pid_of, process_name

DWM = c.WinDLL("dwmapi", use_last_error=True)
get_root = bind(USER, "GetAncestor", w.HWND, w.HWND, w.UINT)
get_rect = bind(USER, "GetWindowRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
get_style = bind(USER, "GetWindowLongW", w.LONG, w.HWND, c.c_int)
is_visible = bind(USER, "IsWindowVisible", w.BOOL, w.HWND)
get_top = bind(USER, "GetTopWindow", w.HWND, w.HWND)
get_neighbor = bind(USER, "GetWindow", w.HWND, w.HWND, w.UINT)
dwm_attribute = bind(DWM, "DwmGetWindowAttribute", w.LONG, w.HWND, w.DWORD, w.LPVOID, w.DWORD)
dwm_composing = bind(DWM, "DwmIsCompositionEnabled", w.LONG, c.POINTER(w.BOOL))


def is_topmost(window):
    return bool(get_style(window, -20) & 0x8)  # GWL_EXSTYLE / WS_EX_TOPMOST


def _placement_metadata(window):
    rect = w.RECT()
    bounds = (rect.left, rect.top, rect.right, rect.bottom) if get_rect(window, c.byref(rect)) else None
    state = w.DWORD()
    status = dwm_attribute(window, 14, c.byref(state), c.sizeof(state))  # DWMWA_CLOAKED
    return Window(
        window, process_name(pid_of(window)) or "unknown", bounds, bool(is_visible(window)),
        is_topmost(window),
        bool(state.value) if status >= 0 else None, monitor_from_window(window, 0),
    )


def window_stack():
    """Capture the documented top-to-bottom order of desktop windows."""
    windows = []
    seen = set()
    window = get_top(None)
    while window and window not in seen and len(windows) < 2048:
        windows.append(window)
        seen.add(window)
        window = get_neighbor(window, 2)  # GW_HWNDNEXT
    return windows


def composition_status():
    enabled = w.BOOL()
    status = dwm_composing(c.byref(enabled))
    return "unavailable" if status < 0 else "on" if enabled.value else "off"


def snapshot(handle, elapsed):
    active = foreground_window()
    if active:
        active = get_root(active, 2) or active  # GA_ROOT
    overlay = _placement_metadata(handle)
    foreground = _placement_metadata(active) if active else None
    stack = window_stack()
    outcome = placement(overlay, foreground, stack)
    topmost = "yes" if overlay.topmost else "no"
    visible = "yes" if overlay.visible else "no"
    cloaked = "unknown" if overlay.cloaked is None else "yes" if overlay.cloaked else "no"
    lines = [
        f"At {elapsed:.1f}s — {foreground.app if foreground else 'no foreground app'}: {outcome}.",
        f"  Warning {rect_text(overlay.rect)}; topmost {topmost}; visible style {visible}; DWM-cloaked {cloaked}.",
    ]
    if foreground:
        lines.append(f"  Foreground {rect_text(foreground.rect)}; topmost {'yes' if foreground.topmost else 'no'}.")
    if handle in stack:
        blockers = []
        for window in stack[:stack.index(handle)]:
            if is_window(window) and is_visible(window):
                state = _placement_metadata(window)
                if state.cloaked is not True and overlaps(overlay.rect, state.rect):
                    blockers.append(state.app)
                    if len(blockers) == 3:
                        break
        if blockers:
            lines.append("  Overlapping windows above the warning: " + ", ".join(blockers) + ".")
    return lines
