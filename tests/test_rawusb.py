import socket
import struct
import sys
import threading
import unittest
from unittest import mock

from sdcontroller import gamepads, rawusb
from sdcontroller.protocol import PadState
from tests.fakes import FakePad


class Port:
    """The kernel's side of the raw gadget calls."""

    def __init__(self):
        self.events, self.calls, self.answers, self.inputs = [], [], [], []
        self.output = [bytes.fromhex("0008004080000000")]
        self.written = threading.Event()

    def __call__(self, fd, call, argument):
        self.calls.append(call)
        if call == rawusb.EVENT_FETCH:
            kind, data = self.events.pop(0)
            argument[:] = struct.pack("<II", kind, len(data)) + data.ljust(8, b"\0")
        elif call == rawusb.EP0_WRITE:
            self.answers.append(bytes(argument[8:]))
            return len(argument) - 8
        elif call == rawusb.EP_ENABLE:
            return {0x81: 1, 0x01: 0}[argument[2]]
        elif call == rawusb.EP_WRITE:
            self.inputs.append((argument[0], bytes(argument[8:])))
            self.written.set()
            return len(argument) - 8
        elif call == rawusb.EP_READ:
            if not self.output:
                threading.Event().wait()
            data = self.output.pop()
            argument[8:8 + len(data)] = data
            return len(data)
        return 0

    def setup(self, *fields):
        self.events.append((2, struct.pack("<BBHHH", *fields)))


class DeviceTest(unittest.TestCase):
    def setUp(self):
        self.port = Port()
        self.link, other = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.link.settimeout(3)
        self.device = rawusb.Device(3, other, gamepads.XBOX_USB, self.port, sys.exit)
        self.addCleanup(self.link.close)

    def ask(self, *fields):
        self.port.setup(*fields)
        self.assertTrue(self.device.step())

    def test_descriptors(self):
        device, config = gamepads.XBOX_USB.device, gamepads.XBOX_USB.config
        self.assertEqual((device[0], len(device)), (18, 18))
        self.assertEqual(struct.unpack_from("<H", config, 2)[0], len(config))
        types, i = [], 0
        while i < len(config):
            types.append(config[i + 1])
            i += config[i]
        self.assertEqual((types, i), ([2, 4, 0x21, 5, 5], len(config)))
        self.ask(0x80, 6, 0x0100, 0, 64)
        self.ask(0x80, 6, 0x0200, 0, 9)
        self.ask(0x80, 6, 0x0302, 0x409, 255)
        self.ask(0xC1, 1, 0x0100, 0, 20)
        self.assertEqual(self.port.answers[:2], [device, config[:9]])
        self.assertEqual(self.port.answers[2][2:].decode("utf-16-le"), "Controller")
        self.assertEqual(len(self.port.answers[3]), 20)
        self.ask(0x80, 6, 0x03EE, 0, 18)  # Microsoft's own string
        self.ask(0x80, 6, 0x0600, 0, 10)
        self.assertEqual(self.port.calls[-1], rawusb.EP0_STALL)
        self.assertEqual(len(self.port.answers), 4)

    def test_session(self):
        self.port.events.append((5, b""))
        self.assertTrue(self.device.step())
        self.ask(0, 9, 1, 0, 0)
        self.assertEqual(self.port.calls[-1:], [rawusb.EP0_READ])
        told = sorted((self.link.recv(64) for _ in range(2)), key=lambda m: m[0])
        self.assertEqual(told, [bytes((rawusb.ENABLED,)),
                                bytes((rawusb.OUTPUT,)) + bytes.fromhex("0008004080000000")])
        self.link.send(b"\0\x14" + bytes(18))
        self.assertEqual(self.link.recv(64), bytes((rawusb.WRITTEN,)))
        self.assertEqual(self.port.inputs, [(1, b"\0\x14" + bytes(18))])
        self.port.events.append((6, b""))
        self.assertFalse(self.device.step())


class TransportTest(unittest.TestCase):
    def test_reports_and_rumble(self):
        pad = FakePad()
        controller = gamepads.XboxController(pad, lambda: (73, False, 0))
        t = rawusb.RawUsbTransport(controller, gamepads.XBOX_USB)
        t._link, device = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        device.settimeout(3)
        self.addCleanup(device.close)
        self.addCleanup(t._link.close)
        t._handle(rawusb.ENABLED, b"")
        self.assertTrue(t.connected)
        controller.process(PadState(lx=1000))
        report = device.recv(64)
        self.assertEqual((len(report), report[:2], report[6:8]), (20, b"\0\x14", b"\xe8\x03"))
        controller.process(PadState(lx=2000))
        device.settimeout(0.1)
        with self.assertRaises(TimeoutError):  # the first one is not through yet
            device.recv(64)
        t._handle(rawusb.WRITTEN, b"")
        self.assertEqual(device.recv(64)[6:8], b"\xd0\x07")
        with mock.patch.object(controller, "output") as output:
            t._handle(rawusb.OUTPUT, bytes.fromhex("0008004080000000"))
        output.assert_called_once_with(0, bytes.fromhex("08004080000000"))
        t._handle(rawusb.DISABLED, b"")
        self.assertFalse(t.connected)


if __name__ == "__main__":
    unittest.main()
