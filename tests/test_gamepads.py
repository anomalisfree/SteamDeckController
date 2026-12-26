import math
import struct
import unittest
import zlib

from sdcontroller import bluetooth, gamepads, switch, switch_bluetooth, usb
from sdcontroller.gamepads import DualSense, XboxController
from sdcontroller.protocol import Buttons as B, PadState
from tests.fakes import FakePad

ADDRESS = bytes.fromhex("0211223344ff")


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def report_sizes(descriptor):
    """(kind, report ID) -> bytes, from the items of a HID descriptor."""
    sizes, at, size, count, report = {}, 0, 0, 0, 0
    while at < len(descriptor):
        length = (0, 1, 2, 4)[descriptor[at] & 3]
        value = int.from_bytes(descriptor[at + 1:at + 1 + length], "little")
        item = descriptor[at] & 0xFC
        if item == 0x74:
            size = value
        elif item == 0x94:
            count = value
        elif item == 0x84:
            report = value
        elif item in (0x80, 0x90, 0xB0):
            sizes[item, report] = sizes.get((item, report), 0) + size * count
        at += 1 + length
    return {key: bits // 8 for key, bits in sizes.items()}


class Pads(unittest.TestCase):
    def setUp(self):
        self.clock, self.pad = Clock(), FakePad()

    def make(self, kind, *arguments):
        return kind(*arguments, self.pad, lambda: (73, True, 0), clock=self.clock)

    def send(self, controller, bluetooth=False, **values):
        controller.process(PadState(**values))
        return controller.next_report(0, bluetooth)

    def rumble(self, controller):
        self.clock.now += 1
        self.pad.commands.clear()
        controller.tick()
        return [struct.unpack_from("<HH", c, 5) for c in self.pad.commands if c[0] == 0xEB]

    def test_xbox_reports(self):
        c = self.make(XboxController)
        sizes = report_sizes(gamepads.XBOX_REPORT_MAP)
        self.assertEqual(sizes, {(0x80, 1): 16, (0x90, 3): 8})
        kind, body = self.send(c, True, buttons=B.A | B.UP | B.RIGHT | B.QAM, lx=32767, ly=32767,
                               rtrigger=32767)
        self.assertEqual((kind, len(body)), (1, 16))
        self.assertEqual(struct.unpack("<6HBHB", body),
                         (65535, 0, 32768, 32767, 0, 1023, 2, 1, 1))
        kind, body = self.send(c, buttons=B.Y | B.STEAM | B.LEFT, ltrigger=32767, ry=-32768)
        self.assertEqual((kind, len(body)), (0, 19))
        self.assertEqual(struct.unpack_from("<BHBB4h", body), (20, 0x8404, 255, 0, 0, 0, 0, -32768))

    def test_a_short_press_arrives(self):
        for controller in (self.make(XboxController), self.make(DualSense, ADDRESS)):
            controller.process(PadState(buttons=B.B))
            pressed = self.send(controller)[1]
            self.assertNotEqual(pressed, self.send(controller)[1])
            self.assertIsNone(controller.next_report(0))

    def test_xbox_rumble(self):
        c = self.make(XboxController)
        c.output(3, bytes((0x0F, 0, 0, 100, 50, 0xFF, 0, 0xEB)))
        self.assertEqual(self.rumble(c), [(65535, 32767)])
        self.assertEqual(self.rumble(c), [(65535, 32767)])  # has to be repeated
        c.output(3, bytes((0x03, 0, 0, 100, 100, 20, 0, 0)))  # 200 ms
        self.assertEqual(self.rumble(c), [(0, 0)])
        c.output(0, bytes((8, 0, 255, 128, 0, 0, 0)))  # over the cable
        self.assertEqual(self.rumble(c), [(65535, 128 * 257)])
        c.output(0, bytes((8, 0, 0, 0, 0, 0, 0)))
        self.assertEqual(self.rumble(c), [(0, 0)])
        self.assertEqual(self.rumble(c), [])

    def test_dualsense_over_usb(self):
        c = self.make(DualSense, ADDRESS)
        sizes = report_sizes(gamepads.DUALSENSE_USB.report_descriptor)
        self.assertEqual((sizes[0x80, 1], sizes[0x90, 2]), (63, 47))
        c.tick()
        kind, body = self.send(
            c, buttons=B.A | B.STEAM | B.DOWN | B.RPAD_TOUCH | B.RPAD_CLICK, ly=32767, rx=-32768,
            ltrigger=32767, rpad_x=32767, rpad_y=-32768, accel=(0, 0, 16384), gyro=(16, 32, 48),
            timestamp_us=1000)
        self.assertEqual((kind, len(body)), (1, 63))
        self.assertEqual(body[:6], bytes((128, 0, 0, 128, 255, 0)))
        self.assertEqual(body[7:10], bytes((4 | 0x20, 4, 1 | 2)))
        # Turned to the right, y up and z to the player; at rest 1 g upwards
        self.assertEqual(struct.unpack_from("<6hI", body, 15), (16, 48, -32, 0, 8192, 0, 3000))
        left, right = body[32:36], body[36:40]
        self.assertTrue(left[0] & 0x80 and not right[0] & 0x80)
        self.assertEqual((right[1] | (right[2] & 15) << 8, right[2] >> 4 | right[3] << 4), (1919, 1079))
        self.assertEqual(body[52], 0x17)
        again = self.send(c, buttons=B.RPAD_TOUCH)[1]
        self.assertEqual(again[36], right[0])
        self.assertTrue(self.send(c)[1][36] & 0x80)
        self.assertNotEqual(self.send(c, buttons=B.RPAD_TOUCH)[1][36], right[0])

    def test_dualsense_over_bluetooth(self):
        c = self.make(DualSense, ADDRESS)
        sizes = report_sizes(gamepads.DUALSENSE_REPORT_MAP)
        kind, body = self.send(c, True, buttons=B.B)
        self.assertEqual((kind, len(body), body[4] & 0xF0), (1, sizes[0x80, 1], 0x40))
        for report_id, size in ((5, 41), (9, 20), (0x20, 64)):
            self.assertEqual(len(c.feature_get(report_id)), size)
            report = c.feature_get(report_id, bluetooth=True)
            self.assertEqual((len(report), report[0], sizes[0xB0, report_id]),
                             (size, report_id, size - 1))
            self.assertEqual(zlib.crc32(b"\xa3" + report[:-4]), struct.unpack("<I", report[-4:])[0])
        self.assertEqual(c.feature_get(9)[1:7], ADDRESS[::-1])
        self.assertIsNone(c.feature_get(0x77))
        kind, body = self.send(c, True, buttons=B.B)
        self.assertEqual((kind, len(body), body[1 + 7] & 0xF0), (0x31, sizes[0x80, 0x31], 0x40))
        self.assertEqual(zlib.crc32(b"\xa1\x31" + body[:-4]), struct.unpack("<I", body[-4:])[0])

    def test_dualsense_calibration_is_the_decks_scale(self):
        """As Linux and SDL calculate with it."""
        v = struct.unpack_from("<17h", self.make(DualSense, ADDRESS).feature_get(5), 1)
        for plus, minus in ((3, 4), (5, 6), (7, 8)):
            self.assertTrue(math.isclose((v[9] + v[10]) / (abs(v[plus]) + abs(v[minus])), 1 / 16))
        self.assertEqual([v[i] - v[i + 1] for i in (11, 13, 15)], [2 * 8192] * 3)

    def test_dualsense_rumble(self):
        c = self.make(DualSense, ADDRESS)
        effect = bytes((3, 0, 128, 255)).ljust(47, b"\0")
        c.output(2, effect)
        self.assertEqual(self.rumble(c), [(65535, 128 * 257)])
        c.output(2, bytes(47))
        self.assertEqual(self.rumble(c), [(0, 0)])
        newer = bytearray(effect)
        newer[0], newer[38] = 2, 4
        for head in (b"\x02", b"\x50\x10"):  # SDL's and Linux's way
            c.output(0x31, (head + newer).ljust(77, b"\0"))
            self.assertEqual(self.rumble(c), [(65535, 128 * 257)])
        for nonsense in (b"", b"\x02", b"\x02\x01\x01"):
            c.output(0x31, nonsense)
            c.output(2, nonsense)

    def test_xbox_over_low_energy(self):
        c = self.make(XboxController)
        app = bluetooth.GattApplication(c, gamepads.XBOX_BLUETOOTH)
        self.assertEqual(list(app.inputs), [1])
        values = [a.value for a in app.attributes]
        self.assertIn(gamepads.XBOX_REPORT_MAP, values)
        references = [v for a, v in zip(app.attributes, values) if a.interface == bluetooth.DESCRIPTOR]
        self.assertEqual(references, [bytes((1, 1)), bytes((3, 2))])
        self.assertEqual(c.charge, 100)
        c.tick()
        self.assertEqual(c.charge, 73)

    def test_identities(self):
        config = bluetooth.low_energy_config("X", gamepads.XBOX_BLUETOOTH.device_id)
        self.assertIn("DeviceID=usb:045E:0B13:0509", bluetooth.make_config("[General]\n", config))
        record = switch_bluetooth.DualSenseBluetooth._record(None)
        self.assertIn(gamepads.DUALSENSE_REPORT_MAP.hex(), record)


class Identities(unittest.TestCase):
    def test_windows_needs_a_serial(self):
        for identity in (gamepads.DUALSENSE_USB, switch.USB, usb.steam("FXA1")):
            self.assertTrue(identity.serial, identity.name)
        self.assertTrue(gamepads.XBOX_USB.strings[2])


if __name__ == "__main__":
    unittest.main()
