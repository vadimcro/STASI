# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Bind the optional native DirectComposition renderer for our desktop window."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path

from .windows import bind


def check_result(status, operation):
    if status < 0:
        raise OSError(f"DirectComposition {operation} failed (HRESULT 0x{status & 0xFFFFFFFF:08X}).")


class CompositionRenderer:
    def __init__(self, window):
        library = Path(__file__).with_name("ScreenTimeComposition.dll")
        if not library.is_file():
            raise OSError("Extract the complete Windows overlay preview ZIP before running the preview.")
        self.library = c.WinDLL(str(library))
        create = bind(self.library, "ScreenTimeCompositionCreate", w.LONG, w.HWND, c.POINTER(w.LPVOID))
        self.render = bind(
            self.library, "ScreenTimeCompositionDrawStatus", w.LONG,
            w.LPVOID, w.UINT, w.UINT, w.UINT, w.LPCWSTR, w.LPCWSTR, w.UINT,
        )
        self.destroy = bind(self.library, "ScreenTimeCompositionClose", None, w.LPVOID)
        self.handle = w.LPVOID()
        check_result(create(window, c.byref(self.handle)), "initialization")

    def draw(self, width, height, dpi, notice):
        status = self.render(self.handle, width, height, dpi, notice.title, notice.detail, notice.palette)
        check_result(status, "frame submission")

    def close(self):
        if self.handle:
            self.destroy(self.handle)
            self.handle = w.LPVOID()
