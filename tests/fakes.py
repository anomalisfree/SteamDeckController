import struct
import threading


class FakePad:
    """Stands in for DeckPad; samples are pushed by the test."""

    def __init__(self):
        self.commands, self.imu, self.settings, self.opened, self.closed = [], None, (), 0, 0
        self.sample = None
        self._gate = threading.Event()

    def open(self):
        self.opened += 1

    def close(self):
        self.closed += 1

    def read(self, timeout_ms=100):
        self._gate.wait(0.004)
        return self.sample

    def command(self, command):
        self.commands.append(bytes(command))

    def set_imu_mode(self, mode):
        self.imu = mode

    def set_settings(self, settings):
        self.settings = settings


def deck_report(bits=(), **values):
    data = bytearray(64)
    data[0:4] = b"\x01\x00\x09\x3c"
    for byte, bit in bits:
        data[byte] |= 1 << bit
    for offset, value in values.items():
        struct.pack_into("<h", data, int(offset[1:]), value)
    return bytes(data)
