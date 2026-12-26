"""The 2026 Steam Controller ("Triton") as a host sees it over HID.

Transport independent: report descriptors, state/battery encoding, the feature
report command channel and decoding of haptic output reports.

Layouts follow SDL's controller_structs.h / SDL_hidapi_steam_triton.c (zlib)
and Linux's hid-steam.c.
"""

import struct
import threading
import time
from dataclasses import dataclass

VENDOR_ID = 0x28DE
PRODUCT_ID_USB = 0x1302
PRODUCT_ID_BLE = 0x1303
MANUFACTURER = "Valve Software"
PRODUCT_NAME = "Steam Controller"

# Input reports
REPORT_MOUSE = 0x40
REPORT_KEYBOARD = 0x41
REPORT_STATE = 0x42
REPORT_BATTERY = 0x43
REPORT_HAPTIC_STATUS = 0x44
REPORT_STATE_BLE = 0x45
# Output reports
OUT_RUMBLE = 0x80
OUT_PULSE = 0x81
OUT_COMMAND = 0x82
OUT_TONE = 0x83
OUT_SWEEP = 0x84
OUT_SCRIPT = 0x85
OUT_STREAM_CONFIG = 0x86
OUT_STREAM_DATA = 0x87
OUT_STREAM_STEREO = 0x88
OUT_STREAM_PART = 0x89
# Feature reports
FEATURE_CONTROLLER = 0x01
FEATURE_DONGLE = 0x02
FEATURE_SIZE = 63
BLE_FEATURE_SIZE = 64  # one byte longer than on the other links

# Feature commands
CMD_CLEAR_MAPPINGS = 0x81
CMD_GET_ATTRIBUTES = 0x83
CMD_DEFAULT_MAPPINGS = 0x85
CMD_SET_SETTINGS = 0x87
CMD_CLEAR_SETTINGS = 0x88
CMD_GET_SETTINGS = 0x89
CMD_GET_SETTINGS_MAX = 0x8B
CMD_GET_SETTINGS_DEFAULT = 0x8C
CMD_LOAD_DEFAULTS = 0x8E
CMD_HAPTIC_PULSE = 0x8F
CMD_TURN_OFF = 0x9F
CMD_GET_STRING = 0xAE
CMD_GET_WIRELESS_STATE = 0xB4
CMD_PLAY_AUDIO = 0xB6
CMD_SET_AUDIO_MAPPING = 0xC1
CMD_HAPTIC = 0xEA
CMD_RUMBLE = 0xEB

SETTING_LIZARD_MODE = 9
SETTING_IMU_MODE = 48
SETTING_WATCHDOG = 71
# Settings the Deck's own controller has as well: how hard a trackpad has to be
# pressed for the click it makes by itself, and the strength of its haptics.
PASSED_SETTINGS = (52, 53, 70, 76, 79)
IMU_QUATERNION, IMU_ACCEL, IMU_GYRO = 0x04, 0x08, 0x10

# Without a refresh of "lizard mode off" the controller falls back to being a
# mouse and keyboard, so it stays usable when Steam exits or crashes.
WATCHDOG_SECONDS = 10.0

# Steam offers firmware updates to controllers with board revision >= 68 whose
# build time differs from the one it ships. This one cannot be flashed, so it
# reports an older board revision.
FIRMWARE_BUILD_TIME = 0x6AE90BC5
BOOTLOADER_BUILD_TIME = 0x68D2F92E
BOARD_REVISION = 67
FIRMWARE_HASH = "7054257d2da7"


PRESSED = 8000  # of 32767: where an analog trigger counts as pressed


class Buttons:
    A = 1 << 0
    B = 1 << 1
    X = 1 << 2
    Y = 1 << 3
    QAM = 1 << 4
    R3 = 1 << 5
    MENU = 1 << 6  # right of the screen, "start"
    R4 = 1 << 7
    R5 = 1 << 8
    R1 = 1 << 9
    DOWN = 1 << 10
    RIGHT = 1 << 11
    LEFT = 1 << 12
    UP = 1 << 13
    VIEW = 1 << 14  # left of the screen, "select"
    L3 = 1 << 15
    STEAM = 1 << 16
    L4 = 1 << 17
    L5 = 1 << 18
    L1 = 1 << 19
    RSTICK_TOUCH = 1 << 20
    RPAD_TOUCH = 1 << 21
    RPAD_CLICK = 1 << 22
    R2 = 1 << 23
    LSTICK_TOUCH = 1 << 24
    LPAD_TOUCH = 1 << 25
    LPAD_CLICK = 1 << 26
    L2 = 1 << 27
    RGRIP_TOUCH = 1 << 28
    LGRIP_TOUCH = 1 << 29


