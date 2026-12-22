# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Install bounded recovery actions on the existing Windows service."""
import ctypes as c
from ctypes import wintypes as w

from .filter_windows import ADVAPI
from .windows import bind


class Action(c.Structure):
    _fields_ = [("kind", w.DWORD), ("delay", w.DWORD)]


class FailureActions(c.Structure):
    _fields_ = [
        ("reset_after", w.DWORD), ("message", w.LPWSTR), ("command", w.LPWSTR),
        ("count", w.DWORD), ("actions", c.POINTER(Action)),
    ]


open_scm = bind(ADVAPI, "OpenSCManagerW", w.HANDLE, w.LPCWSTR, w.LPCWSTR, w.DWORD)
open_service = bind(ADVAPI, "OpenServiceW", w.HANDLE, w.HANDLE, w.LPCWSTR, w.DWORD)
change_config = bind(ADVAPI, "ChangeServiceConfig2W", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID)
close = bind(ADVAPI, "CloseServiceHandle", w.BOOL, w.HANDLE)


def configure_restarts(name, *, enabled=True):
    manager = open_scm(None, None, 1)
    if not manager:
        raise c.WinError(c.get_last_error())
    try:
        service = open_service(manager, name, 0x0012)  # CHANGE_CONFIG and START
        if not service:
            raise c.WinError(c.get_last_error())
        try:
            actions = (
                (Action * 3)(Action(1, 5000), Action(1, 10000), Action(0, 0))
                if enabled else (Action * 1)(Action(0, 0))
            )
            config = FailureActions(86400, None, None, len(actions), actions)
            include_internal_errors = w.BOOL(enabled)
            if not change_config(service, 2, c.byref(config)):
                raise c.WinError(c.get_last_error())
            if not change_config(service, 4, c.byref(include_internal_errors)):
                raise c.WinError(c.get_last_error())
        finally:
            close(service)
    finally:
        close(manager)
