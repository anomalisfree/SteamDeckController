"""The Switch Pro Controller: what a Nintendo Switch or Switch 2 talks to.

The console sends output reports with a rumble state and often a subcommand, the
controller answers and otherwise sends its state 120 times a second. The layouts
follow dekuNukem's Nintendo_Switch_Reverse_Engineering and NXBT (MIT), and for the
orientation MissionControl's description of the format.
"""

import logging
import math
import struct
import time

from . import protocol as p
from .core import Emulated
from .protocol import Buttons as B
from .stream import playable
from .usb import Identity

log = logging.getLogger(__name__)

NAME = "Pro Controller"

USB = Identity(
    vendor=0x057E, product=0x2009, release=0x0200,
    manufacturer="Nintendo Co., Ltd.", name=NAME, serial="000000000001",
    report_descriptor=bytes.fromhex(
        "050115000904a1018530050105091901290a150025017501950a550065008102"
        "0509190b290e150025017501950481027501950281030b01000100a1000b3000"
        "01000b310001000b320001000b35000100150027ffff0000751095048102c00b"
        "39000100150025073500463b0165147504950181020509190f29121500250175"
        "01950481027508953481030600ff852109017508953f8103858109027508953f"
        "8103850109037508953f9183851009047508953f9183858009057508953f9183"
        "858209067508953f9183c0"))

BLUETOOTH_REPORT_MAP = bytes.fromhex(
    "05010905a1010601ff8521092175089530810285300930750895308102853109"
    "317508966901810285320932750896690181028533093375089669018102853f"
    "0509190129101500250175019510810205010939150025077504950181420509"
    "7504950181010501093009310933093416000027ffff00007510950481020601"
    "ff85010901750895309102851009107508953091028511091175089530910285"
    "120912750895309102c0")

# Reports, with their size without the ID
IN_REPLY, IN_STATE, IN_USB = 0x21, 0x30, 0x81
OUT_COMMAND, OUT_RUMBLE, OUT_USB = 0x01, 0x10, 0x80
BLUETOOTH_SIZE, USB_SIZE = 48, 63

INTERVAL = 1 / 120
_SLOW, _FIRST = 1 / 15, 1.0  # while the console is still setting the controller up
_SETUP_SECONDS = 5.0
_BATTERY_INTERVAL = 5.0
_RUMBLE_TIMEOUT = 0.25

# (byte of the state, bit) of each button. LABELS: what is printed on it counts.
_BUTTONS = {
    B.R1: (0, 6), B.VIEW: (1, 0), B.MENU: (1, 1), B.R3: (1, 2), B.L3: (1, 3),
    B.STEAM: (1, 4), B.QAM: (1, 5),
    B.DOWN: (2, 0), B.UP: (2, 1), B.RIGHT: (2, 2), B.LEFT: (2, 3), B.L1: (2, 6),
}
_Y, _X, _B, _A = (0, 0), (0, 1), (0, 2), (0, 3)
_LABELS = {B.A: _A, B.B: _B, B.X: _X, B.Y: _Y}
_PLACES = {B.A: _B, B.B: _A, B.X: _Y, B.Y: _X}
_ZR, _ZL = 7, 7


def _masks(face):
    return tuple((button, 1 << (byte * 8 + bit)) for button, (byte, bit)
                 in {**_BUTTONS, **face}.items())


_MASKS = {"labels": _masks(_LABELS), "places": _masks(_PLACES)}


def encode_buttons(state, layout="labels"):
    bits = 0
    for button, mask in _MASKS[layout]:
        if state.buttons & button:
            bits |= mask
    if state.rtrigger > p.PRESSED or state.buttons & B.R2:
        bits |= 1 << _ZR
    if state.ltrigger > p.PRESSED or state.buttons & B.L2:
        bits |= 1 << 16 + _ZL
    return bits.to_bytes(3, "little")


# --- sticks and motion: scales, and the calibration that tells them to the console

_STICK_CENTER, _STICK_RANGE = 2048, 1536


def _pair(a, b):
    """Two 12-bit numbers in three bytes."""
    return bytes((a & 0xFF, a >> 8 | (b & 0xF) << 4, b >> 4))


def encode_stick(x, y):
    return _pair(*(max(0, min(4095, _STICK_CENTER + round(value * _STICK_RANGE / 32767)))
                   for value in (x, y)))


# The Deck's gyroscope has 16 steps per degree/s; with this usual coefficient the
# console expects 13371 / 936. The accelerometers have 16384 and 4096 steps per g.
_GYRO_COEFFICIENT = 13371
_GYRO_SCALE = _GYRO_COEFFICIENT / 936 / 16
_ACCEL_SCALE = 1 / 4


def _short(value):
    return max(-32768, min(32767, round(value)))


