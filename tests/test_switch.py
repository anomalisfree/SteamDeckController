import math
import os
import re
import socket
import struct
import tempfile
import unittest
from unittest import mock

from sdcontroller import switch, switch_bluetooth, usb
from sdcontroller.protocol import Buttons as B, PadState
from sdcontroller.switch import ProController
from tests.fakes import FakePad
from tests.test_bluetooth import FakeBluez, wait

ADDRESS = bytes.fromhex("0211223344ff")
QUIET = bytes.fromhex("0001404000014040")


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


class Console(unittest.TestCase):
    """What a Switch asks, and what it gets."""

    def setUp(self):
        self.clock, self.pad = Clock(), FakePad()
        self.battery = 60, False, 7700
        self.c = ProController(ADDRESS, self.pad, lambda: self.battery, clock=self.clock)

    def ask(self, command, args=b"", rumble=QUIET):
        self.c.output(0x01, b"\x05" + rumble + bytes((command,)) + args.ljust(38, b"\0"))
        kind, body = self.c.next_report(0, bluetooth=True)
        self.assertEqual((kind, len(body), body[13]), (0x21, 48, command))
        return body

    def state(self, **values):
        self.c.process(PadState(**values))
        self.clock.now += 1
        return self.c.next_report(0, bluetooth=True)[1]

    def test_introduction(self):
        self.assertEqual(self.c.next_report(0, bluetooth=True)[1][1:], bytes(47))  # says nothing yet
        body = self.ask(0x02)
        self.assertEqual(body[12:26], b"\x82\x02\x03\x8b\x03\x02" + ADDRESS + b"\x01\x01")
        for command, acknowledge in ((0x08, 0x80), (0x03, 0x80), (0x04, 0x83), (0x40, 0x80),
                                     (0x48, 0x80), (0x30, 0x80), (0x21, 0xA0), (0x22, 0x80)):
            self.assertEqual(self.ask(command, b"\x30")[12], acknowledge, hex(command))

    def test_memory(self):
        def read(address, size):
            body = self.ask(0x10, struct.pack("<IB", address, size))
            self.assertEqual(body[12:19], b"\x90\x10" + struct.pack("<IB", address, size))
            return body[19:19 + size]

        self.assertEqual(read(0x6000, 16), b"\xff" * 16)  # no serial number
        self.assertEqual(read(0x8010, 0x16), b"\xff" * 0x16)  # no calibration by the user
        self.assertEqual(read(0x6020, 24)[6:12], struct.pack("<3h", *[16384] * 3))
        sticks = read(0x603D, 0x19)
        self.assertEqual(sticks[3:6], b"\x00\x08\x80")
        self.assertEqual(sticks[9:12], b"\x00\x08\x80")
        self.assertEqual(sticks[19:22], bytes.fromhex("1b1d20"))
        self.assertEqual(self.ask(0x10, struct.pack("<IB", 0x6080, 0xFF))[18], 0x1D)  # what fits

    def test_buttons_and_sticks(self):
        self.ask(0x02)
        self.assertEqual(self.state(buttons=B.A | B.R1)[2:5], b"\x48\x00\x00")
        self.assertEqual(self.state(buttons=B.VIEW | B.MENU | B.STEAM | B.QAM)[2:5], b"\x00\x33\x00")
        self.assertEqual(self.state(buttons=B.DOWN | B.L1, ltrigger=30000)[2:5], b"\x00\x00\xc1")
        self.c.layout = "places"
        self.assertEqual(self.state(buttons=B.A)[2:5], b"\x04\x00\x00")
        body = self.state(lx=32767, ly=-32767)
        self.assertEqual((body[5] | (body[6] & 15) << 8, body[6] >> 4 | body[7] << 4), (3584, 512))

    def test_a_short_tap_arrives(self):
        self.ask(0x02)
        self.c.process(PadState(buttons=B.X))
        self.c.process(PadState())
        self.clock.now += 1
        self.assertEqual(self.c.next_report(0, bluetooth=True)[1][2], 2)
        self.assertEqual(self.state()[2], 0)

    def test_pace(self):
        self.ask(0x02)
        self.ask(0x30, b"\x01")
        count = 0
        for _ in range(1000):
            self.clock.now += 0.001
            count += self.c.next_report(0, bluetooth=True) is not None
        self.assertAlmostEqual(count, 120, delta=3)

    def test_motion(self):
        self.ask(0x02)
        self.assertEqual(self.state(accel=(0, 0, 16384))[12:], bytes(36))
        self.ask(0x40, b"\x01")
        self.c.process(PadState())
        self.assertEqual(self.pad.imu, 0x18)
        self.clock.now += 1
        self.c.next_report(0, bluetooth=True)
        # Flat on a table and turning to the left with 100 degrees per second
        body = self.state(accel=(0, 0, 16384), gyro=(0, 0, 1600))
        values = struct.unpack("<6h", body[12:24])
        self.assertEqual(values[:3], (0, 0, 4096))
        self.assertAlmostEqual(values[5] * 936 / 13371, 100, delta=0.1)
        self.assertEqual(body[24:48], body[12:24] * 2)

    def test_orientation(self):
        def quaternion(body):
            bits = int.from_bytes(body[18:24] + body[30:36] + body[42:48], "little")
            self.assertEqual((bits & 3, bits >> 138), (2, 3))
            largest, value = bits >> 2 & 3, [0] * 4
            for i in range(3):
                part = bits >> 4 + 21 * i & 0x1FFFFF
                value[(largest + 1 + i) & 3] = (part - (part >> 20 << 21)) / (1 << 20)
            value[largest] = math.sqrt(1 - sum(v * v for v in value))
            return value

        self.ask(0x02)
        self.ask(0x40, b"\x02")
        at = 5_000_000
        for axis, sign, place in ((0, -1, 1), (1, 1, 0), (2, 1, 2)):
            self.ask(0x40, b"\x02")
            # A quarter of a turn around one axis: 90 degrees per second for a second
            gyro = [0, 0, 0]
            gyro[axis] = 90 * 16
            for _ in range(251):
                self.c.process(PadState(accel=(0, 0, 16384), gyro=tuple(gyro), timestamp_us=at))
                at += 4000
            self.clock.now += 1
            body = self.c.next_report(0, bluetooth=True)[1]
            self.assertEqual(struct.unpack("<3h", body[12:18]), (0, 0, 4096))
            expected = [0, 0, 0, math.cos(math.pi / 4)]
            expected[place] = sign * math.sin(math.pi / 4)
            found = quaternion(body)
            if found[place] * expected[place] < 0:  # the same turn, the other way to write it
                found = [-v for v in found]
            for a, b in zip(found, expected):
                self.assertAlmostEqual(a, b, delta=0.001)

    def test_console_that_does_not_want_the_cable(self):
        for command, released in ((5, False), (1, False), (2, False), (4, False), (5, True),
                                  (3, True), (2, True), (4, False)):
            if released:
                self.c.process(PadState(buttons=B.STEAM))
                self.c.process(PadState())
            self.c.output(0x80, bytes((command,)))
            self.assertEqual(self.c.released, released)
        while (report := self.c.next_report(0))[0] != 0x30:
            pass
        self.assertEqual(report[1][2:5], bytes(3))  # nothing pressed meanwhile arrives late

    @unittest.skipUnless(hasattr(socket, "AF_BLUETOOTH") and os.name == "posix", "needs Linux")
    def test_app_says_which_setting_is_missing(self):
        from sdcontroller.service import Service
        service = object.__new__(Service)
        service._controllers, service._controller = {"switch": self.c}, self.c
        cable = mock.Mock(connected=True, message={"key": "usb_connected"})
        cable.name = "usb"
        for command, key in ((4, "sw_usb_connected"), (5, "sw_usb_wired"), (4, "sw_usb_connected")):
            self.c.output(0x80, bytes((command,)))
            self.assertEqual(service._message(cable)["key"], key)

    def test_log_shows_the_conversation_but_no_address(self):
        with self.assertLogs("sdcontroller.switch", "INFO") as logs:
            for command in (5, 1, 2, 4, 5):
                self.c.output(0x80, bytes((command,)))
            self.c.output(0x01, bytes(9) + b"\x01\x01\xaa\xbb\xcc\xdd\xee\xff")
        said = " | ".join(record.getMessage() for record in logs.records)
        self.assertIn("80 05 | console: 80 01 | console: 80 02 | console: 80 04 | console: 80 05", said)
        self.assertIn("subcommand 01 01", said)
        self.assertNotIn("aa", said)

    def test_battery(self):
        self.ask(0x02)
        for battery, expected in (((90, True, 0), 0x90), ((60, False, 0), 0x60), ((5, False, 0), 0x20)):
            self.battery = battery
            self.clock.now += 6
            self.c.tick()
            self.assertEqual(self.state()[1], expected)

    def test_rumble(self):
        for data, freq, amplitude in (("00014072", 160, 1.0), ("00c94040", 320, 1.0)):
            found = switch.decode_rumble(bytes.fromhex(data))
            self.assertAlmostEqual(found[0], freq, delta=2)
            self.assertAlmostEqual(found[1], amplitude, delta=0.01)
        self.assertEqual(switch.decode_rumble(QUIET[:4])[1], 0)
        self.pad.commands.clear()
        self.ask(0x48, b"\x01", b"\x00\x01\x40\x72" * 2)
        self.c.tick()
        self.assertEqual(len(self.pad.commands), 1)  # both sides in one command
        kind, _, pad, script, _, gain, freq, length = struct.unpack_from("<BBBBBbHh", self.pad.commands[0])
        self.assertEqual((kind, pad, script, gain, freq, length), (0xEA, 2, 3, 6, 160, 20))
        self.clock.now += 1  # the console says nothing more
        self.pad.commands.clear()
        self.c.tick()
        self.assertEqual(self.pad.commands, [])

    def test_over_usb(self):
        self.assertIsNone(self.c.next_report(0))  # silent until it is asked
        self.c.output(0x80, b"\x01".ljust(63, b"\0"))
        kind, body = self.c.next_report(0)
        self.assertEqual((kind, len(body), body[:9]), (0x81, 63, b"\x01\x00\x03" + ADDRESS[::-1]))
        for command in (2, 3, 2):
            self.c.output(0x80, bytes((command,)))
            self.assertEqual(self.c.next_report(0)[1][:2], bytes((command, 0)))
        self.c.output(0x80, b"\x04")
        self.c.process(PadState(buttons=B.B))
        kind, body = self.c.next_report(0)
        self.assertEqual((kind, len(body), body[1] & 1, body[2]), (0x30, 63, 1, 4))
        self.c.output(0x80, b"\x05")
        self.clock.now += 1
        self.assertIsNone(self.c.next_report(0))

    def test_descriptors(self):
        blob = usb.function_descriptors(switch.USB.report_descriptor)
        self.assertEqual(blob[29:38], usb.hid_descriptor(switch.USB.report_descriptor))
        self.assertEqual(struct.unpack_from("<H", blob, 36)[0], 203)
        self.assertEqual(len(switch.BLUETOOTH_REPORT_MAP), 170)

    def test_nonsense_is_ignored(self):
        for report_id, body in ((0x01, b""), (0x01, b"\1" * 9), (0x10, b"\1"), (0x80, b""),
                                (0x80, b"\xff"), (0x77, b"abc")):
            self.c.output(report_id, body)
        self.assertEqual(len(self.c._queue), 0)


