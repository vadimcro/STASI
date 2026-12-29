# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Keep bounded, parent-readable calendar logs and app diagnostics."""
from contextlib import ExitStack, contextmanager
import errno
from functools import partial
from pathlib import Path
import sys
import time
from traceback import extract_tb

SERVICE_EVENTS_NAME = "events.txt"
FOREGROUND_EVENTS_NAME = "foreground-events.txt"
ADMIN_ERRORS_NAME = "admin-errors.txt"

@contextmanager
def _log_lock(folder):
    # Lock a separate file so readers can still display or export the text logs.
    with (folder / ".event-log.lock").open("a+b") as stream:
        stream.seek(0)
        fd = stream.fileno()
        if sys.platform == "win32":
            from msvcrt import LK_NBLCK, LK_UNLCK, locking

            acquire = partial(locking, fd, LK_NBLCK, 1)
            release = partial(locking, fd, LK_UNLCK, 1)
        else:
            from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, flock

            acquire = partial(flock, fd, LOCK_EX | LOCK_NB)
            release = partial(flock, fd, LOCK_UN)
        for attempt in range(5):
            try:
                acquire()
                break
            except OSError as error:
                if attempt == 4 or error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                time.sleep(.025)
        try:
            yield
        finally:
            release()


def clear_events(folder):
    folder = Path(folder)
    with _log_lock(folder), ExitStack() as stack:
        logs = []
        for name in (SERVICE_EVENTS_NAME, FOREGROUND_EVENTS_NAME, ADMIN_ERRORS_NAME):
            try:
                logs.append(stack.enter_context((folder / name).open("r+b")))
            except FileNotFoundError:
                continue
        for log in logs:
            log.truncate(0)


def combined_events(events, admin_errors, date):
    # Keep independent retention limits so rapid switching cannot crowd out
    # enforcement events. Merge by local timestamp only when viewing/exporting.
    service = events.read().strip()
    header, _, body = service.partition("\n")
    month = header.removeprefix("Screen Time | ") if header else date.strftime("%Y-%m")
    apps = EventLog(events.path.with_name(FOREGROUND_EVENTS_NAME)).read(month=month)
    if apps:
        app_header, _, app_body = apps.partition("\n")
        entries = body.splitlines() + app_body.splitlines()
        service = "\n".join([header or app_header, *sorted(entries, key=lambda line: line[:19])])
    sections = [service]
    if errors := admin_errors.read(month=date.strftime("%Y-%m")).strip():
        sections.append(f"Admin app errors\n{errors}")
    return "\n\n".join(section for section in sections if section)


def export_log_name(date):
    return f"screen-time-log-{date:%Y-%m-%d}.txt"


def describe_error(error):
    """Record the error and its explicit cause without logging inputs or local variables."""
    details = []
    for exception in (error, error.__cause__):
        if exception is None:
            continue
        parts = [type(exception).__name__]
        if isinstance(exception, OSError):
            winerror = getattr(exception, "winerror", None)
            if winerror is not None:
                parts.append(f"[WinError {winerror}]")
            elif exception.errno is not None:
                parts.append(f"[Errno {exception.errno}]")
            filename = exception.filename2 or exception.filename
            if isinstance(filename, str):
                parts.append(f"({Path(filename).name})")
            if diagnostic := getattr(exception, "log_detail", ""):
                parts.append(diagnostic)
        if exception.__traceback__ is not None:
            frame = extract_tb(exception.__traceback__)[-1]
            parts.append(f"at {Path(frame.filename).name}:{frame.lineno} in {frame.name}")
        details.append(" ".join(parts))
    return " caused by ".join(details)


class EventLog:
    LIMIT = 256 * 1024

    def __init__(self, path):
        self.path = Path(path)
        self.month = None

    def read(self, *, month=None):
        try:
            with self.path.open("rb") as file:
                text = file.read(self.LIMIT).decode("utf-8", errors="replace")
        except OSError:
            return ""
        if month is not None:
            header, _, entries = text.partition("\n")
            if header != f"Screen Time | {month}" or not entries.strip():
                return ""
        return text

    def rotate(self, wall):
        month = wall.strftime("%Y-%m")
        header = f"Screen Time | {month}\n".encode()
        if header == self.month:
            return
        with _log_lock(self.path.parent):
            self._rotate(month, header)

    def _rotate(self, month, header):
        recent = []
        try:
            with self.path.open("rb") as file:
                existing = file.readline(128)
                if existing != header:
                    prefix = month.encode() + b"-"
                    recent = [
                        line for line in file.read(self.LIMIT - len(header)).splitlines(keepends=True)
                        if line.endswith(b"\n") and line.startswith(prefix)
                    ]
        except FileNotFoundError:
            existing = None
        if existing != header:
            self.path.write_bytes(header + b"".join(recent))
        self.month = header

    def write(self, wall, event):
        month = wall.strftime("%Y-%m")
        header = f"Screen Time | {month}\n".encode()
        message = " ".join(str(event).split())[:400]
        entry = f"{wall.isoformat(sep=' ', timespec='seconds')}  {message}\n".encode()
        with _log_lock(self.path.parent):
            if self.month != header or not self.path.is_file() or not self.path.stat().st_size:
                self._rotate(month, header)
            if self.path.stat().st_size + len(entry) > self.LIMIT:
                with self.path.open("rb") as file:
                    file.seek(-self.LIMIT // 2, 2)
                    file.readline()
                    recent = file.read(self.LIMIT // 2)
                self.path.write_bytes(self.month + recent)
            with self.path.open("ab") as file:
                file.write(entry)
