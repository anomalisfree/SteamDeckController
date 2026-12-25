import struct
import unittest

from sdcontroller import deck, protocol as p
from sdcontroller.config import serials
from sdcontroller.core import Controller
from sdcontroller.lizard import Lizard
from sdcontroller.protocol import Buttons as B, PadState
from tests.fakes import FakePad, deck_report

# Report descriptor of a real wired controller (28de:1302)
REAL = bytes.fromhex(
    "05010902a10185400901a10005091901290215002501750195028102750695018101050109300931"
    "1581257f750895028106950109388106050c0a380295018106c0c005010906a1018541050719e029"
    "e71500250175019508810281011900296515002565750895068100c00600ff0901a1018542150026"
    "ff0075089535094281028544150026ff0075089505094481028579150026ff007508950109798102"
    "8543150026ff007508950e09438102857b150026ff007508950c097b81028545150026ff00750895"
    "2d094581028580150026ff0075089509098091028581150026ff0075089507098191028582150026"
    "ff0075089503098291028583150026ff0075089509098391028584150026ff007508950809849102"
    "8585150026ff0075089503098591028586150026ff0075089503098691028587150026ff00750895"
    "3f098791028589150026ff007508953f098991028588150026ff007508953f098891028501953f09"
    "01b1028502953f0901b102c0")


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def controller(**options):
    pad, clock = FakePad(), Clock()
    return Controller("FXA9900000001", "MXA9900000001", pad, lambda: (80, True, 7700),
                      clock=clock, **options), pad, clock


def command(code, data=b""):
    return bytes((code, len(data))) + data


def setting(number, value):
    return struct.pack("<Bh", number, value)


class Descriptors(unittest.TestCase):
    def test_usb_descriptor_is_the_real_one(self):
        self.assertEqual(p.USB_REPORT_DESCRIPTOR, REAL)

    def test_ble_map_declares_exactly_the_served_reports(self):
        ids, i = set(), 0
        while i < len(p.BLE_REPORT_MAP):
            head = p.BLE_REPORT_MAP[i]
            if head == 0x85:
                ids.add(p.BLE_REPORT_MAP[i + 1])
            i += 1 + (0, 1, 2, 4)[head & 3]
        served = {r for r, _ in p.BLE_INPUT_REPORTS + p.BLE_OUTPUT_REPORTS} | {1}
        self.assertEqual(ids, served)


class DeckInput(unittest.TestCase):
    def test_every_button(self):
        for byte, bit, button in deck._BUTTON_MAP:
            self.assertEqual(deck.parse_report(deck_report([(byte, bit)]), 0).buttons, button)
        self.assertEqual(len({b for *_, b in deck._BUTTON_MAP}), 28)

    def test_analog_offsets(self):
        s = deck.parse_report(deck_report(**{f"o{o}": o for o in range(16, 60, 2)}), 5)
        self.assertEqual((s.lpad_x, s.lpad_y, s.rpad_x, s.rpad_y), (16, 18, 20, 22))
        self.assertEqual((s.accel, s.gyro), ((24, 26, 28), (30, 32, 34)))
        self.assertEqual(s.quat, (36, 38, 40, 42))
        self.assertEqual((s.ltrigger, s.rtrigger), (44, 46))
        self.assertEqual((s.lx, s.ly, s.rx, s.ry), (48, 50, 52, 54))
        self.assertEqual((s.lpad_pressure, s.rpad_pressure), (56, 58))

    def test_other_reports_are_ignored(self):
        self.assertIsNone(deck.parse_report(b"\x01\x00\x04" + bytes(61), 0))


class StateReport(unittest.TestCase):
    def test_layout_matches_sdl_struct(self):
        s = PadState(buttons=0x12345678, ltrigger=1, rtrigger=2, lx=-3, ly=4, rx=5, ry=-6,
                     lpad_x=7, lpad_y=8, lpad_pressure=9, rpad_x=10, rpad_y=11,
                     rpad_pressure=40000, timestamp_us=2**32 + 13, accel=(14, 15, 16),
                     gyro=(17, 18, -19), quat=(20, 21, 22, 23))
        usb = p.encode_state(s, 255, True)
        self.assertEqual((len(usb), len(p.encode_state(s, 0, False))), (53, 45))
        self.assertEqual(usb[0], 255)
        self.assertEqual(struct.unpack_from("<I", usb, 1)[0], 0x12345678)
        self.assertEqual(struct.unpack_from("<8h", usb, 5), (1, 2, -3, 4, 5, -6, 7, 8))
        self.assertEqual(struct.unpack_from("<HhhHI", usb, 21), (9, 10, 11, 40000, 13))
        self.assertEqual(struct.unpack_from("<10h", usb, 33),
                         (14, 15, 16, 17, 18, -19, 20, 21, 22, 23))

    def test_battery(self):
        self.assertEqual(len(p.encode_battery(50, False, 7700)), 14)
        self.assertEqual([p.encode_battery(*a)[0] for a in ((50, False), (50, True), (100, True))],
                         [1, 2, 4])


