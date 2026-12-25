"""The Steam Deck's built-in controller, read exclusively through usbfs.

Taking the USB interface away from the kernel hides the controller from the
Steam client running on the Deck, so the same press never acts on both
machines. Closing the pad gives it back.
"""

import ctypes
import errno
import glob
import logging
import os
import struct
import threading
import time

from . import protocol as p
from .i18n import Problem
from .protocol import Buttons as B, PadState

log = logging.getLogger(__name__)

DECK_ID = ("28de", "1205")
USB_DRIVERS = "/sys/bus/usb/drivers/usbhid"

_SETTINGS_REFRESH = 5.0

# (byte, bit) of the Deck's report -> button of the emulated controller
_BUTTON_MAP = (
    (8, 0, B.R2), (8, 1, B.L2), (8, 2, B.R1), (8, 3, B.L1),
    (8, 4, B.Y), (8, 5, B.B), (8, 6, B.X), (8, 7, B.A),
    (9, 0, B.UP), (9, 1, B.RIGHT), (9, 2, B.LEFT), (9, 3, B.DOWN),
    (9, 4, B.VIEW), (9, 5, B.STEAM), (9, 6, B.MENU), (9, 7, B.L5),
    (10, 0, B.R5), (10, 1, B.LPAD_CLICK), (10, 2, B.RPAD_CLICK),
    (10, 3, B.LPAD_TOUCH), (10, 4, B.RPAD_TOUCH), (10, 6, B.L3), (11, 2, B.R3),
    (13, 1, B.L4), (13, 2, B.R4), (13, 6, B.LSTICK_TOUCH), (13, 7, B.RSTICK_TOUCH),
    (14, 2, B.QAM),
)
_BITS = tuple((1 << ((byte - 8) * 8 + bit), button) for byte, bit, button in _BUTTON_MAP)
_ANALOG = struct.Struct("<4h3h3h4h2H4h2H")


def parse_report(data, timestamp_us):
    """PadState from a 64-byte Deck report, or None for other reports."""
    if len(data) < 60 or data[0] != 1 or data[2] != 9:
        return None
    raw = int.from_bytes(data[8:16], "little")
    buttons = 0
    for mask, button in _BITS:
        if raw & mask:
            buttons |= button
    v = _ANALOG.unpack_from(data, 16)
    return PadState(
        buttons=buttons,
        lpad_x=v[0], lpad_y=v[1], rpad_x=v[2], rpad_y=v[3],
        accel=v[4:7], gyro=v[7:10], quat=v[10:14],
        ltrigger=min(v[14], 32767), rtrigger=min(v[15], 32767),
        lx=v[16], ly=v[17], rx=v[18], ry=v[19],
        lpad_pressure=v[20], rpad_pressure=v[21],
        timestamp_us=timestamp_us,
    )


def settings_command(*pairs):
    data = b"".join(struct.pack("<BH", setting, value & 0xFFFF) for setting, value in pairs)
    return bytes((p.CMD_SET_SETTINGS, len(data))) + data


# --- usbfs ------------------------------------------------------------------

class _Control(ctypes.Structure):
    _fields_ = [("request_type", ctypes.c_uint8), ("request", ctypes.c_uint8),
                ("value", ctypes.c_uint16), ("index", ctypes.c_uint16),
                ("length", ctypes.c_uint16), ("timeout", ctypes.c_uint32),
                ("data", ctypes.c_void_p)]


class _Bulk(ctypes.Structure):
    _fields_ = [("ep", ctypes.c_uint), ("length", ctypes.c_uint),
                ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]


class _DisconnectClaim(ctypes.Structure):
    _fields_ = [("interface", ctypes.c_uint), ("flags", ctypes.c_uint),
                ("driver", ctypes.c_char * 256)]


class _Ioctl(ctypes.Structure):
    _fields_ = [("interface", ctypes.c_int), ("code", ctypes.c_int), ("data", ctypes.c_void_p)]


def _ioc(direction, number, size):
    return direction << 30 | size << 16 | ord("U") << 8 | number


_CONTROL = _ioc(3, 0, ctypes.sizeof(_Control))
_BULK = _ioc(3, 2, ctypes.sizeof(_Bulk))
_RELEASE = _ioc(2, 16, 4)
_IOCTL = _ioc(3, 18, ctypes.sizeof(_Ioctl))
_CONNECT = _ioc(0, 23, 0)
_CLAIM = _ioc(2, 27, ctypes.sizeof(_DisconnectClaim))


def _read(*path):
    with open(os.path.join(*path)) as f:
        return f.read().strip()


