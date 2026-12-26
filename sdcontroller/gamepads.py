"""The controllers of Xbox and PlayStation, for a PC.

Consoles ask a controller to prove with a chip that it is licensed, which this
cannot do; PCs do not. Every new sample of the Deck becomes one report.

The Xbox controller is the wireless one of 2020 over low energy, and over a cable
the wired one of the Xbox 360, which Windows knows without a HID descriptor. The
DualSense follows Linux's hid-playstation and the descriptors nondebug published.
"""

import struct
import zlib
from dataclasses import replace

from . import protocol as p, rawusb
from .bluetooth import LowEnergy
from .core import Emulated
from .protocol import Buttons as B
from .usb import Identity

_BATTERY_INTERVAL = 5.0
_RUMBLE_INTERVAL = 0.05  # the Deck's firmware chokes on faster rumble updates
_TOUCHES = B.LPAD_TOUCH | B.RPAD_TOUCH

# up, right, down, left -> clockwise from the top; opposite ones cancel each other
_DIRECTIONS = {(0, 1): 0, (1, 1): 1, (1, 0): 2, (1, -1): 3, (0, -1): 4, (-1, -1): 5,
               (-1, 0): 6, (-1, 1): 7}


def direction(buttons):
    """0 to 7, or None if the D-pad is not used."""
    return _DIRECTIONS.get((bool(buttons & B.RIGHT) - bool(buttons & B.LEFT),
                            bool(buttons & B.UP) - bool(buttons & B.DOWN)))


def _mask(buttons, table):
    bits = 0
    for button, bit in table:
        if buttons & button:
            bits |= 1 << bit
    return bits


class Gamepad(Emulated):
    """What the two have in common: a state per sample, and two motors."""

    imu = 0

    def _reset(self):
        super()._reset()
        self._motors = 0, 0       # left, right, as the host wants them
        self._motors_until = None  # None: until it says otherwise
        self._motors_sent = 0, 0
        self._motors_at = 0.0
        self._charge = 100, False
        self._charge_sent = None

    def process(self, state):
        self._watch(state)
        self._pad.set_imu_mode(self.imu)
        self._pad.set_settings(())
        with self._ready:
            self._state = state
            self._latched |= state.buttons & ~_TOUCHES
            self._ready.notify()
        self._show(state)

    def tick(self):
        now = self._clock()
        if now >= self._battery_due:
            self._battery_due = now + _BATTERY_INTERVAL
            self._charge = self._battery()[:2]
        motors, until = self._motors, self._motors_until
        if until is not None and now >= until:
            motors = 0, 0
        if (motors != self._motors_sent or any(motors)) and now - self._motors_at >= _RUMBLE_INTERVAL:
            self._motors_sent, self._motors_at = motors, now
            self._pad.command(p.deck_rumble(*motors))

    def next_report(self, timeout, bluetooth=False):
        with self._ready:
            if self._state is None:
                self._ready.wait(timeout)
            if self._state is None:
                return None
            state = replace(self._state, buttons=self._state.buttons | self._latched)
            self._state, self._latched = None, 0
        return self.encode(state, bluetooth)

    def encode(self, state, bluetooth):
        raise NotImplementedError


# --- Xbox

XBOX_NAME = "Xbox Wireless Controller"
XBOX_IN, XBOX_OUT = 0x01, 0x03
# A wired Xbox 360 controller, which every Windows game knows
XBOX_USB = rawusb.Identity(
    device=bytes.fromhex("12010002ffffff405e048e02140101020301"),
    config=bytes.fromhex("0902310001 0100a0fa 0904000002ff5d0100"
                         "1121000101258114000000001301080000"  # reports of 20 and 8 bytes
                         "07058103200001 07050103200008"),
    strings=("Microsoft Corporation", "Controller", "000000000001"),
    vendor_answers=(  # the controls it has, and its motors
        (1, 0x0100, bytes.fromhex("0014fff7ffffc0ffc0ffc0ffc0ff000000000000")),
        (1, 0x0000, bytes.fromhex("000800ffff000000"))))
XBOX_REPORT_MAP = bytes.fromhex(
    "05010905a10185010901a10009300931150027ffff0000950275108102c00901"
    "a10009320935150027ffff0000950275108102c0050209c5150026ff03950175"
    "0a810215002500750695018103050209c4150026ff039501750a810215002500"
    "75069501810305010939150125083500463b0166140075049501814275049501"
    "15002500350045006500810305091901290f150025017501950f810215002500"
    "750195018103050c0ab200150025019501750181021500250075079501810305"
    "0f09218503a10209971500250175049501910215002500750495019103097015"
    "0025647508950491020950660110550e150026ff0075089501910209a7150026"
    "ff0075089501910265005500097c150026ff00750895019102c0c0")
XBOX_BLUETOOTH = LowEnergy(
    name=XBOX_NAME, device_id="usb:045E:0B13:0509", hosts_file="xbox.json", identity="xbox",
    report_map=XBOX_REPORT_MAP, inputs=((XBOX_IN, 16),), outputs=((XBOX_OUT, 8),),
    state_report=XBOX_IN)

