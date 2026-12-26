import socket
import struct
import tempfile
import time
import unittest
from unittest import mock

from sdcontroller import att, bluetooth as bt, dbus, gamepads, protocol as p
from sdcontroller.core import Controller
from sdcontroller.gamepads import XboxController
from sdcontroller.protocol import Buttons as B, PadState
from tests.fakes import FakePad
from tests.test_bluetooth import FakeBluez, wait

HOST = "AA:BB:CC:DD:EE:FF"


def host_explores(ask):
    """What a PC does first: services, characteristics, descriptors."""
    services, start = [], 1
    while True:
        answer = ask(struct.pack("<BHHH", 0x10, start, 0xFFFF, 0x2800))
        if answer[0] == 1:
            assert answer[4] == att.NOT_FOUND
            break
        for i in range(2, len(answer), answer[1]):
            services.append(struct.unpack_from("<HHH", answer, i))
        start = services[-1][1] + 1
    values = []
    for first, last, _ in services:
        while first <= last:
            answer = ask(struct.pack("<BHHH", 0x08, first, last, 0x2803))
            if answer[0] == 1:
                break
            for i in range(2, len(answer), answer[1]):
                handle, properties, value, uuid = struct.unpack_from("<HBHH", answer, i)
                values.append((value, properties, uuid))
            first = handle + 1
    descriptors, first = {}, 1
    while True:
        answer = ask(struct.pack("<BHH", 0x04, first, 0xFFFF))
        if answer[0] == 1:
            break
        descriptors.update(struct.iter_unpack("<HH", answer[2:]))
        first = max(descriptors) + 1
    return services, values, descriptors


class Protocol(unittest.TestCase):
    def setUp(self):
        self.pad = FakePad()
        self.controller = XboxController(self.pad, lambda: (55, False, 0))
        self.app = bt.GattApplication(self.controller, gamepads.XBOX_BLUETOOTH)
        self.table = att.Table(self.app, "Xbox Wireless Controller", 0x3C4, "usb:045E:0B13:0509")
        self.changes = []
        self.c = att.Connection(None, self.table, self.changes.append)
        self.level = 1
        self.c._security = lambda: self.level

    def ask(self, data):
        return self.c.handle(data)

    def test_a_host_finds_everything(self):
        for mtu in (23, 517):
            if mtu > 23:
                self.assertEqual(self.ask(struct.pack("<BH", 2, 517)), struct.pack("<BH", 3, 517))
            services, values, descriptors = host_explores(self.ask)
            self.assertEqual([s[2] for s in services], [0x1800, 0x1801, 0x180A, 0x1812, 0x180F])
            self.assertEqual(services[-1][1], len(self.table.entries))
            self.assertEqual([v[2] for v in values], [
                0x2A00, 0x2A01, 0x2A04, 0x2A05, 0x2A50, 0x2A4E, 0x2A4D, 0x2A4D, 0x2A4B, 0x2A4A,
                0x2A4C, 0x2A19])
            self.assertEqual(list(descriptors), list(range(1, len(self.table.entries) + 1)))
        find = struct.pack("<BHHHH", 6, 1, 0xFFFF, 0x2800, 0x1812)
        self.assertEqual(self.ask(find)[1:], struct.pack("<HH", *services[3][:2]))
        self.handles = {uuid: value for value, _, uuid in values}
        self.assertEqual(self.ask(struct.pack("<BH", 0x0A, self.handles[0x2A50])),
                         bytes.fromhex("0b025e04130b0905"))

    def test_a_long_value(self):
        handle = self.table.values[next(a for a in self.app.attributes
                                        if a.value == gamepads.XBOX_REPORT_MAP)].handle
        data = self.ask(struct.pack("<BH", 0x0A, handle))[1:]
        while len(data) % 22 == 0:
            data += self.ask(struct.pack("<BHH", 0x0C, handle, len(data)))[1:]
        self.assertEqual(data, gamepads.XBOX_REPORT_MAP)
        self.assertEqual(self.ask(struct.pack("<BHH", 0x0C, handle, 999))[4], att.BAD_OFFSET)

    def test_reports_need_pairing(self):
        entry = self.table.values[self.app.inputs[1]]
        switch = struct.pack("<BHH", 0x12, entry.handle + 1, 1)
        for request in (switch, struct.pack("<BH", 0x0A, entry.handle)):
            self.assertEqual(self.ask(request)[4], att.NOT_PAIRED)
        self.level = 2
        self.assertEqual(self.ask(switch), b"\x13")
        self.assertTrue(self.c.listens(self.app.inputs[1]))
        self.assertEqual(self.ask(struct.pack("<BH", 0x0A, entry.handle + 1)), b"\x0b\x01\x00")
        rumble = next(e for a, e in self.table.values.items() if a.write)
        self.assertIsNone(self.ask(struct.pack("<BH", 0x52, rumble.handle)
                                   + bytes((3, 0, 0, 100, 0, 255, 0, 0))))
        self.assertEqual(self.controller._motors, (65535, 0))
        self.assertEqual(self.ask(switch[:3] + bytes(2)), b"\x13")
        self.assertFalse(self.c.listens(self.app.inputs[1]))

    def test_nonsense(self):
        self.level = 2
        for code in range(256):
            for body in (b"", b"\0", b"\0\0", b"\xff" * 4, bytes(9), b"\1\0\xff\xff\1\2\3", b"\5\0\1"):
                answer = self.ask(bytes((code,)) + body)
                self.assertTrue(answer is None or len(answer) <= 23)
                if code & 0x40:
                    self.assertIsNone(answer)


