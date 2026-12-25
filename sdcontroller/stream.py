"""Audio for the haptic motors, played as notes.

A real controller plays the samples. The Deck's motors only take commands, so
every 40 ms the loudest frequency of each side becomes one note as loud as the
sound was.
"""

import math
import struct
import threading

from . import protocol as p

_WINDOW = 0.04
_NOTE_MS = 48      # a little longer than the window, so that notes join
_RATE = 2000       # enough for the notes the motors can play
_LOW, _HIGH, _FULL = 0.08, 0.14, 0.25  # seconds of sound waiting to be played
_GIVE_UP = 0.3     # without samples for so long the stream is over
_QUIET = -24       # dB, the weakest note
_LOWEST = 110      # Hz; the Deck's motors hardly move below it, 160 is their best

_STOP, _CONFIGURE = 1, 2
_OVERRUN, _STOPPED, _NEEDS_MORE, _HAS_ENOUGH, _INVALID, _ACCEPTED, _RUNNING = (
    1 << bit for bit in range(7))

# Target of a report -> its actuators. The motors in the grips are 0 and 1, the
# trackpads 3 and 4; both pairs are the Deck's left and right trackpad.
_TARGETS = {0: (0,), 1: (1,), 2: (0, 1), 3: (3,), 4: (4,), 5: (3, 4), 0x80: (0, 1)}


def _ulaw(code):
    code = ~code & 0xFF
    value = (((code & 15) << 3) + 132 << (code >> 4 & 7)) - 132
    return -value if code & 0x80 else value


_ULAW = tuple(_ulaw(code) for code in range(256))