@dataclass
class PadState:
    """One controller sample, in the units both controllers share (+y is up)."""

    buttons: int = 0
    ltrigger: int = 0
    rtrigger: int = 0
    lx: int = 0
    ly: int = 0
    rx: int = 0
    ry: int = 0
    lpad_x: int = 0
    lpad_y: int = 0
    lpad_pressure: int = 0
    rpad_x: int = 0
    rpad_y: int = 0
    rpad_pressure: int = 0
    accel: tuple = (0, 0, 0)
    gyro: tuple = (0, 0, 0)
    quat: tuple = (0, 0, 0, 0)
    timestamp_us: int = 0


# --- Report descriptors -----------------------------------------------------

_MOUSE_AND_KEYBOARD = bytes.fromhex(
    "05010902a10185400901a100050919012902150025017501950281027506950181010501"
    "093009311581257f750895028106950109388106050c0a380295018106c0c0"
    "05010906a1018541050719e029e71500250175019508810281011900296515002565"
    "750895068100c0"
)
_USB_INPUTS = ((0x42, 53), (0x44, 5), (0x79, 1), (0x43, 14), (0x7B, 12), (0x45, 45))
_BLE_INPUTS = ((0x42, 53), (0x43, 14), (0x44, 5), (0x45, 45))
_OUTPUTS = (
    (0x80, 9), (0x81, 7), (0x82, 3), (0x83, 9), (0x84, 8),
    (0x85, 3), (0x86, 3), (0x87, 63), (0x89, 63), (0x88, 63),
)


def _vendor_report(report_id, size, item):
    return bytes(
        (0x85, report_id, 0x15, 0, 0x26, 0xFF, 0, 0x75, 8, 0x95, size, 0x09, report_id, item, 2)
    )


def _descriptor(inputs, features, feature_size=FEATURE_SIZE):
    out = bytearray(_MOUSE_AND_KEYBOARD)
    out += bytes.fromhex("0600ff0901a101")
    for report_id, size in inputs:
        out += _vendor_report(report_id, size, 0x81)
    for report_id, size in _OUTPUTS:
        out += _vendor_report(report_id, size, 0x91)
    for report_id in features:
        out += bytes((0x85, report_id, 0x95, feature_size, 0x09, 1, 0xB1, 2))
    out.append(0xC0)
    return bytes(out)


USB_REPORT_DESCRIPTOR = _descriptor(_USB_INPUTS, (FEATURE_CONTROLLER, FEATURE_DONGLE))
# Over Bluetooth every declared report needs its own GATT characteristic.
BLE_REPORT_MAP = _descriptor(_BLE_INPUTS, (FEATURE_CONTROLLER,), BLE_FEATURE_SIZE)
BLE_INPUT_REPORTS = ((REPORT_MOUSE, 5), (REPORT_KEYBOARD, 8)) + _BLE_INPUTS
BLE_OUTPUT_REPORTS = _OUTPUTS


# --- Input encoding ---------------------------------------------------------

_STATE = struct.Struct("<BI2H4h2hH2hHI3h3h")
_QUAT = struct.Struct("<4h")


def encode_state(state, sequence, quaternion):
    """Body of the state report, without the report ID.

    53 bytes with the orientation (0x42, USB) or 45 without it (0x45, BLE).
    """
    body = _STATE.pack(
        sequence & 0xFF, state.buttons, state.ltrigger, state.rtrigger,
        state.lx, state.ly, state.rx, state.ry,
        state.lpad_x, state.lpad_y, state.lpad_pressure,
        state.rpad_x, state.rpad_y, state.rpad_pressure,
        state.timestamp_us & 0xFFFFFFFF, *state.accel, *state.gyro,
    )
    return body + _QUAT.pack(*state.quat) if quaternion else body


def encode_battery(percent, charging, millivolts=0):
    percent = max(0, min(100, percent))
    charge_state = 1 if not charging else 4 if percent >= 100 else 2
    return struct.pack("<BB6H", charge_state, percent, min(millivolts, 0xFFFF),
                       min(millivolts, 0xFFFF), 5000 if charging else 0, 0, 0, 0)


