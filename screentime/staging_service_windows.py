# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Install and start the protected STASI Windows service."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
from stat import FILE_ATTRIBUTE_REPARSE_POINT
import subprocess
import tempfile
import time

from .clock_windows import ScheduleClock
from .event_log import ADMIN_ERRORS_NAME, SERVICE_EVENTS_NAME, EventLog
from .filter_windows import ADVAPI, GUID, KERNEL, descriptor, guid
from .model import ISRAEL_ZONE, Day, default_schedule
from .parent_controls import CONTROLS_NAME, resume_parent_controls
from .recovery_windows import change_config, close, configure_restarts, open_scm, open_service
from .release import APP_FILES, INSTALLED_LAUNCHERS, RENDERER, verify_bundle
from .service import STAGE_NAME, WEEKLY_SETTINGS_NAME
from .session_windows import INVALID, close_handle, open_file, read_file
from .staging_windows import SHELL, SERVICE_MISSING, _state, configure_service, stop_and_disable_service
from .storage import read_state, read_weekly_settings, write_json, write_state, write_weekly_settings
from .windows import bind

known_folder_path = bind(SHELL, "SHGetKnownFolderPath", w.LONG, c.POINTER(GUID), w.DWORD, w.HANDLE, c.POINTER(w.LPWSTR))
free_folder_path = bind(c.WinDLL("ole32"), "CoTaskMemFree", None, w.LPVOID)


def known_folder(identifier):
    folder = guid(identifier)
    path = w.LPWSTR()
    try:
        status = known_folder_path(c.byref(folder), 0, None, c.byref(path))
        if status or not path.value:
            raise OSError(f"Windows could not locate the requested system folder (0x{status & 0xFFFFFFFF:08X}).")
        return Path(path.value)
    finally:
        free_folder_path(c.cast(path, w.LPVOID))


SOURCE = Path(__file__).resolve().parents[1]
DEPLOYED = known_folder("905e63b6-c1bf-494e-b29c-65b732d3d21a") / STAGE_NAME
STAGE_HEALTH = DEPLOYED / "data" / "status.json"
WEEKLY_CONFIG = DEPLOYED / "data" / "weekly-account.json"
WEEKLY_SETTINGS = DEPLOYED / "data" / "weekly.json"
WEEKLY_PREFERENCES = DEPLOYED / "data" / WEEKLY_SETTINGS_NAME
EVENT_LOG = DEPLOYED / "data" / SERVICE_EVENTS_NAME
ADMIN_ERROR_LOG = DEPLOYED / "data" / ADMIN_ERRORS_NAME
# Preserve the on-disk identity of existing installations on upgrade.
MARKER = "Home Screen Time isolated stage\n"
SERVICE_DISPLAY_NAME = "STASI Parental Controls"

create_service = bind(
    ADVAPI, "CreateServiceW", w.HANDLE,
    w.HANDLE, w.LPCWSTR, w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD,
    w.LPCWSTR, w.LPCWSTR, c.POINTER(w.DWORD), w.LPCWSTR, w.LPCWSTR, w.LPCWSTR,
)
start_service = bind(ADVAPI, "StartServiceW", w.BOOL, w.HANDLE, w.DWORD, c.POINTER(w.LPCWSTR))
set_service_security = bind(ADVAPI, "SetServiceObjectSecurity", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID)
get_dacl = bind(
    ADVAPI, "GetSecurityDescriptorDacl", w.BOOL,
    w.LPVOID, c.POINTER(w.BOOL), c.POINTER(w.LPVOID), c.POINTER(w.BOOL),
)
set_file_security = bind(
    ADVAPI, "SetNamedSecurityInfoW", w.DWORD,
    w.LPWSTR, c.c_int, w.DWORD, w.LPVOID, w.LPVOID, w.LPVOID, w.LPVOID,
)


class Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t), ("internal_high", c.c_size_t),
        ("offset", w.DWORD), ("offset_high", w.DWORD), ("event", w.HANDLE),
    ]


lock_file = bind(
    KERNEL, "LockFileEx", w.BOOL, w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD, c.POINTER(Overlapped),
)
unlock_file = bind(
    KERNEL, "UnlockFileEx", w.BOOL, w.HANDLE, w.DWORD, w.DWORD, w.DWORD, c.POINTER(Overlapped),
)


def stage_status():
    handle = open_file(str(STAGE_HEALTH), 0x80000000, 7, None, 3, 0, None)
    if not handle or handle == INVALID:
        error = c.get_last_error()
        if error in (2, 3):
            return {}
        raise c.WinError(error)
    try:
        buffer = c.create_string_buffer(16384)
        size = w.DWORD()
        if not read_file(handle, buffer, len(buffer), c.byref(size), None):
            raise c.WinError(c.get_last_error())
        contents = buffer.raw[:size.value]
    finally:
        close_handle(handle)
    return json.loads(contents)


@contextmanager
def _access_list(public_read, *, inherited_by_children):
    flags = "OICI" if inherited_by_children else ""
    rule = f"(A;{flags};0x001200A9;;;BU)" if public_read else ""
    with descriptor(f"D:P(A;{flags};FA;;;SY)(A;{flags};FA;;;BA)(A;{flags};RC;;;OW){rule}") as (security, _):
        present, defaulted = w.BOOL(), w.BOOL()
        dacl = w.LPVOID()
        if not get_dacl(security, c.byref(present), c.byref(dacl), c.byref(defaulted)):
            raise c.WinError(c.get_last_error())
        if not present or not dacl:
            raise OSError("The installation permissions could not be prepared.")
        yield dacl


def _secure_folder(folder, *, public_read, include_existing=False):
    with _access_list(public_read, inherited_by_children=True) as folders:
        _set_dacl(folder, folders)
        if include_existing:
            with _access_list(public_read, inherited_by_children=False) as files:
                _secure_contents(folder, folders, files)


def _secure_contents(folder, folders, files):
    for entry in folder.iterdir():
        _plain_path(entry)
        if entry.is_dir():
            _set_dacl(entry, folders)
            _secure_contents(entry, folders, files)
        else:
            _set_dacl(entry, files)


def _set_dacl(path, dacl):
    status = set_file_security(str(path), 1, 0x80000004, None, None, dacl, None)
    if status:
        raise OSError(f"Could not protect {path}: {c.WinError(status)}")


def _plain_path(path):
    if path.lstat().st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError(f"Unexpected redirected path in the installation: {path}")


def _check_directory(folder):
    _plain_path(folder)
    if not folder.is_dir():
        raise OSError(f"Unexpected installation folder: {folder}")