class DeckSettings(unittest.TestCase):
    def sent(self, pad):
        out = []
        pad.command = out.append
        pad._endpoint, pad._fd = 0x81, 0
        pad._ioctl = lambda *_: 0
        pad.read()
        return out

    def test_defaults_come_back_only_when_a_setting_goes(self):
        pad = deck.DeckPad()
        pad.set_settings(((52, -1), (76, -9)))
        first = self.sent(pad)
        self.assertEqual(first[-1][-6:], struct.pack("<BhBh", 52, -1, 76, -9))
        self.assertNotIn(bytes((p.CMD_LOAD_DEFAULTS, 0)), first)
        self.assertEqual(self.sent(pad), [])
        pad.set_settings(((52, -1),))
        self.assertEqual(self.sent(pad)[0], bytes((p.CMD_LOAD_DEFAULTS, 0)))


class Commands(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.c = p.CommandChannel("FXA9900000001", "MXA9900000001", self.clock)

    def ask(self, *args):
        self.c.write(command(*args))
        return self.c.read()

    def test_attributes(self):
        r = self.ask(p.CMD_GET_ATTRIBUTES)
        self.assertEqual((len(r), r[0], r[1]), (63, 0x83, 25))
        attributes = dict(struct.unpack_from("<BI", r, 2 + i) for i in range(0, 25, 5))
        self.assertEqual(attributes[1], 0x1302)
        self.assertLess(attributes[9], 68)  # Steam must not offer firmware

    def test_serials(self):
        r = self.ask(p.CMD_GET_STRING, b"\x01")
        self.assertEqual(r[:3] + r[3:16], b"\xae\x14\x01FXA9900000001")
        self.assertEqual(self.ask(p.CMD_GET_STRING, b"\x00")[3:16], b"MXA9900000001")
        self.assertEqual(self.ask(p.CMD_GET_STRING, b"\x07")[2], 0xFF)

    def test_settings_round_trip(self):
        write = command(p.CMD_SET_SETTINGS, setting(48, 0x18) + setting(9, 0))
        self.c.write(write)
        self.assertEqual(self.c.read()[:len(write)], write)
        self.assertEqual(self.c.imu_mode, 0x18)
        self.assertEqual(self.ask(p.CMD_GET_SETTINGS, setting(48, 0))[:5], b"\x89\x03\x30\x18\x00")

    def test_watchdog_restores_the_mouse_but_keeps_motion(self):
        self.assertTrue(self.c.lizard)
        self.c.write(command(p.CMD_SET_SETTINGS, setting(48, 0x18) + setting(9, 0)))
        self.assertFalse(self.c.lizard)
        self.clock.now += 9
        self.assertFalse(self.c.lizard)
        self.clock.now += 2
        self.assertTrue(self.c.lizard)
        self.assertEqual(self.c.imu_mode, 0x18)

    def test_malformed_writes_are_harmless(self):
        for data in (b"", b"\x87", b"\x87\xff", b"\x01", b"\xeb\x01\x00", bytes(200), b"\x90\x00"):
            self.assertIsNone(self.c.write(data))
            self.assertEqual(len(self.c.read()), 63)


class Haptics(unittest.TestCase):
    def test_rumble(self):
        self.assertEqual(p.decode_output(0x80, struct.pack("<BHHbHb", 0, 0, 1000, 0, 2000, 0)),
                         p.Rumble(1000, 2000))
        self.assertEqual(p.deck_rumble(1, 2, (-6, 9))[-2:], bytes((250, 6)))
        self.assertEqual(p.deck_rumble(1, 2), bytes.fromhex("eb09000000010002000200"))

    def test_trackpad_effects_are_valid_deck_commands(self):
        for report, body in ((0x81, struct.pack("<BHHH", 0, 500, 500, 3)),
                             (0x82, struct.pack("<BBb", 1, 1, -3)),
                             (0x83, struct.pack("<BbHHHB", 3, 0, 200, 50, 0, 0)),
                             (0x84, struct.pack("<BbHHH", 4, 0, 50, 100, 400)),
                             (0x85, struct.pack("<BBb", 5, 99, 0))):
            c = p.decode_output(report, body).command
            self.assertEqual(c[1], len(c) - 2)

    def test_garbage(self):
        for report in range(0x7F, 0x90):
            for size in range(4):
                p.decode_output(report, bytes(size))


class LizardMode(unittest.TestCase):
    def test_cursor_keeps_fractions(self):
        lizard, total = Lizard(), 0
        for x in range(0, 6401, 10):
            for report, body in lizard.update(PadState(buttons=B.RPAD_TOUCH, rpad_x=x)):
                self.assertEqual(report, p.REPORT_MOUSE)
                total += struct.unpack("b", body[1:2])[0]
        self.assertEqual(total, 50)

    def test_release(self):
        lizard = Lizard()
        lizard.update(PadState(buttons=B.A | B.R2))
        self.assertEqual(lizard.release(), [(0x41, bytes(8)), (0x40, bytes(5))])
        self.assertEqual(lizard.release(), [])


class Core(unittest.TestCase):
    def test_short_tap_survives_slow_polling(self):
        c, _, _ = controller()
        c.feature_write(command(p.CMD_SET_SETTINGS, setting(9, 0)))
        c.process(PadState(buttons=B.A))
        c.process(PadState())
        first, second = c.next_report(0), c.next_report(0)
        self.assertEqual(struct.unpack_from("<I", first[1], 1)[0], B.A)
        self.assertIsNone(second)
        c.process(PadState())
        self.assertEqual(struct.unpack_from("<I", c.next_report(0)[1], 1)[0], 0)

    def test_motion_only_when_asked(self):
        c, pad, _ = controller()
        c.process(PadState(gyro=(1, 2, 3), accel=(4, 5, 6), timestamp_us=7))
        self.assertEqual(c.next_report(0)[1][29:45], bytes(16))
        c.feature_write(command(p.CMD_SET_SETTINGS, setting(48, 0x18)))
        c.process(PadState(gyro=(1, 2, 3), accel=(4, 5, 6), timestamp_us=7))
        self.assertEqual(struct.unpack_from("<I6h", c.next_report(0)[1], 29), (7, 4, 5, 6, 1, 2, 3))
        self.assertEqual(pad.imu, 0x18)

    def test_transport_chooses_report(self):
        c, _, _ = controller()
        c.process(PadState())
        self.assertEqual(c.next_report(0, bluetooth=True)[0], 0x45)
        c.process(PadState())
        self.assertEqual(c.next_report(0)[0], 0x42)

    def test_rumble_repeats_and_stops_by_itself(self):
        c, pad, clock = controller()
        c.output(0x80, struct.pack("<BHHbHb", 0, 0, 9, 0, 8, 0))
        for _ in range(40):
            c.tick()
            clock.now += 0.01
        self.assertEqual(pad.commands[0], p.deck_rumble(9, 8))
        self.assertEqual(pad.commands[-1], p.deck_rumble(0, 0))
        self.assertLessEqual(len(pad.commands), 8)

    def test_release_combo(self):
        released = []
        c, _, clock = controller(on_release=lambda: released.append(1))
        for _ in range(5):
            c.process(PadState(buttons=B.STEAM | B.QAM))
            clock.now += 1
        self.assertEqual(released, [1])

    def play(self, c, pad, clock, seconds):
        """Run the timers; the haptic commands as (seconds, command)."""
        start, out = clock.now, []
        while clock.now < start + seconds:
            c.tick()
            out += [(clock.now - start, x) for x in pad.commands if x[0] == p.CMD_HAPTIC]
            pad.commands.clear()
            clock.now += 0.004
        return out

    def test_finding_rings_and_ends(self):
        c, pad, clock = controller()
        c.output(p.OUT_SCRIPT, bytes.fromhex("050c00"))  # what Steam sends
        self.assertTrue(c.finding)
        played = self.play(c, pad, clock, 7)
        self.assertEqual([x for _, x in played],
                         [x for _, x in p.tune_commands(p.Tune(p.TUNE_FIND))])
        self.assertAlmostEqual(played[-1][0], 3.882, delta=0.01)
        self.assertFalse(c.finding)
        c.output(p.OUT_SCRIPT, bytes.fromhex("056300"))  # no such tune: up to the Deck
        self.assertFalse(c.finding)

    def test_audio_slots(self):
        c, pad, clock = controller()
        c.feature_write(command(p.CMD_PLAY_AUDIO, b"\x05"))
        self.assertEqual(self.play(c, pad, clock, 1), [])
        c.feature_write(command(p.CMD_SET_AUDIO_MAPPING, bytes.fromhex("ffffffff030905ffffff")))
        c.feature_write(command(p.CMD_PLAY_AUDIO, b"\x05"))
        self.assertEqual([x for _, x in self.play(c, pad, clock, 1)],
                         [x for _, x in p.tune_commands(p.Tune(9))])
        self.assertFalse(c.finding)
        c.feature_write(command(p.CMD_PLAY_AUDIO, b"\x04"))
        self.assertTrue(c.finding)
        for data in (b"", b"\x00", b"\xff"):
            c.feature_write(command(p.CMD_PLAY_AUDIO, data))

    def test_tunes_of_both_sides_play_together(self):
        c, pad, clock = controller()
        for side in (3, 4):
            c.output(p.OUT_SCRIPT, bytes((side, 6, 0)))
        self.assertEqual({x[2] for _, x in self.play(c, pad, clock, 0.05)}, {0, 1})
        c.output(p.OUT_SCRIPT, bytes((3, 6, 0)))
        c.output(p.OUT_SCRIPT, bytes((5, 7, 0)))  # both: replaces the others
        self.assertEqual({x[2] for _, x in self.play(c, pad, clock, 0.5)}, {2})

    def test_every_tune_is_playable(self):
        for number in p.TUNES:
            for pad, gain in ((0, -100), (1, 0), (2, 100)):
                times = []
                for at, x in p.tune_commands(p.Tune(number, pad, gain)):
                    self.assertEqual((x[0], x[1], x[2]), (p.CMD_HAPTIC, len(x) - 2, pad))
                    times.append(at)
                self.assertEqual(times, sorted(times))

    def test_host_turns_the_controller_off(self):
        released = []
        c, _, _ = controller(on_release=lambda: released.append(1))
        c.feature_write(command(p.CMD_TURN_OFF, b"off!"))
        self.assertEqual(released, [1])

    def test_haptic_settings_reach_the_deck(self):
        c, pad, _ = controller()
        c.feature_write(command(p.CMD_SET_SETTINGS, setting(52, -1) + setting(76, -3) + setting(45, 9)))
        c.process(PadState())
        self.assertEqual(pad.settings, ((52, -1),))
        c.feature_write(command(p.CMD_LOAD_DEFAULTS))
        c.process(PadState())
        self.assertEqual(pad.settings, ())

    def test_only_use_counts_as_activity(self):
        c, _, clock = controller()
        c.process(PadState(buttons=B.A))
        start = clock.now
        for x in (100, 900, -900):  # held button, a stick that shivers
            clock.now += 1
            c.process(PadState(buttons=B.A, lx=x))
        self.assertEqual(c.active_at, start)
        c.process(PadState(buttons=B.A, lx=9000))
        self.assertEqual(c.active_at, clock.now)

    def test_attach_detach(self):
        c, pad, _ = controller()
        pad.sample = PadState(buttons=B.X)
        c.attach()
        c.attach()
        reports = [c.next_report(1) for _ in range(20)]
        c.detach()
        c.detach()
        self.assertIn(p.REPORT_BATTERY, [r[0] for r in reports])
        self.assertIn(p.REPORT_STATE, [r[0] for r in reports])
        self.assertEqual((pad.opened, pad.closed), (1, 1))


class Identity(unittest.TestCase):
    def test_serial_format(self):
        unit, board = serials("machine")
        self.assertRegex(unit, r"^FXA99\d{8}$")
        self.assertRegex(board, r"^MXA99\d{8}$")
        self.assertEqual(serials("machine"), (unit, board))
        self.assertNotEqual(serials("other")[0], unit)