# --- Haptics ----------------------------------------------------------------

@dataclass(frozen=True)
class Rumble:
    left: int
    right: int
    gains: tuple = (0, 0)  # dB


@dataclass(frozen=True)
class DeckHaptic:
    """A ready-made feature command for the Deck's own controller."""

    command: bytes


@dataclass(frozen=True)
class Tune:
    """One of the tunes in a controller's memory, on the Deck's trackpad 0, 1 or both (2)."""

    number: int
    pad: int = 2
    gain: int = 0
    finding: bool = False


@dataclass(frozen=True)
class TurnOff:
    """The host switches the controller off."""


# The Deck has two trackpad actuators; the controller also has two grip motors.
_PULSE_PAD = {0: 0, 1: 1, 2: 2, 3: 1, 4: 0, 5: 2}  # legacy order: 0 is right
_HAPTIC_PAD = {0: 0, 1: 1, 2: 2, 3: 0, 4: 1, 5: 2, 6: 2, 7: 1}
_DECK_TONE, _DECK_SCRIPT, _DECK_SWEEP = 3, 6, 7


def _clamp(value, low, high):
    return low if value < low else high if value > high else value


def deck_pulse(pad, on_us, off_us, count):
    return struct.pack("<BBBHHHB", CMD_HAPTIC_PULSE, 8, pad, on_us, off_us, count, 0)


def deck_rumble(left, right, gains=(0, 0)):
    # Without gains from the host, the ones Linux uses for the Deck
    gains = [_clamp(gain, -24, 6) for gain in gains] if any(gains) else (2, 0)
    return struct.pack("<BBBHHHbb", CMD_RUMBLE, 9, 0, 0, left, right, *gains)


def deck_haptic(pad, kind, intensity=0, gain=0, freq=0, duration=0, lfo_freq=0,
                lfo_depth=0, script=0, sweep=(0, 0)):
    return struct.pack(
        "<BBBBBbHhHHBBBHH", CMD_HAPTIC, 19, pad, kind, intensity,
        _clamp(gain, -24, 6), freq, min(duration, 32767), 0, lfo_freq,
        lfo_depth, 0, script, *sweep,
    )


def deck_note(freq, duration, gain=6, pad=2):
    return deck_haptic(pad, _DECK_TONE, gain=gain, freq=freq, duration=duration)


def _notes(length, step, *notes):
    """Notes of the same length, one every step ms: (frequency, gain) pairs."""
    return tuple((i * step, freq, length, gain) for i, (freq, gain) in enumerate(notes))


def _shift(start, notes):
    return tuple((start + at, *rest) for at, *rest in notes)


_HUM = ((0, 65, 200, -3),)
_RING = tuple([(699, -3), (588, 0)] * 3)
_CALL = _HUM + _shift(30, _notes(80, 61, *_RING)) + ((396, 65, 200, -3),) \
    + _shift(516, _notes(80, 61, *_RING)) + ((882, 65, 200, -3),)

# The tunes of the controller's firmware by number: (start in ms, frequency in Hz,
# length in ms, gain in dB) or, for a sweep, (start, (from Hz, to Hz), length, gain).
# The Deck's firmware has other ones. They were read from the controller's firmware
# by the SC26re project.
TUNES = {
    1: ((30, 588, 80, 0), (111, 699, 80, -3), (192, 882, 80, -3)),
    2: ((30, 588, 80, 0), (111, 699, 80, -3), (192, 882, 80, -3), (273, 1176, 160, -22)),
    3: _notes(80, 120, *[(900, 0), (985, 0)] * 2),
    4: _notes(80, 120, *[(985, 0), (900, 0)] * 2),
    5: _notes(80, 81, (882, -3), (699, -3), (588, 0)),
    6: _notes(80, 81, (588, 0), (882, -3)),
    7: _notes(80, 81, (882, -3), (588, 0)),
    8: _notes(75, 150, (588, 0), (785, 0), (882, 0), (935, 0)),
    9: _notes(75, 150, (588, 0), (935, 0), (882, 0), (785, 0)),
    10: _notes(300, 300, *[((400, 1000), 0)] * 3),
    11: ((0, (935, 588), 250, -6), (250, 50, 500, 0)),
    # The telephone that finds a controller. It rings three times here, not once.
    12: _CALL + _shift(1500, _CALL) + _shift(3000, _CALL),
    13: _HUM + ((30, 440, 1600, -3), (1830, 440, 1600, -3)),
    14: _HUM + _shift(30, _notes(70, 70, *[(620, -6), (500, -6)] * 7, (620, -6))),
    15: _HUM + _shift(70, _notes(70, 70, *[(1000, -8), (1200, -8)] * 5, (1000, -8))),
    # A recorded scream in the real one, for a controller that falls
    16: ((0, (900, 1600), 200, 0), (200, (1600, 500), 700, 0)),
}
TUNE_FIND = 12
_AUDIO_IDENTIFY = 4  # the slot, see SET_AUDIO_MAPPING
_TUNE_GAIN = 6  # the Deck's motors are quieter than those in the grips


