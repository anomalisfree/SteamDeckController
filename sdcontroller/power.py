"""The Deck's own screen brightness and battery."""

import glob
import logging
import os
import threading
import time

from .config import DARK

log = logging.getLogger(__name__)

_LEASE = 4.0
_LOWEST = 0.03


class Backlight:
    """Brightness from 0 to 1, in even steps for the eye."""

    def __init__(self, root="/sys/class/backlight"):
        self._path = next(iter(sorted(glob.glob(root + "/*"))), None)
        self._max = self._read("max_brightness") if self._path else 0
        self.usable = bool(self._max) and os.access(self._path + "/brightness", os.W_OK)

    def _read(self, name):
        try:
            with open(f"{self._path}/{name}") as f:
                return int(f.read())
        except (OSError, ValueError):
            return 0

    def _write(self, name, value):
        with open(f"{self._path}/{name}", "w") as f:
            f.write(str(value))

    @property
    def raw(self):
        return self._read("brightness")

    @raw.setter
    def raw(self, value):
        self._write("brightness", value)

    def get(self):
        return (self.raw / self._max) ** 0.5

    def set(self, level):
        self.raw = max(1, round(self._max * max(_LOWEST, min(1, level)) ** 2))

    def lamp(self, on):
        """Only root may do this, and not every panel obeys."""
        try:
            self._write("bl_power", 0 if on else 4)
        except OSError:
            pass


class Dark:
    """Turns the screen's light off for as long as the window keeps asking.

    The service does it, so the light comes back even if the window dies; the
    old brightness is kept in a file in case the service dies too.
    """

    def __init__(self, backlight=None, path=DARK, clock=time.monotonic):
        self._light = backlight or Backlight()
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._until = None
        if os.path.exists(path):
            self._restore()

    @property
    def on(self):
        return self._until is not None

    def set(self, on):
        with self._lock:
            if not on:
                if self.on:
                    self._restore()
                return
            if not self._light.usable:
                return
            if not self.on:
                with open(self._path, "w") as f:
                    f.write(str(self._light.raw))
                self._light.raw = 0
                self._light.lamp(False)
            self._until = self._clock() + _LEASE

    def check(self):
        with self._lock:
            if self.on and self._clock() > self._until:
                self._restore()

    def _restore(self):
        self._until = None
        try:
            with open(self._path) as f:
                before = int(f.read())
            self._light.lamp(True)
            if self._light.raw == 0:  # else somebody has chosen another brightness
                self._light.raw = before
            os.unlink(self._path)
        except (OSError, ValueError) as e:
            log.warning("screen brightness: %s", e)


def time_left(root="/sys/class/power_supply"):
    """Hours until the battery is empty, or None if it is not known."""
    for supply in glob.glob(root + "/BAT*"):
        for amount, flow in (("charge_now", "current_now"), ("energy_now", "power_now")):
            try:
                with open(f"{supply}/{amount}") as a, open(f"{supply}/{flow}") as f:
                    left, used = int(a.read()), abs(int(f.read()))
            except (OSError, ValueError):
                continue
            if used and left / used < 100:
                return left / used
    return None
