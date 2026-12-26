import struct
import unittest
from unittest import mock

from sdcontroller import protocol as p, usb
from sdcontroller.core import Controller
from tests.fakes import FakePad


class Descriptors(unittest.TestCase):
    def test_functionfs_blob(self):
        data = usb.function_descriptors()
        magic, length, flags, fs, hs = struct.unpack_from("<5I", data)
        self.assertEqual((magic, length, flags, fs, hs), (3, len(data), 3, 4, 4))
        types, i = [], 20
        while i < len(data):
            types.append(data[i + 1])
            i += data[i]
        self.assertEqual((types, i), ([4, 0x21, 5, 5] * 2, len(data)))

    def test_interface_matches_a_real_controller(self):
        real = bytes.fromhex("0904000002030000000921110100012274010705810340000107050103400001")
        self.assertEqual(usb.function_descriptors()[20:52], real)


class ControlRequests(unittest.TestCase):
    def setUp(self):
        self.controller = Controller("FXA1", "M1", FakePad(), lambda: (1, False, 0))
        self.t = usb.UsbTransport(self.controller, usb.steam("FXA1"))
        self.t._ep0 = 0
        self.written, self.read = [], []
        for name in ("read", "write"):
            patch = mock.patch.object(usb.os, name, getattr(self, "_" + name))
            patch.start()
            self.addCleanup(patch.stop)

    def _read(self, _, size):
        self.read.append(size)
        return self.data[:size] if size else b""

    def _write(self, _, data):
        self.written.append(data)

    def setup_packet(self, *fields):
        self.t._event(usb._SETUP, struct.pack("<BBHHH", *fields))

    def test_report_descriptor(self):
        self.setup_packet(0x81, 6, 0x2200, 0, 0x174)
        self.assertEqual(self.written, [p.USB_REPORT_DESCRIPTOR])

    def test_feature_exchange(self):
        self.data = (b"\x01\xae\x15\x01").ljust(64, b"\0")
        self.setup_packet(0x21, 9, 0x0301, 0, 64)
        self.setup_packet(0xA1, 1, 0x0301, 0, 64)
        self.assertEqual(len(self.written[0]), 64)
        self.assertEqual(self.written[0][:8], b"\x01\xae\x14\x01FXA1")

    def test_unknown_requests_stall(self):
        self.setup_packet(0xA1, 0x55, 0, 0, 8)
        self.assertEqual((self.read, self.written), ([0], []))
        self.setup_packet(0x21, 0x55, 0, 0, 8)
        self.assertEqual(self.written, [b""])