def tune_commands(tune):
    """(start in ms, command for the Deck) of each note."""
    out = []
    for start, freq, length, gain in TUNES.get(tune.number, ()):
        gain += tune.gain + _TUNE_GAIN
        if isinstance(freq, tuple):
            command = deck_haptic(tune.pad, _DECK_SWEEP, gain=gain, duration=length, sweep=freq)
        else:
            command = deck_note(freq, length, gain, tune.pad)
        out.append((start, command))
    return out


def _click_intensity(gain):
    return 1 if gain <= -8 else 2 if gain <= -5 else 3 if gain <= 0 else 4


def decode_output(report_id, body):
    """Translate a haptic output report; None if there is nothing to do."""
    try:
        if report_id == OUT_RUMBLE:
            _, _, left, left_gain, right, right_gain = struct.unpack_from("<BHHbHb", body)
            return Rumble(left, right, (left_gain, right_gain))
        if report_id == OUT_PULSE:
            side, on_us, off_us, count = struct.unpack_from("<BHHH", body)
            return DeckHaptic(deck_pulse(_PULSE_PAD.get(side, 2), on_us, off_us, count))
        if report_id == OUT_COMMAND:
            side, command, gain = struct.unpack_from("<BBb", body)
            return DeckHaptic(deck_haptic(_HAPTIC_PAD.get(side, 2), min(command, 2),
                                          intensity=_click_intensity(gain)))
        if report_id == OUT_TONE:
            side, gain, freq, duration, lfo, depth = struct.unpack_from("<BbHHHB", body)
            return DeckHaptic(deck_haptic(_HAPTIC_PAD.get(side, 2), _DECK_TONE, gain=gain,
                                          freq=freq, duration=duration,
                                          lfo_freq=lfo, lfo_depth=depth))
        if report_id == OUT_SWEEP:
            side, gain, duration, start, end = struct.unpack_from("<BbHHH", body)
            return DeckHaptic(deck_haptic(_HAPTIC_PAD.get(side, 2), _DECK_SWEEP, gain=gain,
                                          duration=duration, sweep=(start, end)))
        if report_id == OUT_SCRIPT:
            side, script, gain = struct.unpack_from("<BBb", body)
            if script in TUNES:
                return Tune(script, _HAPTIC_PAD.get(side, 2), gain, script == TUNE_FIND)
            return DeckHaptic(deck_haptic(_HAPTIC_PAD.get(side, 2), _DECK_SCRIPT,
                                          gain=gain, script=script))
    except (struct.error, IndexError):
        pass
    return None


# --- Feature command channel ------------------------------------------------

# Defaults a real controller reports, for the settings hosts look at.
SETTING_DEFAULTS = {
    9: 1, 27: -10, 44: 50, 45: 50, 48: 0, 50: 900, 52: 40, 53: 40,
    64: 4, 68: 90, 70: 1, 71: 1, 76: -3, 79: 2,
}


