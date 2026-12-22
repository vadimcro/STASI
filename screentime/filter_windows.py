# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Session-scoped Windows Filtering Platform rules for one child SID."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager
from uuid import UUID, uuid4

from .windows import bind

ADVAPI = c.WinDLL("advapi32", use_last_error=True)
KERNEL = c.WinDLL("kernel32", use_last_error=True)
FWPU = c.WinDLL("fwpuclnt", use_last_error=True)
GUID = c.c_ubyte * 16
ALE_USER_ID = "af043a0a-b34d-4f86-979c-c90371af6e66"
LAYERS = {
    "IPv4 outgoing": "c38d57d1-05a7-4c33-904f-7fbceee60e82",
    "IPv6 outgoing": "4a72393b-319f-44bc-84c3-ba54dcb3b6b4",
    "IPv4 incoming": "e1cd9fe7-f4b5-4273-96c0-592e487b8650",
    "IPv6 incoming": "a3b42c97-9f04-4672-b87e-cee9c483257f",
}
FWP_SECURITY_DESCRIPTOR_TYPE = 14
FWP_ACTION_BLOCK = 0x1001
FWPM_SESSION_FLAG_DYNAMIC = 1


def guid(value):
    return GUID.from_buffer_copy(UUID(value).bytes_le)


class Display(c.Structure):
    _fields_ = [("name", w.LPWSTR), ("description", w.LPWSTR)]


class Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", w.LPVOID)]


class Value(c.Structure):
    _fields_ = [("kind", c.c_int), ("pointer", w.LPVOID)]


class Condition(c.Structure):
    _fields_ = [("key", GUID), ("match", c.c_int), ("value", Value)]


class Action(c.Structure):
    _fields_ = [("kind", w.DWORD), ("key", GUID)]


class Context(c.Union):
    _fields_ = [("raw", c.c_uint64), ("key", GUID)]


class Filter(c.Structure):
    _fields_ = [
        ("key", GUID), ("display", Display), ("flags", w.DWORD), ("provider", w.LPVOID),
        ("provider_data", Blob), ("layer", GUID), ("sub_layer", GUID), ("weight", Value),
        ("count", w.DWORD), ("conditions", c.POINTER(Condition)), ("action", Action),
        ("context", Context), ("reserved", w.LPVOID), ("id", c.c_uint64), ("effective_weight", Value),
    ]


class Session(c.Structure):
    _fields_ = [
        ("key", GUID), ("display", Display), ("flags", w.DWORD), ("timeout_ms", w.DWORD),
        ("pid", w.DWORD), ("sid", w.LPVOID), ("username", w.LPWSTR), ("kernel", w.BOOL),
    ]


class SubLayer(c.Structure):
    _fields_ = [
        ("key", GUID), ("display", Display), ("flags", w.DWORD), ("provider", w.LPVOID),
        ("provider_data", Blob), ("weight", w.USHORT),
    ]


sddl_to_sd = bind(
    ADVAPI, "ConvertStringSecurityDescriptorToSecurityDescriptorW", w.BOOL,
    w.LPCWSTR, w.DWORD, c.POINTER(w.LPVOID), c.POINTER(w.DWORD),
)
local_free = bind(KERNEL, "LocalFree", w.HANDLE, w.HANDLE)
engine_open = bind(
    FWPU, "FwpmEngineOpen0", w.DWORD, w.LPCWSTR, w.DWORD, w.LPVOID,
    c.POINTER(Session), c.POINTER(w.HANDLE),
)
engine_close = bind(FWPU, "FwpmEngineClose0", w.DWORD, w.HANDLE)
begin = bind(FWPU, "FwpmTransactionBegin0", w.DWORD, w.HANDLE, w.DWORD)
commit = bind(FWPU, "FwpmTransactionCommit0", w.DWORD, w.HANDLE)
abort = bind(FWPU, "FwpmTransactionAbort0", w.DWORD, w.HANDLE)
add_sub_layer = bind(FWPU, "FwpmSubLayerAdd0", w.DWORD, w.HANDLE, c.POINTER(SubLayer), w.LPVOID)
add_filter = bind(
    FWPU, "FwpmFilterAdd0", w.DWORD, w.HANDLE, c.POINTER(Filter), w.LPVOID, c.POINTER(c.c_uint64),
)


@contextmanager
def descriptor(sddl):
    pointer, size = w.LPVOID(), w.DWORD()
    if not sddl_to_sd(sddl, 1, c.byref(pointer), c.byref(size)):
        raise c.WinError(c.get_last_error())
    try:
        yield pointer, size.value
    finally:
        local_free(pointer)


def check(status, description):
    if status:
        raise OSError(f"{description} failed (WFP 0x{status:08X}).")


class ConnectionBlock:
    def __init__(self, child_sid):
        self.sid = child_sid
        self.engine = None

    @property
    def active(self):
        return bool(self.engine)

    def start(self):
        if self.engine:
            return
        handle = w.HANDLE()
        session = Session(
            display=Display("Screen Time network restrictions"),
            flags=FWPM_SESSION_FLAG_DYNAMIC, timeout_ms=3000,
        )
        check(engine_open(None, 0xFFFFFFFF, None, c.byref(session), c.byref(handle)), "Open engine")
        try:
            check(begin(handle, 0), "Begin transaction")
            try:
                self._add_rules(handle)
                check(commit(handle), "Commit child network filters")
            except BaseException:
                abort(handle)
                raise
        except BaseException:
            engine_close(handle)
            raise
        self.engine = handle

    def _add_rules(self, handle):
        key = GUID.from_buffer_copy(uuid4().bytes_le)
        sublayer = SubLayer(key=key, display=Display("Screen Time child network"), weight=0xE000)
        check(add_sub_layer(handle, c.byref(sublayer), None), "Add sublayer")
        with descriptor(f"O:SYG:SYD:P(A;;CC;;;{self.sid})") as (pointer, length):
            blob = Blob(length, pointer.value)
            condition = Condition(
                guid(ALE_USER_ID), 0, Value(FWP_SECURITY_DESCRIPTOR_TYPE, c.addressof(blob)),
            )
            for name, key_string in LAYERS.items():
                rule = Filter(
                    display=Display(f"Screen Time child {name}"),
                    layer=guid(key_string), sub_layer=key,
                    count=1, conditions=c.pointer(condition), action=Action(FWP_ACTION_BLOCK),
                )
                check(add_filter(handle, c.byref(rule), None, None), f"Add {name} filter")

    def close(self):
        if self.engine:
            check(engine_close(self.engine), "Remove child network filters")
            self.engine = None
