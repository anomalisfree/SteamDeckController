"""The virtual gamepad Steam gives an app in game mode, for moving around in it."""

import fcntl
import glob
import os
import struct

_EVENT = struct.Struct("llHHi")
_KEY_BITS = 0x80000000 | 96 << 16 | ord("E") << 8 | 0x21
_EV_KEY, _EV_ABS, _GAMEPAD = 1, 3, 0x130
_KEYS = {0x130: "select", 0x131: "exit", 0x220: "up", 0x221: "down", 0x222: "left", 0x223: "right"}
_HAT = {16: ("left", "right"), 17: ("up", "down")}
_STICK = {0: ("left", "right"), 1: ("up", "down")}


class Gamepad:
    def __init__(self):
        self._pads = {}
        self._pushed = {}
        self._others = set()

    def __bool__(self):
        return bool(self._pads)

    def scan(self):
        for path in glob.glob("/dev/input/event*"):
            if path in self._pads:
                continue
            try:
                known = path, os.stat(path).st_ctime_ns
                if known in self._others:
                    continue
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError:
                continue
            try:
                keys = fcntl.ioctl(fd, _KEY_BITS, bytes(96))
                gamepad = keys[_GAMEPAD // 8] >> _GAMEPAD % 8 & 1
            except OSError:
                gamepad = False
            if gamepad:
                self._pads[path] = fd
            else:
                self._others.add(known)
                os.close(fd)

    def actions(self):
        """Actions since the last call."""
        found = []
        for path, fd in list(self._pads.items()):
            try:
                while data := os.read(fd, _EVENT.size * 32):
                    for _, _, kind, code, value in _EVENT.iter_unpack(data):
                        action = self._action(path, kind, code, value)
                        if action:
                            found.append(action)
            except BlockingIOError:
                pass
            except OSError:  # unplugged
                os.close(self._pads.pop(path))
        return found

    def _action(self, path, kind, code, value):
        if kind == _EV_KEY:
            return _KEYS.get(code) if value == 1 else None
        if kind != _EV_ABS or code not in _HAT and code not in _STICK:
            return None
        limit = 1 if code in _HAT else 20000
        if abs(value) >= limit:
            direction = (value > 0) - (value < 0)
        elif abs(value) * 2 < limit:
            direction = 0
        else:
            return None  # between the thresholds: keep the last direction
        if self._pushed.get((path, code), 0) == direction:
            return None
        self._pushed[path, code] = direction
        return (_HAT.get(code) or _STICK[code])[direction > 0] if direction else None
