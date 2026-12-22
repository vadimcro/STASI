# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Read-only Windows access checks for this app's own installation."""
import ctypes as c
from ctypes import wintypes as w
import os
import re

from .dashboard_settings import CONFIG_NAME
from .filter_windows import ADVAPI
from .recovery_windows import close, open_scm, open_service
from .service import STAGE_NAME
from .session_windows import INVALID, close_handle, open_file
from .release import INSTALLED_LAUNCHERS
from .staging_service_windows import DEPLOYED
from .staging_windows import ServiceStatus, is_admin
from .windows import bind, open_process

ACCESS_DENIED = 5


def desktop_checks(identity):
    """Open handles with the child's rights. Never read credentials or change objects."""
    results = {}

    def check(label, handle):
        if handle and handle != INVALID:
            close_handle(handle)
            results[label] = "Unexpected access"
        else:
            error = c.get_last_error()
            results[label] = "Denied" if error == ACCESS_DENIED else f"Not verified (Windows {error})"

    check("End desktop helper", open_process(0x0001, False, os.getpid()))
    check("Change desktop helper permissions", open_process(0x40000, False, os.getpid()))
    files = [("Usage ledger", "weekly.json"), ("Parent settings", "target.json")]
    if identity and re.fullmatch("[0-9a-f]{16}", identity):
        files.extend((("Password verifier", CONFIG_NAME), ("HTTPS private key", f"dashboard-{identity}-key.pem")))
    for label, name in files:
        path = str(DEPLOYED / "data" / name)
        for operation, mask in (("read", 1), ("write", 2), ("delete", 0x10000)):
            check(f"{label} · {operation}", open_file(path, mask, 7, None, 3, 0, None))
    return results


class ServiceStatusProcess(c.Structure):
    _fields_ = ServiceStatus._fields_ + [("pid", w.DWORD), ("process_flags", w.DWORD)]


query_service_process = bind(
    ADVAPI, "QueryServiceStatusEx", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD, c.POINTER(w.DWORD),
)


def denied(label, handle, close_access, *, invalid=None):
    if handle and handle != invalid:
        close_access(handle)
        print(f"FAILED  {label} was permitted")
        return False
    error = c.get_last_error()
    if error == ACCESS_DENIED:
        print(f"PASS    {label} was denied")
        return True
    print(f"CHECK   {label} could not be tested (Windows error {error})")
    return False


def service_checks():
    results = []
    manager = open_scm(None, None, 1)
    if not manager:
        raise c.WinError(c.get_last_error())
    try:
        for label, access in (("Stop service", 0x0020), ("Change or disable service", 0x0002), ("Delete service", 0x10000)):
            results.append(denied(label, open_service(manager, STAGE_NAME, access), close))
        service = open_service(manager, STAGE_NAME, 0x0004)
        if not service:
            raise c.WinError(c.get_last_error())
        try:
            status, size = ServiceStatusProcess(), w.DWORD()
            if not query_service_process(service, 0, c.byref(status), c.sizeof(status), c.byref(size)):
                raise c.WinError(c.get_last_error())
        finally:
            close(service)
        if status.state != 4 or not status.pid:
            print("CHECK   Start the service from Admin before checking process termination.")
            return results + [False]
        results.append(denied("Terminate service process", open_process(0x0001, False, status.pid), close_handle))
        return results
    finally:
        close(manager)


def main():
    if is_admin():
        print("Run this check from the child's standard Windows account.")
        return 1
    print(f"Checking the installed copy in {DEPLOYED}\n")
    try:
        results = service_checks()
    except OSError as error:
        print(f"CHECK   Service check could not finish. {error}")
        results = [False]
    files = (
        ("runtime/python.exe", "installed executable"),
        ("screentime/service.py", "enforcement code"),
        ("screentime/session_agent.py", "desktop helper code"),
        ("screentime/parent_controls.py", "parent control code"),
        ("screentime/ScreenTimeComposition.dll", "overlay renderer"),
        ("data/weekly.json", "usage ledger"),
        ("data/target.json", "parent settings"),
        *((name, name) for name in INSTALLED_LAUNCHERS),
    )
    for relative, label in files:
        path = DEPLOYED / relative
        if relative.startswith("data/"):
            results.append(denied(f"Read {label}", open_file(str(path), 1, 7, None, 3, 0, None),
                                  close_handle, invalid=INVALID))
        for action, access in (("Write", 0x0002), ("Append to", 0x0004), ("Delete", 0x10000),
                               ("Change permissions on", 0x40000), ("Change owner of", 0x80000)):
            results.append(denied(f"{action} {label}", open_file(str(path), access, 7, None, 3, 0, None),
                                  close_handle, invalid=INVALID))
    root_delete = open_file(str(DEPLOYED), 0x10000, 7, None, 3, 0x02000000, None)
    results.append(denied("Delete the installation folder", root_delete, close_handle, invalid=INVALID))
    for folder in (DEPLOYED, DEPLOYED / "data", DEPLOYED / "runtime", DEPLOYED / "screentime"):
        for action, access in (("Add files to", 0x0002), ("Delete files from", 0x0040)):
            handle = open_file(str(folder), access, 7, None, 3, 0x02000000, None)
            results.append(denied(f"{action} {folder.name}", handle, close_handle, invalid=INVALID))
    print("\nSee Admin > Diagnostics for the desktop helper and dashboard credential checks.")
    print("All launcher checks passed." if all(results) else "At least one check needs review.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
