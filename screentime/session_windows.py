# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""A protected child-session helper and its local, PID-bound channel."""
import ctypes as c
from ctypes import wintypes as w
import json
import subprocess
import sys
from uuid import uuid4

from .filter_windows import ADVAPI, KERNEL, descriptor, local_free
from .windows import WTS, bind

INVALID = c.c_void_p(-1).value
MAX_PACKET = 4096
PIPE_LISTENING = 536
PIPE_CONNECTED = 535


class Security(c.Structure):
    _fields_ = [("size", w.DWORD), ("descriptor", w.LPVOID), ("inherit", w.BOOL)]

    def __init__(self, pointer):
        super().__init__(c.sizeof(type(self)), pointer, False)


class Startup(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
        ("x", w.DWORD), ("y", w.DWORD), ("x_size", w.DWORD), ("y_size", w.DWORD),
        ("x_chars", w.DWORD), ("y_chars", w.DWORD), ("fill", w.DWORD), ("flags", w.DWORD),
        ("show", w.WORD), ("reserved_size", w.WORD), ("reserved_bytes", w.LPVOID),
        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
    ]


class Process(c.Structure):
    _fields_ = [("handle", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class SessionInfo(c.Structure):
    _fields_ = [("session", w.DWORD), ("station", w.LPWSTR), ("state", c.c_int)]


class TokenStatistics(c.Structure):
    _fields_ = [
        ("token_id", c.c_uint64), ("logon_id", c.c_uint64), ("expires", c.c_int64),
        ("type", c.c_int), ("impersonation", c.c_int), ("charged", w.DWORD), ("available", w.DWORD),
        ("groups", w.DWORD), ("privileges", w.DWORD), ("modified_id", c.c_uint64),
    ]


create_pipe = bind(
    KERNEL, "CreateNamedPipeW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD,
    w.DWORD, w.DWORD, c.POINTER(Security),
)
connect_pipe = bind(KERNEL, "ConnectNamedPipe", w.BOOL, w.HANDLE, w.LPVOID)
pipe_pid = bind(KERNEL, "GetNamedPipeClientProcessId", w.BOOL, w.HANDLE, c.POINTER(w.DWORD))
peek_pipe = bind(
    KERNEL, "PeekNamedPipe", w.BOOL, w.HANDLE, w.LPVOID, w.DWORD,
    c.POINTER(w.DWORD), c.POINTER(w.DWORD), c.POINTER(w.DWORD),
)
open_file = bind(
    KERNEL, "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID,
    w.DWORD, w.DWORD, w.HANDLE,
)
read_file = bind(KERNEL, "ReadFile", w.BOOL, w.HANDLE, w.LPVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID)
write_file = bind(KERNEL, "WriteFile", w.BOOL, w.HANDLE, w.LPVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID)
close_handle = bind(KERNEL, "CloseHandle", w.BOOL, w.HANDLE)
active_session = bind(KERNEL, "WTSGetActiveConsoleSessionId", w.DWORD)
user_token = bind(WTS, "WTSQueryUserToken", w.BOOL, w.DWORD, c.POINTER(w.HANDLE))
logoff_session = bind(WTS, "WTSLogoffSession", w.BOOL, w.HANDLE, w.DWORD, w.BOOL)
free_sessions = bind(WTS, "WTSFreeMemory", None, w.LPVOID)
enumerate_sessions = bind(WTS, "WTSEnumerateSessionsW", w.BOOL, w.HANDLE, w.DWORD, w.DWORD,
                          c.POINTER(c.POINTER(SessionInfo)), c.POINTER(w.DWORD))
query_session = bind(WTS, "WTSQuerySessionInformationW", w.BOOL,
                     w.HANDLE, w.DWORD, c.c_int, c.POINTER(w.LPVOID), c.POINTER(w.DWORD))
token_info = bind(
    ADVAPI, "GetTokenInformation", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD,
    c.POINTER(w.DWORD),
)
sid_string = bind(ADVAPI, "ConvertSidToStringSidW", w.BOOL, w.LPVOID, c.POINTER(w.LPWSTR))
create_as_user = bind(
    ADVAPI, "CreateProcessAsUserW", w.BOOL, w.HANDLE, w.LPCWSTR, w.LPWSTR,
    c.POINTER(Security), c.POINTER(Security), w.BOOL, w.DWORD, w.LPVOID,
    w.LPCWSTR, c.POINTER(Startup), c.POINTER(Process),
)
wait = bind(KERNEL, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
terminate = bind(KERNEL, "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)


def user_sid(token):
    needed = w.DWORD()
    token_info(token, 1, None, 0, c.byref(needed))
    if not needed.value:
        raise c.WinError(c.get_last_error())
    data = c.create_string_buffer(needed.value)
    if not token_info(token, 1, data, needed, c.byref(needed)):
        raise c.WinError(c.get_last_error())
    sid = c.cast(data, c.POINTER(w.LPVOID))[0]
    name = w.LPWSTR()
    if not sid_string(sid, c.byref(name)):
        raise c.WinError(c.get_last_error())
    try:
        return name.value
    finally:
        local_free(c.cast(name, w.LPVOID))


def logon_id(token):
    stats, size = TokenStatistics(), w.DWORD()
    if not token_info(token, 10, c.byref(stats), c.sizeof(stats), c.byref(size)):
        raise c.WinError(c.get_last_error())
    return stats.logon_id


def session_exists(session):
    """Cross-check a failed token query, including disconnected and locked sessions."""
    entries, count = c.POINTER(SessionInfo)(), w.DWORD()
    if not enumerate_sessions(None, 0, 1, c.byref(entries), c.byref(count)):
        raise c.WinError(c.get_last_error())
    try:
        if not entries or not count.value:
            raise OSError("Windows returned an empty session list.")
        return any(entries[i].session == session for i in range(count.value))
    finally:
        if entries:
            free_sessions(entries)


def session_logon(session, child):
    """Check the original logon independently of the desktop helper's lifetime."""
    token = w.HANDLE()
    if not user_token(session, c.byref(token)):
        error = c.get_last_error()
        if error in (1008, 7022):
            return None
        raise c.WinError(error)
    try:
        return logon_id(token) if user_sid(token) == child else None
    finally:
        close_handle(token)


class SessionHeader(c.Structure):
    # x64 WTSINFOEXW prefix. Data is a union aligned to LARGE_INTEGER.
    _fields_ = [("level", w.DWORD), ("padding", w.DWORD), ("session", w.DWORD),
                ("state", c.c_int), ("flags", w.LONG)]


def unlocked_child_logon(child):
    session = active_session()
    if session in (0, 0xFFFFFFFF):
        return None
    identity = session_logon(session, child)
    if identity is None:
        return None
    data, size = w.LPVOID(), w.DWORD()
    if not query_session(None, session, 25, c.byref(data), c.byref(size)):  # WTSSessionInfoEx
        raise c.WinError(c.get_last_error())
    try:
        if data and size.value >= c.sizeof(SessionHeader):
            info = c.cast(data, c.POINTER(SessionHeader)).contents
            if (info.level == 1 and info.session == session == active_session()
                    and info.state == 0 and info.flags == 1):  # WTSActive and UNLOCK
                return identity
        return None
    finally:
        free_sessions(data)


class Channel:
    def __init__(self, handle):
        if not handle or handle == INVALID:
            raise c.WinError(c.get_last_error())
        self.handle = handle

    def read(self):
        available = w.DWORD()
        if not peek_pipe(self.handle, None, 0, None, c.byref(available), None):
            raise c.WinError(c.get_last_error())
        if not available.value:
            return None
        raw, received = c.create_string_buffer(MAX_PACKET), w.DWORD()
        if not read_file(self.handle, raw, MAX_PACKET, c.byref(received), None):
            raise c.WinError(c.get_last_error())
        return json.loads(raw.raw[:received.value])

    def write(self, message):
        raw = json.dumps(message, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > MAX_PACKET:
            raise ValueError("Session message too large.")
        written = w.DWORD()
        if not write_file(self.handle, raw, len(raw), c.byref(written), None) or written.value != len(raw):
            raise OSError("Could not send message to the session helper.")

    def close(self):
        if self.handle:
            close_handle(self.handle)
            self.handle = None

    @classmethod
    def client(cls, name):
        return cls(open_file(name, 0x00100003, 0, None, 3, 0x00110000, None))


class SessionAgent:
    def __init__(self, child, directory):
        self.session = active_session()
        self.channel = None
        self.process = Process()
        self.connected = False
        if self.session == 0xFFFFFFFF:
            return
        token = w.HANDLE()
        if not user_token(self.session, c.byref(token)):
            if c.get_last_error() == 1008:  # No console user is logged on.
                return
            raise c.WinError(c.get_last_error())
        try:
            if user_sid(token) == child:
                self.logon = logon_id(token)
                self._launch(token, child, directory)
        finally:
            close_handle(token)

    def _launch(self, token, child, directory):
        name = "\\\\.\\pipe\\HomeScreenTime-" + uuid4().hex
        # This read/write mask deliberately excludes FILE_CREATE_PIPE_INSTANCE.
        acl = f"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x0012019B;;;{child})"
        with descriptor(acl) as (pointer, _):
            security = Security(pointer)
            self.channel = Channel(create_pipe(
                name, 0x00080003, 0x0000000F, 1, MAX_PACKET, MAX_PACKET, 0, c.byref(security),
            ))
        try:
            executable = sys.executable
            args = c.create_unicode_buffer(subprocess.list2cmdline(
                [executable, "-I", "-B", "-m", "screentime.session_agent", name],
            ))
            startup = Startup(size=c.sizeof(Startup), desktop="winsta0\\default")
            # OWNER RIGHTS suppresses the child object's implicit WRITE_DAC as owner.
            with descriptor("D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;RC;;;OW)") as (pointer, _):
                security = Security(pointer)
                if not create_as_user(
                    token, executable, args, c.byref(security), c.byref(security), False,
                    0x08000000, None, str(directory), c.byref(startup), c.byref(self.process),
                ):
                    raise c.WinError(c.get_last_error())
            close_handle(self.process.thread)
            self.process.thread = None
        except BaseException:
            self.close()
            raise

    def running(self):
        return bool(self.process.handle and wait(self.process.handle, 0) == 258)

    def request_logoff(self, child):
        if not self.connected or not self.running() or self.session != active_session():
            return False
        token = w.HANDLE()
        if not user_token(self.session, c.byref(token)):
            if c.get_last_error() == 1008:  # No console user is logged on.
                return False
            raise c.WinError(c.get_last_error())
        try:
            if user_sid(token) != child or logon_id(token) != self.logon or self.session != active_session():
                return False
            # An asynchronous request keeps the test's network restoration timer running.
            if not logoff_session(None, self.session, False):
                raise c.WinError(c.get_last_error())
            return True
        finally:
            close_handle(token)

    def read(self):
        if not self.connected:
            if connect_pipe(self.channel.handle, None):
                return None  # A nonblocking pipe instance became available.
            error = c.get_last_error()
            if error == PIPE_LISTENING:
                return None
            if error != PIPE_CONNECTED:
                raise c.WinError(error)
            peer = w.DWORD()
            if not pipe_pid(self.channel.handle, c.byref(peer)) or peer.value != self.process.pid:
                raise PermissionError("Unexpected client on the session pipe.")
            self.connected = True
        return self.channel.read()

    def close(self):
        if self.channel:
            self.channel.close()
        if self.process.handle:
            # A closed pipe lets the child remove its shell icon on normal stops.
            # Keep a hard bound if the desktop or Explorer is unresponsive.
            if wait(self.process.handle, 500 if self.connected else 0) == 258:
                terminate(self.process.handle, 0)
            close_handle(self.process.handle)
            self.process.handle = None
