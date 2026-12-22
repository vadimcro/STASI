# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Native account discovery, elevation, and service recovery for staging."""
from dataclasses import dataclass
import ctypes as c
from ctypes import wintypes as w
import sys
import time

from .enforcement import child_sid
from .filter_windows import ADVAPI, KERNEL, local_free
from .recovery_windows import close, open_scm, open_service
from .service import NAME
from .session_windows import sid_string, token_info, user_sid
from .windows import USER, bind, close_handle, open_process, pid_of

NET = c.WinDLL("netapi32", use_last_error=True)
SHELL = c.WinDLL("shell32", use_last_error=True)
ADMINS = "S-1-5-32-544"
SERVICE_MISSING = 1060
SERVICE_STOPPED = 1
SERVICE_STOP_PENDING = 3
ERROR_MORE_DATA = 234


class AccountInfo(c.Structure):
    _fields_ = [
        ("name", w.LPWSTR), ("full_name", w.LPWSTR), ("comment", w.LPWSTR),
        ("flags", w.DWORD), ("sid", w.LPVOID),
    ]


class GroupInfo(c.Structure):
    _fields_ = [("name", w.LPWSTR)]


class ServiceStatus(c.Structure):
    _fields_ = [
        ("kind", w.DWORD), ("state", w.DWORD), ("accepted", w.DWORD), ("exit", w.DWORD),
        ("service_exit", w.DWORD), ("checkpoint", w.DWORD), ("hint", w.DWORD),
    ]


@dataclass(frozen=True)
class Account:
    name: str
    full_name: str
    sid: str

    @property
    def label(self):
        return f"{self.full_name}  (Windows name: {self.name})" if self.full_name and self.full_name != self.name else self.name


get_current = bind(KERNEL, "GetCurrentProcess", w.HANDLE)
open_token = bind(ADVAPI, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, c.POINTER(w.HANDLE))
shell_window = bind(USER, "GetShellWindow", w.HWND)
is_admin = bind(SHELL, "IsUserAnAdmin", w.BOOL)
execute = bind(
    SHELL, "ShellExecuteW", w.HINSTANCE,
    w.HWND, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, c.c_int,
)
convert_sid = bind(ADVAPI, "ConvertStringSidToSidW", w.BOOL, w.LPCWSTR, c.POINTER(w.LPVOID))
lookup_sid = bind(
    ADVAPI, "LookupAccountSidW", w.BOOL, w.LPCWSTR, w.LPVOID, w.LPWSTR,
    c.POINTER(w.DWORD), w.LPWSTR, c.POINTER(w.DWORD), c.POINTER(w.DWORD),
)
net_enum = bind(
    NET, "NetUserEnum", w.DWORD,
    w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(w.LPVOID), w.DWORD,
    c.POINTER(w.DWORD), c.POINTER(w.DWORD), c.POINTER(w.DWORD),
)
net_user_info = bind(NET, "NetUserGetInfo", w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, c.POINTER(w.LPVOID))
net_groups = bind(
    NET, "NetUserGetLocalGroups", w.DWORD,
    w.LPCWSTR, w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(w.LPVOID), w.DWORD,
    c.POINTER(w.DWORD), c.POINTER(w.DWORD),
)
net_free = bind(NET, "NetApiBufferFree", w.DWORD, w.LPVOID)
query_service = bind(ADVAPI, "QueryServiceStatus", w.BOOL, w.HANDLE, c.POINTER(ServiceStatus))
control_service = bind(ADVAPI, "ControlService", w.BOOL, w.HANDLE, w.DWORD, c.POINTER(ServiceStatus))
configure_service = bind(
    ADVAPI, "ChangeServiceConfigW", w.BOOL,
    w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.LPCWSTR, w.LPCWSTR, c.POINTER(w.DWORD),
    w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR,
)


def _process_sid(process):
    token = w.HANDLE()
    if not open_token(process, 8, c.byref(token)):
        raise c.WinError(c.get_last_error())
    try:
        return user_sid(token)
    finally:
        close_handle(token)


def elevate_or_verify():
    if not is_admin():
        token = w.HANDLE()
        if not open_token(get_current(), 8, c.byref(token)):  # TOKEN_QUERY
            raise c.WinError(c.get_last_error())
        try:
            elevation = w.DWORD()
            size = w.DWORD()
            if not token_info(token, 18, c.byref(elevation), c.sizeof(elevation), c.byref(size)):
                raise c.WinError(c.get_last_error())
        finally:
            close_handle(token)
        if elevation.value != 3:  # TokenElevationTypeLimited, the filtered admin token.
            raise PermissionError("Open STASI from the parent's Windows administrator account.")
        result = execute(None, "runas", sys.executable, "-I -B -m screentime.staging_panel", None, 1)
        if not result or result <= 32:
            raise OSError("Windows did not grant administrator access. Sign in to the parent account and approve the prompt.")
        return None
    current = _process_sid(get_current())
    window = shell_window()
    desktop = open_process(0x1000, False, pid_of(window)) if window else None
    if not desktop:
        raise OSError("Open STASI from the parent's signed-in Windows desktop.")
    try:
        if _process_sid(desktop) != current:
            raise OSError("Switch to the parent's Windows desktop before opening STASI.")
    finally:
        close_handle(desktop)
    return current


