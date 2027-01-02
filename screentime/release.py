# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Files shared by the ZIP builder and Windows installation."""
INSTALLED_LAUNCHERS = ("Open STASI Admin.cmd", "Check STASI Protection.cmd")
RUNTIME_FILES = (
    "python.exe", "pythonw.exe", "python314.dll", "python314.zip", "python314._pth",
    "_ctypes.pyd", "libffi-8.dll", "winsound.pyd", "_sqlite3.pyd", "sqlite3.dll",
    "_socket.pyd", "_ssl.pyd", "_hashlib.pyd", "libssl-3.dll", "libcrypto-3.dll",
)
MODULES = (
    "__init__", "activity_log", "clock_windows", "composition", "controller", "dashboard_settings",
    "dashboard_setup_windows", "dashboard_tls", "enforcement", "event_log", "filter_windows",
    "lan_dashboard", "model", "parent_controls", "protection_check_windows", "recovery_windows",
    "release", "reliability", "runtime", "service", "session_agent", "session_windows", "staging",
    "staging_panel", "staging_service_windows", "staging_windows", "storage", "tray", "tray_panel",
    "tray_art", "tray_windows", "windows",
)
ASSETS = ("parent.html", "parent.css", "parent.js", "logo.png", "splash.json")
APP_FILES = tuple(f"{name}.py" for name in MODULES) + tuple(f"assets/{name}" for name in ASSETS)
RENDERER = "ScreenTimeComposition.dll"


def verify_bundle(root):
    files = (*INSTALLED_LAUNCHERS, *(f"runtime/{name}" for name in RUNTIME_FILES),
             *(f"screentime/{name}" for name in (*APP_FILES, RENDERER)))
    for name in files:
        if not (root / name).is_file():
            raise OSError(f"Missing {name}. Extract the complete STASI ZIP into a fresh folder.")