@unittest.skipUnless(hasattr(socket, "AF_UNIX") and hasattr(socket, "SOCK_SEQPACKET"), "needs Linux")
class Wireless(unittest.TestCase):
    def setUp(self):
        self.bluez = FakeBluez()
        self.addCleanup(self.bluez.sock.close)
        self.addCleanup(self.bluez.client.close)
        self.pad = FakePad()
        self.pad.sample = PadState(buttons=B.A)
        self.controller = Controller("F1", "M1", self.pad, lambda: (55, False, 0))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = directory.name
        real = dbus.Bus
        self.level = 1
        for owner, name, value in (
                (bt, "configure_daemon", lambda *a: None), (bt, "restore_daemon", lambda: None),
                (bt, "Bus", lambda: real(self.bluez.client)), (bt, "separate_addresses", lambda: True),
                (bt, "keep_awake", lambda *a: None), (bt, "set_static_address", lambda *a: None),
                (att, "listen", self.listen), (att.Connection, "_security", lambda c: self.level)):
            patch = mock.patch.object(owner, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.t = bt.BluetoothTransport(self.controller, self.folder, 125)
        self.t.start()
        self.addCleanup(self.t.stop)

    def listen(self, address):
        server = socket.socket(socket.AF_INET)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        return server

    def connect(self):
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(theirs.close)
        theirs.settimeout(3)
        self.t._server.serve(ours, HOST)
        return theirs

    def state_handle(self):
        return self.t._server._table.values[self.t._app.inputs[p.REPORT_STATE_BLE]].handle

    def test_a_pc(self):
        self.assertNotIn("RegisterApplication", [c.member for c in self.bluez.calls])
        host = self.connect()
        def ask(data):
            host.send(data)
            return host.recv(600)
        ask(struct.pack("<BH", 2, 517))
        host_explores(ask)
        self.assertFalse(self.controller.attached)
        self.level = 2
        handle = self.state_handle()
        host.send(struct.pack("<BHH", 0x12, handle + 1, 1))
        got = [host.recv(600) for _ in range(10)]
        self.assertIn(b"\x13", got)
        report = next(g for g in got if g[0] == 0x1B)
        self.assertEqual((struct.unpack_from("<H", report, 1)[0], len(report)), (handle, 48))
        self.assertTrue(self.t.connected and not self.t.pairing)
        host.close()
        wait(lambda: not self.t.connected and not self.controller.attached)
        # Paired already: it listens again as soon as the link is encrypted
        self.level = 1
        host = self.connect()
        time.sleep(0.2)
        self.assertFalse(self.t.connected)
        self.level = 2
        self.assertEqual(host.recv(600)[:3], struct.pack("<BH", 0x1B, handle))
        self.t.stop()
        wait(lambda: self.pad.opened == self.pad.closed)


if __name__ == "__main__":
    unittest.main()