def decode(data, coding):
    """Samples as 16-bit numbers. coding: 0 16-bit, 1 8-bit, 2 u-law."""
    if coding == 0:
        return struct.unpack(f"<{len(data) // 2}h", data[:len(data) // 2 * 2])
    if coding == 1:
        return [value << 8 for value in struct.unpack(f"{len(data)}b", data)]
    return [_ULAW[code] for code in data]


def _frequencies():
    out, freq = [], 40.0
    while freq < 950:
        out.append((round(freq), 2 * math.cos(2 * math.pi * freq / _RATE)))
        freq *= 1.08
    return tuple(out)


_FREQUENCIES = _frequencies()
_SIZE = round(_RATE * _WINDOW)
_HANN = tuple(0.5 - 0.5 * math.cos(2 * math.pi * (i + 0.5) / _SIZE) for i in range(_SIZE))


def note(samples):
    """(frequency in Hz, loudness in dB) of one window, or None if it is silent."""
    mean = sum(samples) / len(samples)
    power = sum((value - mean) ** 2 for value in samples) / len(samples)
    # A full-scale sine is the loudest note, 6 dB
    level = 6 + 10 * math.log10(max(power * 2, 1e-9) / 32767 ** 2)
    if level < _QUIET:
        return None
    windowed = [(value - mean) * weight for value, weight in zip(samples, _HANN)]
    best, found = -1.0, 0
    for freq, factor in _FREQUENCIES:  # Goertzel's algorithm
        a = b = 0.0
        for value in windowed:
            a, b = value + factor * a - b, a
        strength = a * a + b * b - factor * a * b
        if strength > best:
            best, found = strength, freq
    return found, min(6, round(level))


def playable(freq):
    """A frequency that can be felt: a low one is raised by octaves."""
    while freq < _LOWEST:
        freq *= 2
    return freq


class _Actuator:
    def __init__(self, rate, coding, now):
        self.rate, self.coding = rate, coding
        self.samples = []  # at _RATE
        self.rest = []     # not enough for one sample at _RATE yet
        self.due = None    # when the next window is played; None until there is one
        self.fed_at = now
        self.hungry = True

    def feed(self, data, now):
        values = decode(data, self.coding)
        self.fed_at = now
        if self.rate > _RATE:
            step = self.rate // _RATE
            values = self.rest + list(values)
            whole = len(values) // step * step
            self.rest = values[whole:]
            values = [sum(values[i:i + step]) / step for i in range(0, whole, step)]
        elif self.rate < _RATE:
            values = [value for value in values for _ in range(_RATE // self.rate)]
        self.samples.extend(values)

    @property
    def waiting(self):
        return len(self.samples) / _RATE


class Streams:
    """command: sends one to the Deck. status: tells the host (actuator, flags)."""

    def __init__(self, command, status):
        self._command, self._status = command, status
        self._lock = threading.Lock()
        self._actuators = {}
        self._next = None  # the other side's note

    def reset(self):
        with self._lock:
            self._actuators = {}
            self._next = None

    def output(self, report_id, body, now):
        """A report 0x86 to 0x89, without its ID."""
        if report_id == p.OUT_STREAM_CONFIG:
            if len(body) >= 3:
                self._configure(body[0], body[1], body[2], now)
            return
        if report_id == p.OUT_STREAM_STEREO:
            size = min(body[0], 31) if body else 0
            parts = ((0, body[1:1 + size]), (1, body[32:32 + size]))
        else:
            size = None
            if report_id == p.OUT_STREAM_PART:
                size, body = (body[0], body[1:]) if body else (0, b"")
            data = body[1:] if size is None else body[1:1 + size]
            parts = [(number, data) for number in _TARGETS.get(body[0], ())] if body else ()
        for number, data in parts:
            self._feed(number, bytes(data), now, report_id == p.OUT_STREAM_STEREO)

    def _configure(self, operation, target, kind, now):
        numbers = _TARGETS.get(target, ())
        if operation == _STOP:
            with self._lock:
                for number in numbers:
                    self._actuators.pop(number, None)
            return
        if operation != _CONFIGURE:
            return
        rate, coding = 8000 >> (kind & 3), kind >> 2
        for number in numbers:
            with self._lock:
                old = self._actuators.get(number)
                if coding > 2 or rate == 8000 and number > 1:
                    flag = _INVALID
                elif old and now - old.fed_at < _GIVE_UP:
                    flag = _RUNNING
                else:
                    self._actuators[number] = _Actuator(rate, coding, now)
                    flag = _ACCEPTED | _NEEDS_MORE
            self._status(number, flag)

    def _feed(self, number, data, now, stereo=False):
        with self._lock:
            actuator = self._actuators.get(number)
            if actuator is None and stereo:
                # Some programs start one motor and then feed both
                other = self._actuators.get(1 - number)
                if other:
                    actuator = _Actuator(other.rate, other.coding, now)
                    self._actuators[number] = actuator
            if actuator is None:
                return
            actuator.feed(data, now)
            flag = 0
            if actuator.waiting > _FULL:  # keep up with the host
                del actuator.samples[:-round(_LOW * _RATE)]
                flag = _OVERRUN
            elif actuator.hungry and actuator.waiting > _HIGH:
                actuator.hungry = False
                flag = _HAS_ENOUGH
        if flag:
            self._status(number, flag)

    def tick(self, now):
        """Play what is due. Cheap while there is no stream.

        A command takes the Deck 2 ms, so only one is sent at a time: two would
        hold up the controls.
        """
        waiting, self._next = self._next, None
        if waiting:
            self._command(waiting)
            return
        if not self._actuators:
            return
        flags, windows = [], {}
        with self._lock:
            for number, actuator in list(self._actuators.items()):
                if actuator.due is not None and now < actuator.due:
                    continue
                if len(actuator.samples) >= _SIZE:
                    windows.setdefault(number % 3, []).append(actuator.samples[:_SIZE])
                    del actuator.samples[:_SIZE]
                    late = actuator.due is None or now - actuator.due > _WINDOW
                    actuator.due = (now if late else actuator.due) + _WINDOW
                elif now - actuator.fed_at > _GIVE_UP:
                    if actuator.due is not None:
                        flags.append((number, _STOPPED))
                        actuator.due = None
                    actuator.samples.clear()
                if not actuator.hungry and actuator.waiting < _LOW:
                    actuator.hungry = True
                    flags.append((number, _NEEDS_MORE))
        for flag in flags:
            self._status(*flag)
        # Both motors of a side share one trackpad: the louder one is played.
        notes = {}
        for pad, sides in windows.items():
            found = [n for n in map(note, sides) if n]
            if found:
                notes[pad] = max(found, key=lambda n: n[1])
        if len(notes) == 2 and notes[0] == notes[1]:
            notes = {2: notes[0]}
        commands = [p.deck_note(playable(freq), _NOTE_MS, level, pad)
                    for pad, (freq, level) in notes.items()]
        if commands:
            self._next = commands[1] if len(commands) == 2 else None
            self._command(commands[0])