# How much finer the ranges are that a console may choose, by their number
_GYRO_RANGES, _ACCEL_RANGES = (8, 4, 2, 1), (1, 2, 4, 0.5)


def _axes(vector, scale):
    """Deck: x right, y away from the player, z up. Pro Controller: y, -x, z."""
    x, y, z = vector
    return struct.pack("<3h", _short(y * scale), _short(-x * scale), _short(z * scale))


class Orientation:
    """The turns of the gyroscope added up to a quaternion (x, y, z, w).

    Games ask for this instead of the speeds (IMU mode 2 and up): so nothing is lost
    when a report is.
    """

    def __init__(self):
        self.value = (0.0, 0.0, 0.0, 1.0)
        self._at = None  # the time of the last sample in us

    def turn(self, gyro, timestamp_us):
        before, self._at = self._at, timestamp_us
        if before is None or not 0 < timestamp_us - before < 100_000:
            return
        half = math.radians(1 / 16) * (timestamp_us - before) / 1e6 / 2
        x, y, z = gyro[1] * half, -gyro[0] * half, gyro[2] * half
        angle = math.sqrt(x * x + y * y + z * z)
        if not angle:
            return
        scale, w = math.sin(angle) / angle, math.cos(angle)
        x, y, z = x * scale, y * scale, z * scale
        a, b, c, d = self.value
        turned = (d * x + a * w + b * z - c * y, d * y - a * z + b * w + c * x,
                  d * z + a * y - b * x + c * w, d * w - a * x - b * y - c * z)
        length = math.sqrt(sum(v * v for v in turned))
        self.value = tuple(v / length for v in turned)

    def encode(self):
        """18 bytes: the largest part is left out, the others have 21 bits each. The
        report has room for two earlier samples, as differences; they are the same."""
        largest = max(range(4), key=lambda i: abs(self.value[i]))
        sign = -1 if self.value[largest] < 0 else 1
        bits, at = 2 | largest << 2, 4  # packed in the second of three ways
        for i in range(1, 4):
            part = round(self.value[(largest + i) & 3] * sign * (1 << 20))
            bits |= (part & 0x1FFFFF) << at
            at += 21
        at += 3 * 13 + 3 * 7
        bits |= ((self._at or 0) // 1250 & 0x7FF) << at | 3 << at + 11
        return bits.to_bytes(18, "little")


def _flash():
    """The parts of the controller's memory a console reads; the rest is empty."""
    center, reach = _pair(_STICK_CENTER, _STICK_CENTER), _pair(_STICK_RANGE, _STICK_RANGE)
    parameters = bytes.fromhex("0f30619630f3d41454411554c7799c333663")
    return {
        0x6012: b"\x03\xa0",  # a Pro Controller
        0x601B: b"\x01",      # that has colors
        0x6020: struct.pack("<12h", 0, 0, 0, *[16384] * 3, 0, 0, 0, *[_GYRO_COEFFICIENT] * 3),
        # Left: above the center, center, below it. Right: center, below, above.
        0x603D: reach + center + reach + center + reach + reach,
        0x6050: bytes.fromhex("1b1d20 ffffff 1a9fff 1a9fff"),  # body, buttons, grips
        0x6080: struct.pack("<3h", 0, 0, 4096) + parameters,
        0x6098: parameters,
    }


_FLASH = _flash()


def read_flash(address, size):
    out = bytearray(b"\xff" * size)
    for start, data in _FLASH.items():
        for i in range(max(start, address), min(start + len(data), address + size)):
            out[i - address] = data[i - start]
    return bytes(out)


# --- rumble

def _amplitude(code):
    """0 to 1 from the logarithmic code, 0 to 100."""
    if code >= 32:
        return min(1.0, 2 ** (code / 32) / 8.7)
    if code >= 16:
        return 2 ** (code / 16) / 17
    return code / 16 * 0.117


def decode_rumble(data):
    """(frequency in Hz, amplitude) of one side: the stronger of its two tones."""
    high = data[0] | (data[1] & 1) << 8
    low = data[2] & 0x7F
    tones = ((10 * 2 ** ((low + 0x40) / 32),
              _amplitude(max(0, data[3] - 0x40) * 2 + (data[2] >> 7))),
             (10 * 2 ** ((high / 4 + 0x60) / 32), _amplitude(data[1] >> 1)))
    return max(tones, key=lambda tone: tone[1])


class _Motor:
    """Plays one side's rumble as notes that join, starting at once."""

    def __init__(self):
        self.tone = (0, 0.0)
        self.peak = (0, 0.0)  # the strongest since the last note
        self.until = 0.0      # without news from the console
        self.due = 0.0

    def set(self, tone, now):
        self.tone, self.until = tone, now + _RUMBLE_TIMEOUT
        if tone[1] > self.peak[1]:
            self.peak = tone

    def note(self, now):
        """(frequency, length in ms, gain in dB) if it is time for one."""
        if now < self.due:
            return None
        tone = max(self.peak, self.tone if now < self.until else (0, 0.0), key=lambda t: t[1])
        self.peak = (0, 0.0)
        if tone[1] < 0.01:
            return None
        starts = now - self.due > 0.02
        self.due = now + (0.016 if starts else 0.04)  # a click must stay a click
        gain = max(-24, min(6, round(6 + 20 * math.log10(tone[1]))))
        return round(playable(tone[0])), 20 if starts else 48, gain


# --- the controller

_TRACE = 150  # lines in the log for one connection


class ProController(Emulated):
    def __init__(self, address, pad, battery, on_release=None, on_activity=None, show=None,
                 layout="labels", clock=time.monotonic):
        self.address = address  # six bytes, the Bluetooth address it claims
        self.layout = layout
        super().__init__(pad, battery, on_release, on_activity, show, clock)

    def _reset(self):
        super()._reset()
        self._motors = _Motor(), _Motor()
        self._motion = 0  # 1: accelerations and turning speeds, 2 to 5: the orientation
        self._ranges = 1, 1  # of the gyroscope and the accelerometers
        self._orientation = Orientation()
        self._samples = []  # (accel, gyro) since the last report
        self._last_motion = bytes(36)
        self._level = 0x80
        self._introduced = False  # the console knows what we are
        self._fast_at = None      # when to stop being slow; None: nobody has spoken yet
        self._usb = False
        self.released = False     # the console only charged and paired over the cable
        self._streaming = True
        self._due = 0.0
        self._traced = 0          # lines in the log about this connection
        self._states = 0          # reports with the state sent
        self._pressed = False     # one of them had a button
        self.player = 0

    def _trace(self, text, *arguments):
        """The conversation in its order: where it ends shows what a console dislikes."""
        if self._traced < _TRACE:
            self._traced += 1
            log.info("console: " + text, *arguments)

    # --- Deck -> console

    def process(self, state):
        self._watch(state)
        self._pad.set_imu_mode(p.IMU_ACCEL | p.IMU_GYRO if self._motion else 0)
        self._pad.set_settings(())
        with self._ready:
            self._state = state
            self._latched |= state.buttons
            if self._motion:
                self._samples = self._samples[-7:] + [(state.accel, state.gyro)]
                self._orientation.turn(state.gyro, state.timestamp_us)
            self._ready.notify()
        self._show(state)

    def tick(self):
        now = self._clock()
        if now >= self._battery_due:
            self._battery_due = now + _BATTERY_INTERVAL
            percent, charging, _ = self._battery()
            level = 8 if percent > 75 else 6 if percent > 50 else 4 if percent > 20 else 2
            self._level = level << 4 | (0x10 if charging else 0)
        notes = [motor.note(now) for motor in self._motors]
        if notes[0] and notes[0] == notes[1]:
            self._play(2, notes[0])
            return
        for side, note in enumerate(notes):
            if note:
                self._play(side, note)

    def _play(self, side, note):
        freq, length, gain = note
        self._pad.command(p.deck_note(freq, length, gain, side))

    def next_report(self, timeout, bluetooth=False):
        """The next (report ID, body): answers at once, the state at a steady pace."""
        size = BLUETOOTH_SIZE if bluetooth else USB_SIZE
        end = self._clock() + timeout
        with self._ready:
            while not self._queue:
                now = self._clock()
                if self._streaming and (bluetooth or self._usb) and now >= self._due:
                    self._due = max(self._due + self._pace(now), now)
                    self._states += 1
                    if self._states in (1, 100, 1000):
                        self._trace("%d reports sent", self._states)
                    return IN_STATE, (self._body(now) + self._motion_data()).ljust(size, b"\0")
                wait = (self._due if self._streaming and (bluetooth or self._usb) else end) - now
                if now >= end:
                    return None
                self._ready.wait(max(0.0005, min(wait, end - now)))
            kind, body = self._queue.popleft()
            if kind == IN_REPLY:
                body = self._body(self._clock()) + body
            return kind, body[:size].ljust(size, b"\0")

    def _pace(self, now):
        if self._usb or self.player:
            return INTERVAL
        if self._fast_at is None:
            return _FIRST
        return INTERVAL if now >= self._fast_at else _SLOW

    def _body(self, now):
        """The part every report starts with: time, battery, buttons and sticks."""
        timer = int(now * 200) & 0xFF
        if not self._introduced:
            return bytes((timer,)) + bytes(11)
        state = self._state or p.PadState()
        buttons, self._latched = self._latched, 0
        pressed = p.PadState(buttons=state.buttons | buttons, ltrigger=state.ltrigger,
                             rtrigger=state.rtrigger)
        encoded = encode_buttons(pressed, self.layout)
        if any(encoded) and not self._pressed:
            self._pressed = True
            self._trace("first button %s", encoded.hex(" "))
        return (bytes((timer, self._level | (1 if self._usb else 0))) + encoded
                + encode_stick(state.lx, state.ly) + encode_stick(state.rx, state.ry) + b"\x09")

    def _motion_data(self):
        """Three samples. All are the mean since the last report, so the angle a
        console adds up is right however it spreads them over time."""
        if not self._motion:
            return b""
        samples, self._samples = self._samples, []
        if samples:
            accel, gyro = ([sum(axis) / len(samples) for axis in zip(*vectors)]
                           for vectors in zip(*samples))
            finer_gyro, finer_accel = self._ranges
            force = _axes(accel, _ACCEL_SCALE * finer_accel)
            if self._motion == 1:
                self._last_motion = (force + _axes(gyro, _GYRO_SCALE * finer_gyro)) * 3
            else:
                turned = self._orientation.encode()
                self._last_motion = b"".join(force + turned[i:i + 6] for i in (0, 6, 12))
        return self._last_motion

    def _answer(self, kind, body):
        with self._ready:
            self._enqueue([(kind, body)])
            self._ready.notify()

    # --- console -> Deck

    def output(self, report_id, body):
        body = bytes(body)
        if report_id == OUT_USB and body:
            self._usb_command(body[0])
        elif report_id in (OUT_COMMAND, OUT_RUMBLE) and len(body) >= 9:
            now = self._clock()
            for motor, data in zip(self._motors, (body[1:5], body[5:9])):
                motor.set(decode_rumble(data), now)
            if report_id == OUT_COMMAND and len(body) >= 10:
                # Of the arguments only the first: when pairing, the console's address follows
                self._trace("subcommand %s", body[9:11].hex(" "))
                if self._fast_at is None:
                    self._fast_at = now + _SETUP_SECONDS
                    self._due = 0.0
                self._subcommand(body[9], body[10:].ljust(38, b"\0"))
        else:
            self._note(report_id, body[:1], body)

    def _usb_command(self, command):
        self._trace("80 %02x", command)
        if command == 1:
            self._answer(IN_USB, b"\x01\x00\x03" + self.address[::-1])
        elif command in (2, 3):
            self._answer(IN_USB, bytes((command,)))
        elif command in (4, 5):
            with self._ready:
                self.released = self._usb and command == 5
                self._usb = command == 4
                self._latched = 0  # what was pressed while nobody listened
                self._introduced = self._introduced or self._usb
                self._ready.notify()

    def _subcommand(self, command, args):
        acknowledge, data = 0x80, b""
        if command == 0x01:    # pairing over the cable: this one is paired already
            acknowledge, data = 0x81, b"\x03"
        elif command == 0x02:  # who are you: firmware 3.139, a Pro Controller, colors
            acknowledge = 0x82
            data = b"\x03\x8b\x03\x02" + self.address + b"\x01\x01"
            self._introduced = True
        elif command == 0x03:
            self._streaming = args[0] != 0x3F
        elif command == 0x04:  # for how long the triggers were held
            acknowledge, data = 0x83, bytes(14)
        elif command == 0x05:
            data = b"\x01"
        elif command == 0x10:
            address, size = struct.unpack_from("<IB", args)
            size = min(size, 0x1D)
            acknowledge = 0x90
            data = struct.pack("<IB", address, size) + read_flash(address, size)
        elif command in (0x11, 0x12):
            data = b"\x01"     # write protected
        elif command == 0x21:  # there is no camera and no NFC reader
            acknowledge, data = 0xA0, b"\x01\x00\xff\x00\x08\x00\x1b\x01".ljust(33, b"\0") + b"\xc8"
        elif command == 0x30:
            lights = args[0] & 0xF or args[0] >> 4
            self.player = bin(lights).count("1")
        elif command == 0x31:
            acknowledge, data = 0xB0, bytes(((1 << self.player) - 1,))
        elif command == 0x40:
            with self._ready:
                self._motion = min(args[0], 5)
                self._samples = []
                self._orientation = Orientation()
                self._ranges = 1, 1
        elif command == 0x41:
            self._ranges = _GYRO_RANGES[args[0] & 3], _ACCEL_RANGES[args[1] & 3]
        elif command == 0x43:
            acknowledge, data = 0xC0, args[:2] + bytes(min(args[1], 0x20))
        elif command == 0x50:
            acknowledge, data = 0xD0, struct.pack("<H", 1600)
        self._answer(IN_REPLY, bytes((acknowledge, command)) + data)
