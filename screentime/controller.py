# Project: STASI
# Date: 2027-01-01
# Author: Vadim K.Riez

"""Read gamepads in the child session. Only presence and input time leave this module."""
import ctypes as c
from threading import Event, Thread
import time


class XState(c.Structure):
    _fields_ = [("packet", c.c_uint32), ("buttons", c.c_uint16),
                ("lt", c.c_uint8), ("rt", c.c_uint8),
                ("lx", c.c_int16), ("ly", c.c_int16), ("rx", c.c_int16), ("ry", c.c_int16)]

    def active(self):
        # XInput's documented trigger threshold and circular thumbstick dead zones.
        return bool(self.buttons & 0xf3ff or max(self.lt, self.rt) > 30
                    or self.lx**2 + self.ly**2 > 7849**2 or self.rx**2 + self.ry**2 > 8689**2)


class JoyInfo(c.Structure):
    _fields_ = [("size", c.c_uint32), ("flags", c.c_uint32), ("axes", c.c_uint32 * 6),
                ("buttons", c.c_uint32), ("number", c.c_uint32), ("pov", c.c_uint32),
                ("reserved", c.c_uint32 * 2)]


class JoyCaps(c.Structure):
    # JOYCAPSW. Explicit UTF-16 units keep the layout testable off Windows.
    _fields_ = [("manufacturer", c.c_uint16), ("product", c.c_uint16), ("name", c.c_uint16 * 32),
                ("xyz", c.c_uint32 * 6), ("buttons", c.c_uint32), ("period", c.c_uint32 * 2),
                ("ruv", c.c_uint32 * 6), ("caps", c.c_uint32), ("counts", c.c_uint32 * 3),
                ("registry", c.c_uint16 * 32), ("driver", c.c_uint16 * 260)]


class Joystick:
    """WinMM fallback for gamepads Windows exposes through the joystick API."""

    def __init__(self, caps):
        self.pov = bool(caps.caps & 0x10)
        limits = list(caps.xyz) + list(caps.ruv)
        self.axes = {}
        for i in range(6):
            low, high = limits[i*2:i*2+2]
            if high > low and (i < 2 or caps.caps & (1 << (i - 2))):
                self.axes[i] = (low, high - low)
        self.rest = {}

    def active(self, info):
        active = bool(info.buttons or (self.pov and info.pov < 36000))
        for i, (low, span) in self.axes.items():
            value = (info.axes[i] - low) / span
            # Secondary axes can be center-resting sticks or end-resting triggers.
            # Ignore stationary values on connection. Remember a significant change
            # on ambiguous axes rather than treating an offset as permanent activity.
            if i < 2:
                active |= abs(value - .5) > .14
            else:
                previous = self.rest.setdefault(i, value)
                if abs(value - previous) > .14:
                    self.rest[i] = value
                    active = True
        return active


def xinput():
    dll = c.WinDLL("xinput1_4.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    get = dll.XInputGetState
    get.argtypes, get.restype = [c.c_uint32, c.POINTER(XState)], c.c_uint32

    def read(slot):
        state = XState()
        if get(slot, c.byref(state)) == 0:
            return state.active()

    return 4, read


def winmm():
    dll = c.WinDLL("winmm.dll", winmode=0x800)
    get, caps = dll.joyGetPosEx, dll.joyGetDevCapsW
    get.argtypes, get.restype = [c.c_uint, c.POINTER(JoyInfo)], c.c_uint
    caps.argtypes, caps.restype = [c.c_size_t, c.POINTER(JoyCaps), c.c_uint], c.c_uint
    devices = {}

    def read(slot):
        info = JoyInfo(size=c.sizeof(JoyInfo), flags=0xff, pov=0xffff)  # JOY_RETURNALL
        if get(slot, c.byref(info)):
            devices.pop(slot, None)
            return None
        if slot not in devices:
            limits = JoyCaps()
            if caps(slot, c.byref(limits), c.sizeof(limits)):
                return bool(info.buttons)
            devices[slot] = Joystick(limits)
        return devices[slot].active(info)

    return 16, read


class ControllerMonitor:
    """Keep driver calls off the overlay thread. A stalled reader cannot hold the timer on."""

    def __init__(self, foreground):
        self.foreground = foreground
        self.stop = Event()
        self.paused = False
        self.generation = 0
        self.snapshot = (0, False, None, None)
        self.worker = Thread(target=self._run, daemon=True, name="Controller activity")

    def start(self):
        try:
            self.worker.start()
        except RuntimeError:
            pass  # Keyboard, mouse and overlays must still work.

    def reset(self, locked):
        self.paused = locked
        self.generation += 1

    def close(self):
        self.stop.set()
        if self.worker.is_alive():
            self.worker.join(timeout=.2)

    def sample(self, context, now):
        sampled, connected, target, last = self.snapshot
        if self.paused or now - sampled > 1:
            return False, None
        return connected, last if target == (self.generation, context) else None

    def _run(self):
        slots = {}
        for factory in (xinput, winmm):
            try:
                count, read = factory()
            except (OSError, AttributeError):
                continue
            for index in range(count):
                slots[read, index] = 0.
        if not slots:
            return
        active = {}
        while not self.stop.is_set():
            if self.paused:
                active.clear()
                self.stop.wait(.2)
                continue
            self._poll(slots, active, time.monotonic())
            self.stop.wait(.016 if active else .2)

    def _poll(self, slots, active, now):
        generation = self.generation
        target = None
        for key, retry in slots.items():
            if now < retry:
                continue
            read, index = key
            try:
                pressed = read(index)
            except OSError:
                pressed = None
            if pressed is None:
                active.pop(key, None)
                slots[key] = now + 2  # Limit probes for empty ports.
            else:
                if target is None:
                    target = generation, self.foreground()
                if pressed:
                    active[key] = now, target
                elif key not in active or active[key][1] != target:
                    # Switching back to a window must not reuse earlier input.
                    active[key] = 0., None
        last, target = max(active.values(), key=lambda pair: pair[0], default=(0., None))
        self.snapshot = now, bool(active), target, last if target else None