def _sid_as_text(sid):
    output = w.LPWSTR()
    if not sid_string(sid, c.byref(output)):
        raise c.WinError(c.get_last_error())
    try:
        return output.value
    finally:
        local_free(c.cast(output, w.LPVOID))


def _administrators_name():
    sid = w.LPVOID()
    if not convert_sid(ADMINS, c.byref(sid)):
        raise c.WinError(c.get_last_error())
    try:
        name, domain = c.create_unicode_buffer(256), c.create_unicode_buffer(256)
        nlen, dlen, kind = w.DWORD(len(name)), w.DWORD(len(domain)), w.DWORD()
        if not lookup_sid(None, sid, name, c.byref(nlen), domain, c.byref(dlen), c.byref(kind)):
            raise c.WinError(c.get_last_error())
        return name.value.casefold()
    finally:
        local_free(sid)


def _local_groups(name):
    data = w.LPVOID()
    count, total = w.DWORD(), w.DWORD()
    try:
        status = net_groups(None, name, 0, 1, c.byref(data), 0xFFFFFFFF, c.byref(count), c.byref(total))
        if status:
            raise c.WinError(status)
        return {item.name.casefold() for item in c.cast(data, c.POINTER(GroupInfo))[:count.value]} if count.value else set()
    finally:
        if data:
            net_free(data)


def standard_accounts(parent_sid):
    admins = _administrators_name()
    result = []
    resume = w.DWORD()
    while True:
        data = w.LPVOID()
        count, total = w.DWORD(), w.DWORD()
        try:
            status = net_enum(None, 0, 2, c.byref(data), 0xFFFFFFFF,
                              c.byref(count), c.byref(total), c.byref(resume))
            if status not in (0, ERROR_MORE_DATA):
                raise c.WinError(status)
            for item in c.cast(data, c.POINTER(GroupInfo))[:count.value]:
                account = _eligible_account(item.name, parent_sid, admins)
                if account:
                    result.append(account)
        finally:
            if data:
                net_free(data)
        if status == 0:
            return sorted(result, key=lambda account: account.label.casefold())
        if not count.value:
            raise OSError("Windows did not finish listing its local accounts.")


def _eligible_account(name, parent_sid, admins):
    data = w.LPVOID()
    try:
        status = net_user_info(None, name, 23, c.byref(data))
        if status:
            raise c.WinError(status)
        account = c.cast(data, c.POINTER(AccountInfo))[0]
        if account.flags & 2:
            return None
        try:
            sid = child_sid(_sid_as_text(account.sid))
        except ValueError:
            return None
        if sid == parent_sid or admins in _local_groups(name):
            return None
        return Account(name, account.full_name or "", sid)
    finally:
        if data:
            net_free(data)


def _state(handle):
    status = ServiceStatus()
    if not query_service(handle, c.byref(status)):
        raise c.WinError(c.get_last_error())
    return status.state


def stop_and_disable_service(name=NAME):
    """Stop a screen-time service and keep it stopped across reboots."""
    manager = open_scm(None, None, 1)
    if not manager:
        raise c.WinError(c.get_last_error())
    try:
        service = open_service(manager, name, 0x0026)  # CHANGE_CONFIG | QUERY_STATUS | STOP
        if not service:
            error = c.get_last_error()
            if error == SERVICE_MISSING:
                return False
            raise c.WinError(error)
        try:
            unchanged = 0xFFFFFFFF
            if not configure_service(service, unchanged, 4, unchanged, None, None, None, None, None, None, None):
                raise c.WinError(c.get_last_error())
            state = _state(service)
            if state not in (SERVICE_STOPPED, SERVICE_STOP_PENDING):
                status = ServiceStatus()
                if not control_service(service, 1, c.byref(status)):
                    error = c.get_last_error()
                    if error != 1062:  # It stopped between the query and the request.
                        raise c.WinError(error)
            deadline = time.monotonic() + 12
            while _state(service) != SERVICE_STOPPED:
                if time.monotonic() >= deadline:
                    raise TimeoutError("The resident service is disabled but Windows hasn't stopped it yet.")
                time.sleep(0.15)
            return True
        finally:
            close(service)
    finally:
        close(manager)
