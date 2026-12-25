import math
import struct
import unittest

from sdcontroller import protocol as p, stream


def sine(freq, rate, seconds, level=0.5):
    return [round(32767 * level * math.sin(2 * math.pi * freq * i / rate))
            for i in range(round(rate * seconds))]


def pcm(values):
    return struct.pack(f"<{len(values)}h", *values)


class Notes(unittest.TestCase):
    def test_finds_the_frequency_and_loudness(self):
        for freq in (50, 160, 320, 640, 880):
            found, level = stream.note(sine(freq, 2000, 0.04))
            self.assertLess(abs(found / freq - 1), 0.06)
            self.assertAlmostEqual(level, 0, delta=1)
        self.assertEqual(stream.note(sine(200, 2000, 0.04, 1))[1], 6)
        self.assertIsNone(stream.note([0] * 80))
        self.assertIsNone(stream.note([9000] * 80))  # a constant is not a sound

    def test_low_notes_are_raised(self):
        self.assertEqual([stream.playable(f) for f in (40, 80, 109, 110, 500)],
                         [160, 160, 218, 110, 500])

    def test_codings(self):
        self.assertEqual(list(stream.decode(b"\x01\x00\xff\xff\x05", 0)), [1, -1])
        self.assertEqual(stream.decode(b"\x7f\x80", 1), [32512, -32768])
        self.assertEqual(stream.decode(b"\x00\x80\xff\x7f", 2), [-32124, 32124, 0, 0])


class Streaming(unittest.TestCase):
    def setUp(self):
        self.now, self.sent, self.flags = 0.0, [], []
        self.s = stream.Streams(self.sent.append, lambda *flag: self.flags.append(flag))

    def play(self, chunks, seconds, report=p.OUT_STREAM_DATA):
        """Feed the chunks evenly over the time, as a host does."""
        fed = 0
        for step in range(round(seconds / 0.004)):
            while fed < len(chunks) * step * 0.004 / seconds:
                self.s.output(report, chunks[fed], self.now)
                fed += 1
            self.s.tick(self.now)
            self.now += 0.004

    def freq(self, command):
        return struct.unpack_from("<H", command, 6)[0]

    def test_mono_stream_on_both_sides(self):
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 2, 1)), self.now)  # 4 kHz, 16 bit
        self.assertEqual(self.flags, [(0, 0x24), (1, 0x24)])
        data = pcm(sine(300, 4000, 1))
        self.play([bytes((2,)) + data[i:i + 62] for i in range(0, len(data), 62)], 1)
        self.assertAlmostEqual(len(self.sent), 24, delta=2)
        for command in self.sent:
            self.assertEqual(command[2], 2)
            self.assertLess(abs(self.freq(command) / 300 - 1), 0.06)

    def test_stereo_sides_are_apart(self):
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 2, 4)), self.now)  # 8 kHz, 8 bit
        left, right = (struct.pack("8000b", *(v >> 8 for v in sine(f, 8000, 1))) for f in (100, 700))
        self.play([bytes((31,)) + left[i:i + 31].ljust(31, b"\0") + right[i:i + 31].ljust(31, b"\0")
                   for i in range(0, 8000, 31)], 1, p.OUT_STREAM_STEREO)
        for pad, freq in ((0, 200), (1, 700)):  # 100 Hz is raised
            found = [self.freq(c) for c in self.sent if c[2] == pad]
            self.assertGreater(len(found), 20)
            self.assertLess(max(abs(f / freq - 1) for f in found), 0.08)

    def test_one_command_at_a_time(self):
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 2, 7)), self.now)  # 1 kHz, 8 bit
        for number, freq in ((0, 100), (1, 400)):
            data = struct.pack("60b", *(v >> 8 for v in sine(freq, 1000, 0.06)))
            self.s.output(p.OUT_STREAM_DATA, bytes((number and 1,)) + data, self.now)
        self.s.tick(self.now)
        self.assertEqual(len(self.sent), 1)
        self.s.tick(self.now)
        self.assertEqual([c[2] for c in self.sent], [0, 1])
        self.s.tick(self.now)
        self.assertEqual(len(self.sent), 2)

    def test_one_started_motor_is_enough_for_stereo(self):
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 0, 9)), self.now)  # 4 kHz, u-law
        loud = bytes((0x80 if i // 10 % 2 else 0x00) for i in range(31))
        self.play([bytes((31,)) + loud + loud] * 129, 1, p.OUT_STREAM_STEREO)
        self.assertEqual({c[2] for c in self.sent}, {2})

    def test_silence_plays_nothing_and_the_end_is_told(self):
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 3, 5)), self.now)
        self.play([b"\x3e\x03" + bytes(62)] * 64, 1, p.OUT_STREAM_PART)
        self.play([], 1)
        self.assertEqual(self.sent, [])
        self.assertEqual([f for _, f in self.flags if f & 2], [2])
        self.flags.clear()
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 3, 6)), self.now)
        self.assertEqual(self.flags, [(3, 0x24)])

    def test_refused_and_stopped(self):
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 5, 0)), self.now)  # 8 kHz on trackpads
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 0, 12)), self.now)
        self.assertEqual(self.flags, [(3, 0x10), (4, 0x10), (0, 0x10)])
        self.flags.clear()
        for _ in range(2):
            self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 0, 0)), self.now)
        self.assertEqual(self.flags, [(0, 0x24), (0, 0x40)])
        self.s.output(p.OUT_STREAM_CONFIG, bytes((1, 0, 0)), self.now)
        self.s.output(p.OUT_STREAM_DATA, bytes(63), self.now)
        self.s.tick(self.now)
        self.assertEqual(self.sent, [])

    def test_a_host_that_is_too_fast_adds_no_delay(self):
        self.s.output(p.OUT_STREAM_CONFIG, bytes((2, 0, 2)), self.now)
        for _ in range(100):
            self.s.output(p.OUT_STREAM_DATA, bytes(63), self.now)
        self.assertTrue(any(f & 1 for _, f in self.flags))
        self.assertLessEqual(self.s._actuators[0].waiting, 0.25)

    def test_garbage(self):
        for report in range(0x86, 0x8A):
            for data in (b"", b"\x02", b"\xff\xff", b"\x02\x02\xff", bytes(63), b"\xff" * 63):
                self.s.output(report, data, self.now)
        self.s.tick(self.now)
