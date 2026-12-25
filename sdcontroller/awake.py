"""Keeps the Deck from dozing off while its controls are used by another PC.

The Deck itself sees no input then, so a virtual mouse moves by one pixel and
back every now and then, but only while the controls are really in use.
"""

import fcntl
import logging
import os
import struct
import time

log = logging.getLogger(__name__)

_INTERVAL = 30.0
_SET_EVBIT, _SET_KEYBIT, _SET_RELBIT = 0x40045564, 0x40045565, 0x40045566
_DEV_SETUP, _DEV_CREATE = 0x405C5503, 0x5501
_EV_SYN, _EV_KEY, _EV_REL, _REL_X, _REL_Y, _BTN_LEFT = 0, 1, 2, 0, 1, 0x110


class KeepAwake:
    def __init__(self):
        self._fd = None
        self._next = 0.0

    def activity(self):
        now = time.monotonic()
        if now < self._next:
            return
        self._next = now + _INTERVAL
        try:
            if self._fd is None:
                self._create()
                return  # the desktop needs a moment to notice the device
            self._move(1)
            self._move(-1)
        except OSError as e:
            log.warning("keep awake: %s", e)

    def _create(self):
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        fcntl.ioctl(fd, _SET_EVBIT, _EV_KEY)
        fcntl.ioctl(fd, _SET_KEYBIT, _BTN_LEFT)
        fcntl.ioctl(fd, _SET_EVBIT, _EV_REL)
        fcntl.ioctl(fd, _SET_RELBIT, _REL_X)
        fcntl.ioctl(fd, _SET_RELBIT, _REL_Y)
        fcntl.ioctl(fd, _DEV_SETUP, struct.pack(
            "<4H80sI", 0x06, 0x1209, 0x0001, 1, b"SteamDeckController keep awake", 0))
        fcntl.ioctl(fd, _DEV_CREATE)
        self._fd = fd
        self._next = time.monotonic() + 1

    def _move(self, dx):
        event = struct.Struct("<qqHHi")
        os.write(self._fd, event.pack(0, 0, _EV_REL, _REL_X, dx))
        os.write(self._fd, event.pack(0, 0, _EV_SYN, 0, 0))

    def close(self):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