class Record(unittest.TestCase):
    def test_service_record(self):
        import xml.etree.ElementTree as tree
        root = tree.fromstring(switch_bluetooth.service_record().split("?>", 1)[1])
        numbers = [int(a.get("id"), 16) for a in root]
        self.assertEqual(numbers, sorted(numbers))
        self.assertIn(switch.BLUETOOTH_REPORT_MAP.hex(), switch_bluetooth.service_record())
        for size, value in re.findall(r'<uint(\d+) value="0x(\w+)"', switch_bluetooth.service_record()):
            self.assertEqual(len(value) * 4, int(size))


@unittest.skipUnless(hasattr(socket, "AF_UNIX") and hasattr(socket, "SOCK_SEQPACKET"), "needs Linux")
class Wireless(unittest.TestCase):
    def setUp(self):
        from sdcontroller import bluetooth as bt, dbus
        self.bluez = FakeBluez()
        self.addCleanup(self.bluez.sock.close)
        self.addCleanup(self.bluez.client.close)
        self.bluez.properties["Address"] = bt.Variant("s", "02:11:22:33:44:FF")
        self.pad = FakePad()
        self.pad.sample = PadState(buttons=B.A)
        self.controller = ProController(bytes(6), self.pad, lambda: (55, False, 0))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        real = dbus.Bus
        self.classes = []
        for module, name, value in (
                (switch_bluetooth, "configure_daemon", lambda *a: None),
                (bt, "restore_daemon", lambda: None), (bt, "Bus", lambda: real(self.bluez.client)),
                (switch_bluetooth, "_set_class", self.classes.append),
                (switch_bluetooth, "_listen", self.listen)):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.t = switch_bluetooth.SwitchBluetooth(self.controller, directory.name)
        self.t.start()
        self.addCleanup(self.t.stop)

    def listen(self, number):
        server = socket.socket(socket.AF_INET)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        return server

    def connect(self):
        ours, theirs = zip(*(socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                             for _ in range(2)))
        for channel in theirs:
            self.addCleanup(channel.close)
            channel.settimeout(3)
        self.t._begin("AA:BB:CC:DD:EE:FF", *ours)
        return theirs

    def test_a_console(self):
        self.assertTrue(self.t.pairing)
        self.assertEqual(self.classes[:1], [0])
        self.assertEqual(self.controller.address, ADDRESS)
        self.assertIn("RegisterProfile", [c.member for c in self.bluez.calls])
        control, interrupt = self.connect()
        self.assertTrue(self.t.connected and self.controller.attached)
        self.assertFalse(self.t.pairing)
        interrupt.send(b"\xa2\x01\x01" + QUIET + b"\x02".ljust(39, b"\0"))
        while True:
            data = interrupt.recv(100)
            if data[1] == 0x21:
                break
        self.assertEqual((len(data), data[0], data[14:16]), (50, 0xA1, b"\x82\x02"))
        control.send(b"\x70")
        self.assertEqual(control.recv(10), b"\x00")
        # It goes to sleep: the controls are given back and it is left alone
        interrupt.close()
        control.close()
        wait(lambda: not self.t.connected and not self.controller.attached)
        wait(lambda: self.pad.opened == self.pad.closed)
        self.assertFalse(self.t._calls.is_set())
        self.assertEqual(self.t._hosts, {"/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"})

    def test_only_one_console(self):
        first = self.connect()
        second = self.connect()
        self.assertEqual(second[1].recv(10), b"")
        self.assertTrue(first[1].recv(100))


if __name__ == "__main__":
    unittest.main()
