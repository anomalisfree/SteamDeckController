"""What the controls are doing right now, for the window to show.

The service overwrites one small record in shared memory for every sample and
never waits for a reader, so showing the controls costs the PC nothing.
"""

import mmap
import os
import pwd
import struct
import time
from dataclasses import dataclass

from .config import LIVE

_RECORD = struct.Struct("<IqI2H8hI")  # counter, time, the values, counter again
_FRESH_NS = 500_000_000


@dataclass(frozen=True)
class Live:
    buttons: int = 0
    ltrigger: int = 0
    rtrigger: int = 0
    lx: int = 0
    ly: int = 0
    rx: int = 0
    ry: int = 0
    lpad_x: int = 0
    lpad_y: int = 0
    rpad_x: int = 0
    rpad_y: int = 0


class Writer:
    def __init__(self, user, path=LIVE):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # The same file is kept over a restart: a window may have it mapped.
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o640)
        try:
            os.ftruncate(fd, _RECORD.size)
            try:
                os.fchown(fd, -1, pwd.getpwnam(user).pw_gid)
            except (KeyError, PermissionError):
                pass
            self._map = mmap.mmap(fd, _RECORD.size)
        finally:
            os.close(fd)
        self._count = 0

    def write(self, s):
        self._count = count = (self._count + 1) & 0xFFFFFFFF
        _RECORD.pack_into(
            self._map, 0, count, time.monotonic_ns(), s.buttons, s.ltrigger, s.rtrigger,
            s.lx, s.ly, s.rx, s.ry, s.lpad_x, s.lpad_y, s.rpad_x, s.rpad_y, count)


class Reader:
    def __init__(self, path=LIVE):
        self._path = path
        self._map = None

    def read(self):
        """The current Live, or None while no PC uses the controls."""
        if self._map is None:
            try:
                with open(self._path, "rb") as f:
                    self._map = mmap.mmap(f.fileno(), _RECORD.size, prot=mmap.PROT_READ)
            except (OSError, ValueError):
                return None
        for _ in range(3):
            first, when, *values, last = _RECORD.unpack_from(self._map)
            if first == last:
                return Live(*values) if time.monotonic_ns() - when < _FRESH_NS else None
        return None