_XBOX_BITS = ((B.A, 0), (B.B, 1), (B.X, 3), (B.Y, 4), (B.L1, 6), (B.R1, 7), (B.VIEW, 10),
              (B.MENU, 11), (B.STEAM, 12), (B.L3, 13), (B.R3, 14))
_XBOX_360_BITS = ((B.UP, 0), (B.DOWN, 1), (B.LEFT, 2), (B.RIGHT, 3), (B.MENU, 4), (B.VIEW, 5),
                  (B.L3, 6), (B.R3, 7), (B.L1, 8), (B.R1, 9), (B.STEAM, 10), (B.A, 12), (B.B, 13),
                  (B.X, 14), (B.Y, 15))


class XboxController(Gamepad):
    def encode(self, state, bluetooth):
        if not bluetooth:
            return 0, struct.pack(
                "<BHBB4h6x", 20, _mask(state.buttons, _XBOX_360_BITS), state.ltrigger >> 7,
                state.rtrigger >> 7, state.lx, state.ly, state.rx, state.ry)
        hat = direction(state.buttons)
        return XBOX_IN, struct.pack(
            "<6HBHB", state.lx + 32768, 32767 - state.ly, state.rx + 32768, 32767 - state.ry,
            state.ltrigger >> 5, state.rtrigger >> 5, 0 if hat is None else hat + 1,
            _mask(state.buttons, _XBOX_BITS), bool(state.buttons & B.QAM))

    @property
    def charge(self):
        return self._charge[0]

    def output(self, report_id, body):
        self._note(report_id, body[:1], body)
        if report_id == XBOX_OUT and len(body) >= 8:
            # Percent for both triggers, the strong and the weak motor; then on and
            # off times in 10 ms, and how often to repeat them
            on, left_trigger, right_trigger, strong, weak, sustain, pause, loops = body[:8]
            left = max(strong if on & 2 else 0, left_trigger if on & 8 else 0)
            right = max(weak if on & 1 else 0, right_trigger if on & 4 else 0)
            self._motors_until = self._clock() + (sustain + pause) * (loops + 1) / 100
            self._motors = tuple(min(100, v) * 65535 // 100 for v in (left, right))
        elif report_id == 0 and len(body) >= 4 and body[0] == 8:
            self._motors_until, self._motors = None, (body[2] * 257, body[3] * 257)


# --- DualSense

DUALSENSE_NAME = "DualSense Wireless Controller"
DS_IN, DS_IN_BLUETOOTH, DS_OUT, DS_OUT_BLUETOOTH = 0x01, 0x31, 0x02, 0x31
DUALSENSE_USB = Identity(
    vendor=0x054C, product=0x0CE6, release=0x0100, manufacturer="Sony Interactive Entertainment",
    name=DUALSENSE_NAME, serial="000000000001", report_descriptor=bytes.fromhex(
        "05010905a1018501093009310932093509330934150026ff0075089506810206"
        "00ff09209501810205010939150025073500463b016514750495018142650005"
        "091901290f150025017501950f81020600ff0921950d81020600ff0922150026"
        "ff0075089534810285020923952f9102850509339528b10285080934952fb102"
        "850909249513b102850a0925951ab10285200926953fb102852109279504b102"
        "85220940953fb10285800928953fb10285810929953fb1028582092a9509b102"
        "8583092b953fb1028584092c953fb1028585092d9502b10285a0092e9501b102"
        "85e0092f953fb10285f00930953fb10285f10931953fb10285f20932950fb102"
        "85f40935953fb10285f509369503b102c0"))
DUALSENSE_REPORT_MAP = bytes.fromhex(
    "05010905a10185010930093109320935150026ff007508950481020939150025"
    "073500463b016514750495018142650005091901290e150025017501950e8102"
    "750695018101050109330934150026ff007508950281020600ff150026ff0075"
    "08954d853109319102093b810285320932958d91028533093395cd9102853409"
    "34960d01910285350935964d01910285360936968d0191028537093796cd0191"
    "0285380938960d0291028539093996220291020680ff850509339528b1028508"
    "0934952fb102850909249513b10285200926953fb10285220940953fb1028580"
    "0928953fb10285810929953fb1028582092a9509b1028583092b953fb10285f1"
    "0931953fb10285f20932950fb10285f00930953fb102c0")

_DS_BITS = ((B.X, 4), (B.A, 5), (B.B, 6), (B.Y, 7), (B.L1, 8), (B.R1, 9), (B.VIEW, 12), (B.MENU, 13),
            (B.L3, 14), (B.R3, 15), (B.STEAM, 16), (B.LPAD_CLICK, 17), (B.RPAD_CLICK, 17),
            (B.QAM, 18))
_PAD_WIDTH, _PAD_HEIGHT = 1920, 1080
_CALIBRATION, _PAIRING, _FIRMWARE = 0x05, 0x09, 0x20
# No bias, and the scales of the Deck: 16 steps per degree/s, 8192 steps per g (halved)
_CALIBRATED = struct.pack("<17h6x", 0, 0, 0, *(32000, -32000) * 3, 2000, 2000, *(8192, -8192) * 3)
_BUILT = (b"Jun 19 202314:47:34" + struct.pack("<HHII", 3, 0x44, 0x0413, 0x0110002A)
          ).ljust(43, b"\0") + struct.pack("<H", 0x0630)


def _short(value):
    return max(-32768, min(32767, value))


def _axis(value):
    return max(0, min(255, value + 32768 >> 8))


class DualSense(Gamepad):
    imu = p.IMU_ACCEL | p.IMU_GYRO

    def __init__(self, address, *args, **options):
        self.address = address  # six bytes
        super().__init__(*args, **options)

    def _reset(self):
        super()._reset()
        self._sequence = 0
        self._full = False  # a host that knows a DualSense asks for the long reports
        self._fingers = [0x80, 0x80]  # what each trackpad's finger is called; 0x80: lifted
        self._touches = 0
        self._points = [bytes(3), bytes(3)]

    def _touchpad(self, state):
        """The Deck's trackpads are the two halves of the touchpad."""
        out = b""
        for i, x, y, touch in ((0, state.lpad_x, state.lpad_y, B.LPAD_TOUCH),
                               (1, state.rpad_x, state.rpad_y, B.RPAD_TOUCH)):
            if state.buttons & touch:
                if self._fingers[i] & 0x80:
                    self._touches = (self._touches + 1) & 0x7F
                    self._fingers[i] = self._touches
                half = _PAD_WIDTH // 2
                left = i * half + (x + 32768) * (half - 1) // 65535
                top = (32767 - y) * (_PAD_HEIGHT - 1) // 65535
                self._points[i] = (left | top << 12).to_bytes(3, "little")
            else:
                self._fingers[i] |= 0x80
            out += bytes((self._fingers[i],)) + self._points[i]
        return out

    def encode(self, state, bluetooth):
        hat = direction(state.buttons)
        buttons = (8 if hat is None else hat) | _mask(state.buttons, _DS_BITS)
        buttons |= (state.ltrigger > 127) << 10 | (state.rtrigger > 127) << 11
        sticks = bytes((_axis(state.lx), _axis(-state.ly), _axis(state.rx), _axis(-state.ry)))
        triggers = bytes((state.ltrigger >> 7, state.rtrigger >> 7))
        self._sequence = sequence = (self._sequence + 1) & 0xFF
        touches = self._touchpad(state)
        if bluetooth and not self._full:
            return DS_IN, (sticks + (buttons & 0x3FFFF | (sequence & 0x3F) << 18).to_bytes(3, "little")
                           + triggers)
        # The Deck: x right, y away from the player, z up. Here y is up and z towards the player
        (gx, gy, gz), (ax, ay, az) = state.gyro, state.accel
        percent, charging = self._charge
        battery = 0x2A if charging and percent >= 100 else charging << 4 | min(10, percent // 10)
        body = b"".join((
            sticks, triggers, bytes((sequence,)), buttons.to_bytes(4, "little"), bytes(4),
            struct.pack("<6hI", gx, gz, _short(-gy), ax >> 1, az >> 1, -ay >> 1,
                        state.timestamp_us * 3 & 0xFFFFFFFF),
            b"\0", touches, bytes(12), bytes((battery, 0 if bluetooth else 0x18, 0)), bytes(8)))
        if not bluetooth:
            return DS_IN, body
        return DS_IN_BLUETOOTH, _checked(
            0xA1, DS_IN_BLUETOOTH, (bytes(((sequence & 15) << 4 | 1,)) + body).ljust(73, b"\0"))

    # --- host -> Deck

    def feature_get(self, report_id, bluetooth=False):
        if report_id == _CALIBRATION:
            body = _CALIBRATED
        elif report_id == _PAIRING:
            body = (self.address[::-1] + b"\x08\x25").ljust(19, b"\0")
        elif report_id == _FIRMWARE:
            body = _BUILT.ljust(63, b"\0")
        else:
            return None
        self._note(3, bytes((report_id,)), bytes((report_id,)))
        self._full = True
        if bluetooth:
            body = _checked(0xA3, report_id, body[:-4])
        return bytes((report_id,)) + body

    def output(self, report_id, body):
        self._note(report_id, body[:1], body)
        if report_id == DS_OUT_BLUETOOTH and len(body) >= 4:
            self._full = True
            # Linux numbers its reports and adds a tag, others start with a plain 2
            body = body[1:] if body[0] & 15 else body[2:]
        elif report_id != DS_OUT:
            return
        if len(body) < 4:
            return
        # Without one of these flags the motors belong to the sound, which is not there
        wanted = body[0] & 1 or len(body) > 38 and body[38] & 4
        self._motors = (body[3] * 257, body[2] * 257) if wanted else (0, 0)


def _checked(seed, report_id, body):
    """Over Bluetooth the reports of a DualSense end with a checksum."""
    return body + struct.pack("<I", zlib.crc32(bytes((seed, report_id)) + body))