def weekly_settings(sid):
    schedule, usage, zone = default_schedule(), {}, ISRAEL_ZONE
    try:
        owner = json.loads(WEEKLY_CONFIG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        owner = {}
    if owner.get("sid") == sid:
        schedule, usage = read_state(WEEKLY_SETTINGS)
        zone = owner.get("zone", ISRAEL_ZONE)
    saved = read_weekly_settings(WEEKLY_PREFERENCES, sid)
    if saved is not None:
        schedule, zone = saved
    return schedule, usage, zone


def weekly_running():
    if stage_status().get("stage") != "weekly":
        return False
    manager = open_scm(None, None, 1)
    if not manager:
        raise c.WinError(c.get_last_error())
    try:
        service = open_service(manager, STAGE_NAME, 0x0004)
        if not service:
            if c.get_last_error() == SERVICE_MISSING:
                return False
            raise c.WinError(c.get_last_error())
        try:
            return _state(service) in (2, 4)  # START_PENDING or RUNNING
        finally:
            close(service)
    finally:
        close(manager)


def _installation_data(*, repair=False):
    marker = DEPLOYED / ".screen-time-stage"
    if DEPLOYED.exists():
        _check_directory(DEPLOYED)
        if marker.is_file():
            _plain_path(marker)
        if not marker.is_file() or marker.read_text(encoding="utf-8") != MARKER:
            raise OSError(f"An unrelated folder already exists at {DEPLOYED}.")
        if repair:
            _secure_folder(DEPLOYED, public_read=True)
    else:
        DEPLOYED.mkdir()
        try:
            _secure_folder(DEPLOYED, public_read=True)
        except OSError:
            DEPLOYED.rmdir()
            raise
        marker.write_text(MARKER, encoding="utf-8")

    data = DEPLOYED / "data"
    if data.exists():
        _check_directory(data)
        if repair:
            _secure_folder(data, public_read=False, include_existing=True)
    else:
        data.mkdir()
        try:
            _secure_folder(data, public_read=False)
        except OSError:
            data.rmdir()
            raise
    return data


def save_weekly_schedule(sid, schedule, zone):
    ScheduleClock(zone)
    _installation_data()
    write_weekly_settings(WEEKLY_PREFERENCES, sid, schedule, zone)


@contextmanager
def admin_panel_instance():
    path = _installation_data() / "admin-panel.lock"
    if path.exists():
        _plain_path(path)
    # Hold an exclusive byte lock in the administrator-only directory for the lifetime of the panel.
    handle = open_file(str(path), 0xC0000000, 3, None, 4, 0, None)  # Read/write, share read/write, open or create.
    if not handle or handle == INVALID:
        raise c.WinError(c.get_last_error())
    lock = Overlapped()
    try:
        if not lock_file(handle, 3, 0, 1, 0, c.byref(lock)):  # Exclusive, fail immediately.
            error = c.get_last_error()
            if error != 33:  # ERROR_LOCK_VIOLATION
                raise c.WinError(error)
            yield False
            return
        try:
            yield True
        finally:
            unlock_file(handle, 0, 1, 0, c.byref(lock))
    finally:
        close_handle(handle)


def record_admin_error(message):
    _installation_data()
    if ADMIN_ERROR_LOG.exists():
        _plain_path(ADMIN_ERROR_LOG)
    EventLog(ADMIN_ERROR_LOG).write(datetime.now().astimezone(), message)


def _publish_launchers():
    with _access_list(True, inherited_by_children=False) as access:
        for name in INSTALLED_LAUNCHERS:
            destination = DEPLOYED / name
            if SOURCE == DEPLOYED.resolve():
                _plain_path(destination)
                _set_dacl(destination, access)
                continue
            handle, temporary = tempfile.mkstemp(dir=DEPLOYED, prefix="launcher-", suffix=".tmp")
            os.close(handle)
            temporary = Path(temporary)
            try:
                shutil.copyfile(SOURCE / name, temporary)
                _set_dacl(temporary, access)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)


