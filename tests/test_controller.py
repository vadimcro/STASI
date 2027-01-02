# Project: STASI
# Date: 2027-01-01
# Author: Vadim K.Riez

import ctypes as c
from datetime import datetime
import sys
import unittest
from unittest.mock import Mock, patch

from screentime.controller import ControllerMonitor, JoyCaps, JoyInfo, Joystick, XState, winmm, xinput
from screentime.model import Meter, Signals, default_schedule


class GamepadTests(unittest.TestCase):
    def test_native_layouts(self):
        self.assertEqual((c.sizeof(XState), XState.lx.offset), (16, 8))
        self.assertEqual((c.sizeof(JoyInfo), JoyInfo.buttons.offset, JoyInfo.pov.offset), (52, 32, 40))
        self.assertEqual((c.sizeof(JoyCaps), JoyCaps.caps.offset), (728, 128))

    def test_xinput_buttons_sticks_triggers_and_neutral_noise(self):
        for state in (XState(), XState(packet=981, buttons=0xc00, lt=30, rt=27, lx=-7849, ry=8689)):
            self.assertFalse(state.active())
        for key, value in (("buttons", 1), ("buttons", 4096), ("lt", 31), ("rt", 250),
                           ("lx", -7850), ("ly", 8200), ("rx", 9000), ("ry", -32768)):
            self.assertTrue(XState(**{key: value}).active(), key)
        self.assertTrue(XState(lx=6000, ly=-6000).active())

    def test_winmm_controls_ignore_unsupported_axes_and_unmoved_triggers(self):
        caps = JoyCaps(caps=0x11)
        caps.xyz[:] = [0, 65535]*3
        pad = Joystick(caps)
        info = JoyInfo(pov=65535)
        info.axes[:] = [34000, 30800, 65535, 0, 0, 0]
        self.assertFalse(pad.active(info))
        info.axes[3] = 42000
        info.axes[2] = 63000
        self.assertFalse(pad.active(info))
        info.axes[2] = 14000
        self.assertTrue(pad.active(info))
        info.pov = 0
        self.assertTrue(pad.active(info))
        info.pov = 65535
        info.buttons = 8
        self.assertTrue(pad.active(info))
        info.buttons = 0
        info.axes[1] = 6000
        self.assertTrue(pad.active(info))
        self.assertTrue(pad.active(info))
        self.assertFalse(Joystick(JoyCaps()).active(JoyInfo()))

    def test_driver_bindings_transmit_only_activity_and_connection(self):
        dll = Mock()
        with patch.object(c, "WinDLL", create=True, return_value=dll):
            count, read = xinput()
            self.assertEqual(count, 4)
            dll.XInputGetState.return_value = 1167
            self.assertIsNone(read(1))
            def sample(index, ptr):
                ptr._obj.rt = 99
                return 0
            dll.XInputGetState.side_effect = sample
            self.assertTrue(read(0))
            count, read = winmm()
            self.assertEqual(count, 16)
            def position(index, ptr):
                self.assertEqual((ptr._obj.size, ptr._obj.flags), (52, 255))
                ptr._obj.buttons = 4
                return 0
            dll.joyGetPosEx.side_effect = position
            dll.joyGetDevCapsW.return_value = 0
            self.assertTrue(read(7))
            dll.joyGetPosEx.side_effect = None
            dll.joyGetPosEx.return_value = 167
            self.assertIsNone(read(7))

    def test_hotplug_focus_disconnect_lock_and_stalled_driver(self):
        game, other = (1, 100), (2, 200)
        target = Mock(return_value=game)
        reader = ControllerMonitor(target)
        pad = Mock(return_value=None)
        idle = Mock(return_value=False)
        slots, active = {(pad, 1): 0, (idle, 2): 0}, {}
        def poll(now):
            reader._poll(slots, active, now)
            return reader.sample(game, now)
        self.assertEqual(poll(0), (True, None))
        pad.return_value = True
        self.assertEqual(poll(1), (True, None))
        self.assertEqual(poll(2), (True, 2))
        pad.return_value = False
        self.assertEqual(poll(2.03), (True, 2))
        self.assertEqual(reader.sample(other, 2.04), (True, None))
        target.return_value = other
        poll(2.05)
        target.return_value = game
        self.assertEqual(poll(2.06), (True, None))
        pad.return_value = True
        self.assertEqual(poll(3), (True, 3))
        reader.reset(True)
        self.assertEqual(reader.sample(game, 3.1), (False, None))
        reader.reset(False)
        self.assertEqual(reader.sample(game, 3.2), (True, None))
        self.assertEqual(poll(4), (True, 4))
        pad.return_value = None
        self.assertEqual(poll(4.1), (True, None))
        idle.side_effect = OSError("controller unavailable")
        self.assertEqual(poll(4.2), (False, None))
        pad.return_value = True
        self.assertEqual(poll(7), (True, 7))
        self.assertEqual(reader.sample(game, 9), (False, None))

    def test_activity_requires_present_recent_input_and_foreground_gpu(self):
        wall = datetime(2027, 1, 1, 13)
        for overrides, state in (({}, "active"), ({"controller_connected": False}, "afk"),
                                 ({"controller_at": None}, "afk"), ({"controller_at": -30}, "afk"),
                                 ({"controller_at": 2}, "afk"), ({"gpu": 0}, "gpu_idle"),
                                 ({"gpu": None}, "signal_unavailable"), ({"exempt": True}, "exempt"),
                                 ({"online": False}, "signal_unavailable"), ({"window": 0}, "afk"),
                                 ({"keyboard_at": 0, "mouse_at": 0}, "active")):
            with self.subTest(overrides=overrides):
                meter = Meter(default_schedule())
                args = dict(window=1, pid=100, controller_connected=True, controller_at=0, gpu=1)
                sig = Signals(**(args | overrides))
                meter.sample(wall, 0, sig)
                result = meter.sample(wall, 1, sig)
                self.assertEqual(result.state, state)
                self.assertEqual(result.used, int(state == "active"))

    def test_controller_only_play_pauses_and_resumes_without_billing_idle_gap(self):
        meter = Meter(default_schedule())
        def sample(now, last):
            return meter.sample(datetime(2027, 1, 1, 13), now,
                                Signals("game.exe", 1, 42, gpu=4, controller_connected=True, controller_at=last))
        for t in range(30):
            self.assertEqual(sample(t, 0).used, t)
        self.assertEqual(sample(30, 0).state, "afk")
        self.assertEqual(sample(70, 70).used, 29)
        self.assertEqual(sample(71, 71).used, 30)

    @unittest.skipUnless(sys.platform == "win32", "Native Windows gamepad APIs")
    def test_windows_controller_calls_with_or_without_attached_gamepads(self):
        for factory in (xinput, winmm):
            count, read = factory()
            for slot in range(count):
                self.assertIn(read(slot), (None, True, False))