class CommandChannel:
    """Feature report 1: the host writes a command, then reads its answer."""

    def __init__(self, unit_serial, board_serial, clock=time.monotonic):
        self.unit_serial = unit_serial
        self.board_serial = board_serial
        self._clock = clock
        self._lock = threading.Lock()
        self._answer = bytes(FEATURE_SIZE)
        self._tunes = b""  # the tune of each slot for CMD_PLAY_AUDIO
        self.reset()

    def reset(self):
        self._settings = dict(SETTING_DEFAULTS)
        self.passed = ()  # PASSED_SETTINGS that the host has changed
        self._mappings = True
        self._refreshed = self._clock()

    @property
    def lizard(self):
        """Whether the controller currently acts as a mouse and keyboard."""
        with self._lock:
            off = not self._settings[SETTING_LIZARD_MODE] or not self._mappings
            if (off and self._settings[SETTING_WATCHDOG]
                    and self._clock() - self._refreshed > WATCHDOG_SECONDS):
                imu_mode = self._settings[SETTING_IMU_MODE]
                self.reset()
                # A game reading motion must not lose it to the watchdog.
                self._settings[SETTING_IMU_MODE] = imu_mode
                off = False
            return not off

    @property
    def imu_mode(self):
        return self._settings[SETTING_IMU_MODE] & 0xFFFF

    def write(self, body):
        """Handle a command (report ID stripped). Returns a haptic effect or None."""
        if len(body) > 1 and body[0] == FEATURE_CONTROLLER:
            body = body[1:]  # some hosts repeat the report ID over Bluetooth
        if not body:
            return None
        body = bytes(body[:FEATURE_SIZE]).ljust(FEATURE_SIZE, b"\0")
        command, args = body[0], body[2:2 + min(body[1], FEATURE_SIZE - 2)]
        with self._lock:
            effect = self._execute(command, args)
            self._answer = self._respond(command, args, body)
        return effect

    def read(self):
        with self._lock:
            return self._answer

    def _execute(self, command, args):
        if command == CMD_SET_SETTINGS:
            for i in range(0, len(args) - 2, 3):
                setting, value = struct.unpack_from("<Bh", args, i)
                self._settings[setting] = value
                if setting == SETTING_LIZARD_MODE:
                    self._mappings = bool(value)
            self.passed = tuple(
                (setting, self._settings[setting]) for setting in PASSED_SETTINGS
                if self._settings[setting] != SETTING_DEFAULTS[setting])
            self._refreshed = self._clock()
        elif command == CMD_CLEAR_MAPPINGS:
            self._mappings = False
            self._refreshed = self._clock()
        elif command == CMD_DEFAULT_MAPPINGS:
            self._mappings = True
        elif command in (CMD_LOAD_DEFAULTS, CMD_CLEAR_SETTINGS):
            self.reset()
        elif command == CMD_HAPTIC_PULSE and len(args) >= 7:
            pad, on_us, off_us, count = struct.unpack_from("<BHHH", args)
            return DeckHaptic(deck_pulse(min(pad, 2), on_us, off_us, count))
        elif command == CMD_RUMBLE and len(args) >= 7:
            _, _, left, right = struct.unpack_from("<BHHH", args)
            return Rumble(left, right)
        elif command == CMD_SET_AUDIO_MAPPING:
            self._tunes = args
        elif command == CMD_PLAY_AUDIO and args:
            slot = args[0]
            number = self._tunes[slot] if slot < len(self._tunes) else 0
            if number in TUNES or slot == _AUDIO_IDENTIFY:
                return Tune(number, finding=slot == _AUDIO_IDENTIFY)
        elif command == CMD_TURN_OFF:
            return TurnOff()
        # Everything else, firmware updates and calibration included, is only
        # acknowledged: nothing a host writes may alter the Deck's controller.
        return None

    def _respond(self, command, args, request):
        if command == CMD_GET_ATTRIBUTES:
            data = b"".join(struct.pack("<BI", tag, value) for tag, value in (
                (1, PRODUCT_ID_USB), (2, 0), (10, BOOTLOADER_BUILD_TIME),
                (4, FIRMWARE_BUILD_TIME), (9, BOARD_REVISION)))
        elif command == CMD_GET_STRING:
            index = args[0] if args else 1
            text = {0: self.board_serial, 1: self.unit_serial, 3: FIRMWARE_HASH}.get(index)
            if text is None:
                index, text = 0xFF, ""
            data = bytes((index,)) + text.encode("ascii")[:19].ljust(19, b"\0")
        elif command == CMD_GET_WIRELESS_STATE:
            data = b"\x01"
        elif command in (CMD_GET_SETTINGS, CMD_GET_SETTINGS_DEFAULT):
            source = self._settings if command == CMD_GET_SETTINGS else SETTING_DEFAULTS
            data = b"".join(struct.pack("<Bh", args[i], source.get(args[i], 0))
                            for i in range(0, len(args), 3))[:60]
        elif command == CMD_GET_SETTINGS_MAX:
            data = b"".join(struct.pack("<Bh", args[i], 32767)
                            for i in range(0, len(args), 3))[:60]
        else:
            return request  # plain writes read back as written
        return (bytes((command, len(data))) + data).ljust(FEATURE_SIZE, b"\0")