def _prepare_files(sid, *, sign_out, weekly, zone, child_name):
    data = _installation_data(repair=True)
    installed_source = SOURCE == DEPLOYED.resolve()
    for name in ("runtime", "screentime"):
        destination = DEPLOYED / name
        if destination.exists():
            _check_directory(destination)
            _secure_folder(destination, public_read=True, include_existing=True)
        if installed_source:
            continue
        if name == "runtime":
            shutil.copytree(SOURCE / name, destination, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            (destination / "assets").mkdir(parents=True, exist_ok=True)
            for relative in (*APP_FILES, RENDERER):
                shutil.copyfile(SOURCE / name / relative, destination / relative)
            # Only retired app files from earlier staging ZIPs. Never scan or prune data.
            for old in ("__main__.py", "dashboard.py", "overlay_comparison.py", "overlay_diagnostics.py",
                        "overlay_diagnostics_windows.py", "overlay_preview.py", "assets/index.html",
                        "assets/panel.css", "assets/panel.js"):
                (destination / old).unlink(missing_ok=True)
    _publish_launchers()
    if weekly is None:
        write_state(data / "state.json", (Day(0, 1440, 5, "network_only"),) * 7, {})
    else:
        _, usage, _ = weekly_settings(sid)
        write_state(WEEKLY_SETTINGS, weekly, usage)
        write_json(WEEKLY_CONFIG, {"sid": sid, "zone": zone}, retry_replace=True)
        write_weekly_settings(WEEKLY_PREFERENCES, sid, weekly, zone)
        resume_parent_controls(data / CONTROLS_NAME, sid)
    write_json(data / "target.json", {
        "sid": sid, "child_name": child_name, "zone": zone,
        "sign_out": sign_out, "weekly": weekly is not None,
    }, retry_replace=True)
    write_json(data / "override.json", {"until": 0}, retry_replace=True)
    try:
        write_json(STAGE_HEALTH, {"stage": "starting"}, retry_replace=True)
    except PermissionError as error:
        winerror = getattr(error, "winerror", None)
        reason = f"Windows error {winerror}" if winerror is not None else "access denied"
        raise OSError(
            f"Could not update status.json ({reason}). "
            "Close any other local Admin window and try again."
        ) from error


def _start_native_service(*, automatic):
    manager = open_scm(None, None, 3)  # CONNECT | CREATE_SERVICE
    if not manager:
        raise c.WinError(c.get_last_error())
    try:
        command = subprocess.list2cmdline(
            [str(DEPLOYED / "runtime" / "python.exe"), "-I", "-B", "-m", "screentime.service", "run-stage"],
        )
        service = open_service(manager, STAGE_NAME, 0x00040016)  # WRITE_DAC | START | QUERY_STATUS | CHANGE_CONFIG
        if not service:
            error = c.get_last_error()
            if error != SERVICE_MISSING:
                raise c.WinError(error)
            dependency = c.create_unicode_buffer("BFE\0")
            service = create_service(
                manager, STAGE_NAME, SERVICE_DISPLAY_NAME, 0x00040016,
                0x10, 3, 1, command, None, None, dependency, None, None,
            )
            if not service:
                raise c.WinError(c.get_last_error())
        try:
            with descriptor("D:P(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;LCRC;;;AU)") as (acl, _):
                if not set_service_security(service, 0x4, acl):
                    raise c.WinError(c.get_last_error())
            start_type = 2 if automatic else 3
            if not configure_service(
                service, 0xFFFFFFFF, start_type, 0xFFFFFFFF, command, None, None, None, None, None, SERVICE_DISPLAY_NAME,
            ):
                raise c.WinError(c.get_last_error())
            # The firewall rule can match the specific Windows service.
            service_sid_type = w.DWORD(1)  # SERVICE_SID_TYPE_UNRESTRICTED
            if not change_config(service, 5, c.byref(service_sid_type)):
                raise c.WinError(c.get_last_error())
            configure_restarts(STAGE_NAME, enabled=automatic)
            if not start_service(service, 0, None):
                raise c.WinError(c.get_last_error())
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                state = _state(service)
                if state == 4:
                    return
                if state == 1:
                    break
                time.sleep(0.1)
            details = stage_status().get("service_error")
            raise OSError(details or "Windows did not start the STASI service.")
        finally:
            close(service)
    finally:
        close(manager)


def start_integrated_test(sid, *, sign_out=False, weekly=None, zone=ISRAEL_ZONE, child_name=""):
    ScheduleClock(zone)
    verify_bundle(SOURCE)
    stop_and_disable_service()  # Retire the legacy pilot only after checking the update.
    stop_and_disable_service(STAGE_NAME)
    _prepare_files(sid, sign_out=sign_out, weekly=weekly, zone=zone, child_name=child_name)
    try:
        _start_native_service(automatic=weekly is not None)
    except (OSError, TimeoutError):
        stop_and_disable_service(STAGE_NAME)
        raise