def find_deck():
    """(sysfs interface path, interface number, IN endpoint, device node)."""
    for device in glob.glob("/sys/bus/usb/devices/*"):
        try:
            if (_read(device, "idVendor"), _read(device, "idProduct")) != DECK_ID:
                continue
            for interface in sorted(glob.glob(device + "/*:1.*")):
                # Mouse and keyboard are boot interfaces; the controller is not.
                if (_read(interface, "bInterfaceClass") != "03"
                        or _read(interface, "bInterfaceProtocol") != "00"):
                    continue
                for endpoint in glob.glob(interface + "/ep_8*"):
                    node = "/dev/bus/usb/%03d/%03d" % (
                        int(_read(device, "busnum")), int(_read(device, "devnum")))
                    return (interface, int(_read(interface, "bInterfaceNumber"), 16),
                            int(_read(endpoint, "bEndpointAddress"), 16), node)
        except OSError:
            continue
    raise Problem("deck_missing")


class DeckPad:
    def __init__(self):
        self._fd = None
        self._imu_mode = 0
        self._settings = ()
        self._defaults = False
        self._refresh_at = 0.0
        self._lock = threading.Lock()

    def open(self):
        import fcntl
        self._ioctl = fcntl.ioctl
        path, self._interface, self._endpoint, node = find_deck()
        self._sysfs_name = os.path.basename(path)
        fd = os.open(node, os.O_RDWR | os.O_CLOEXEC)
        try:
            self._ioctl(fd, _CLAIM, _DisconnectClaim(self._interface, 0, b""))
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        self._refresh_at = 0.0
        log.info("Deck controller taken (%s)", self._sysfs_name)

    def close(self):
        with self._lock:
            fd, self._fd = self._fd, None
            if fd is None:
                return
            for command in (p.deck_rumble(0, 0), bytes((p.CMD_DEFAULT_MAPPINGS, 0)),
                            bytes((p.CMD_LOAD_DEFAULTS, 0))):
                try:
                    self._send(fd, command)
                except OSError:
                    break
            try:
                self._ioctl(fd, _RELEASE, struct.pack("I", self._interface))
                self._ioctl(fd, _IOCTL, _Ioctl(self._interface, _CONNECT, None))
            except OSError:
                pass
            os.close(fd)
        give_back(self._sysfs_name)
        log.info("Deck controller returned")

    def set_imu_mode(self, mode):
        mode &= 0x1C
        if mode != self._imu_mode:
            self._imu_mode = mode
            self._refresh_at = 0.0

    def set_settings(self, settings):
        """The host's (number, value) pairs; all others get their defaults back."""
        if settings != self._settings:
            self._defaults |= not dict(settings).keys() >= dict(self._settings).keys()
            self._settings = settings
            self._refresh_at = 0.0

    def read(self, timeout_ms=100):
        """The next sample, or None if nothing arrived in time."""
        if time.monotonic() >= self._refresh_at:
            self._refresh_at = time.monotonic() + _SETTINGS_REFRESH
            if self._defaults:
                self._defaults = False
                self.command(bytes((p.CMD_LOAD_DEFAULTS, 0)))
            self.command(bytes((p.CMD_CLEAR_MAPPINGS, 0)))
            self.command(settings_command(
                (p.SETTING_LIZARD_MODE, 0), (p.SETTING_WATCHDOG, 0),
                (p.SETTING_IMU_MODE, self._imu_mode), *self._settings))
        buffer = ctypes.create_string_buffer(64)
        request = _Bulk(self._endpoint, 64, timeout_ms, ctypes.addressof(buffer))
        try:
            size = self._ioctl(self._fd, _BULK, request)
        except OSError as e:
            if e.errno == errno.ETIMEDOUT:
                return None
            raise
        return parse_report(buffer.raw[:size], time.monotonic_ns() // 1000)

    def command(self, command):
        with self._lock:
            if self._fd is not None:
                self._send(self._fd, command)

    def _send(self, fd, command):
        buffer = ctypes.create_string_buffer(bytes(command), 64)
        self._ioctl(fd, _CONTROL, _Control(
            0x21, 0x09, 0x0300, self._interface, 64, 500, ctypes.addressof(buffer)))


def give_back(sysfs_name=None):
    """Rebind the kernel driver; also repairs the state after a crash."""
    try:
        if sysfs_name is None:
            sysfs_name = os.path.basename(find_deck()[0])
        if not os.path.exists(os.path.join(USB_DRIVERS, sysfs_name)):
            with open(os.path.join(USB_DRIVERS, "bind"), "w") as f:
                f.write(sysfs_name)
    except OSError as e:
        log.warning("could not return the controller to the kernel: %s", e)


def battery():
    """(percent, charging, millivolts) of the Deck itself."""
    for supply in glob.glob("/sys/class/power_supply/*"):
        try:
            if _read(supply, "type") != "Battery" or not os.path.exists(supply + "/capacity"):
                continue
            if os.path.exists(supply + "/scope") and _read(supply, "scope") == "Device":
                continue  # a wireless peripheral's battery
            percent = int(_read(supply, "capacity"))
            charging = _read(supply, "status") in ("Charging", "Full", "Not charging")
            try:
                millivolts = int(_read(supply, "voltage_now")) // 1000
            except (OSError, ValueError):
                millivolts = 0
            return percent, charging, millivolts
        except (OSError, ValueError):
            continue
    return 100, False, 0
