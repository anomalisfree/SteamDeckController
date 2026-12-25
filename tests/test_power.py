import os
import tempfile
import unittest
from types import SimpleNamespace

from sdcontroller.config import Settings
from sdcontroller.power import Backlight, Dark, time_left

try:
    from sdcontroller import live, service
except ImportError:
    live = None  # needs Linux


def put(path, **values):
    os.makedirs(path, exist_ok=True)
    for name, value in values.items():
        with open(os.path.join(path, name), "w") as f:
            f.write(str(value))


class Screen(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        put(self.root + "/panel", brightness=400, max_brightness=1000)
        self.light = Backlight(self.root)
        self.now = 0.0

    def dark(self):
        return Dark(self.light, self.root + "/saved", lambda: self.now)

    def test_brightness(self):
        self.light.set(0.5)
        self.assertEqual(self.light.raw, 250)
        self.assertAlmostEqual(self.light.get(), 0.5)
        self.light.set(0)
        self.assertGreater(self.light.raw, 0)  # never black by accident

    def test_dark_lasts_only_while_it_is_asked_for(self):
        dark = self.dark()
        dark.set(True)
        self.assertEqual((self.light.raw, dark.on), (0, True))
        self.now = 3
        dark.set(True)
        self.now = 6
        dark.check()
        self.assertTrue(dark.on)
        self.now = 8
        dark.check()
        self.assertEqual((self.light.raw, dark.on), (400, False))

    def test_dark_ends_after_a_crash(self):
        self.dark().set(True)
        self.assertFalse(self.dark().on)
        self.assertEqual(self.light.raw, 400)

    def test_steam_dims_an_idle_screen_meanwhile(self):
        dark = self.dark()
        dark.set(True)
        self.light.raw = 30
        dark.set(True)
        self.assertEqual(self.light.raw, 0)
        self.light.raw = 600  # Steam noticed the touch first
        dark.set(False)
        self.assertEqual(self.light.raw, 600)

    def test_no_panel(self):
        dark = Dark(Backlight(self.root + "/none"), self.root + "/saved")
        dark.set(True)
        self.assertFalse(dark.on)

    def test_time_left(self):
        self.assertIsNone(time_left(self.root))
        put(self.root + "/BAT1", charge_now=4000, current_now=1000)
        self.assertEqual(time_left(self.root), 4)
        put(self.root + "/BAT1", current_now=0)
        self.assertIsNone(time_left(self.root))


class Choices(unittest.TestCase):
    def test_saved_and_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/new/settings.json"
            settings = Settings(path, grip="always")
            self.assertEqual((settings["grip"], settings["idle"]), ("always", 30))
            settings.set("grip", "off")
            settings.set("idle", 0)
            with self.assertRaises(ValueError):
                settings.set("idle", 7)
            again = Settings(path, grip="always")
            self.assertEqual((again["grip"], again["idle"]), ("off", 0))
            with open(path, "w") as f:
                f.write('{"idle": "x", "dim": 1, "junk": 2}')
            self.assertEqual((Settings(path)["idle"], Settings(path)["dim"]), (30, 1))


@unittest.skipUnless(live, "needs Linux")
class LiveTest(unittest.TestCase):
    def test_the_window_sees_the_controls(self):
        from sdcontroller.protocol import PadState
        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/live"
            reader = live.Reader(path)
            self.assertIsNone(reader.read())
            writer = live.Writer("nobody-here", path)
            self.assertIsNone(reader.read())  # nothing written yet
            writer.write(PadState(buttons=5, ltrigger=32767, lx=-32768, rpad_y=9))
            self.assertEqual(reader.read(), live.Live(5, 32767, lx=-32768, rpad_y=9))
            # A restarted service writes where the open window still looks.
            live.Writer("nobody-here", path).write(PadState(buttons=6))
            self.assertEqual(reader.read().buttons, 6)

    def test_turns_off_when_unused(self):
        switched = []
        fake = SimpleNamespace(
            _dark=SimpleNamespace(check=lambda: None), _settings={"idle": 15}, _mode="usb",
            _since=service.time.monotonic() - 1000, _switch=switched.append,
            _controller=SimpleNamespace(active_at=service.time.monotonic() - 100))
        service.Service._watch(fake)
        self.assertEqual(switched, [])
        fake._controller.active_at = fake._since
        service.Service._watch(fake)
        self.assertEqual(switched, ["off"])
