import unittest

try:
    from sdcontroller import gui, scene
    from sdcontroller.live import Live
except (ImportError, ValueError):
    gui = None  # needs GTK 4
from sdcontroller import i18n
from sdcontroller.config import CHOICES


@unittest.skipUnless(gui, "GTK is not available")
class WindowTest(unittest.TestCase):
    def test_controls_are_where_they_are_drawn(self):
        for x, y, expected in ((486, 490, "usb"), (794, 490, "bluetooth"), (640, 279, "off"),
                               (640, 652, "pair"), (640, 490, None), (20, 20, None),
                               (420, 415, "usb"), (552, 415, None), (860, 415, "bluetooth"),
                               (60, 330, "grip"), (1152, 344, "brightness"), (1200, 510, "dark")):
            self.assertEqual(scene.hit(x, y, True), expected)
        self.assertIsNone(scene.hit(640, 652, False))

    def test_moving_the_highlight(self):
        steps = (("down", "usb"), ("right", "off"), ("right", "bluetooth"), ("right", "dim"),
                 ("down", "dark"), ("down", "dark"), ("left", "bluetooth"),
                 ("down", "pair"), ("up", "off"), ("left", "usb"),
                 ("left", "start"), ("up", "grip"), ("left", "grip"), ("right", "usb"))
        focus = None
        for direction, expected in steps:
            focus = gui.move(focus, direction, True)
            self.assertEqual(focus, expected)
        self.assertEqual(gui.move("off", "down", False), "off")

    def test_every_state_draws_in_every_language(self):
        import cairo
        for lang in i18n.TEXTS:
            for error in (None, i18n.message("usb_unsupported")):
                surface = cairo.ImageSurface(cairo.Format.ARGB32, 640, 400)
                scene.window(cairo.Context(surface), 640, 400, {
                    "mode": "bluetooth", "message": i18n.message("bt_waiting"), "error": error,
                    "connected": False, "busy": False, "pair": True, "focus": "pair",
                    "gamepad": True, "brightness": 0.5,
                    "settings": {name: c[0] for name, c in CHOICES.items()},
                    "battery": (12, False, 1.5)}, lang)

    def test_slider(self):
        self.assertEqual([scene.slide(x) for x in (0, 1152, 1270)], [0.0, 0.5, 1.0])

    def test_controls_in_use(self):
        self.assertEqual(scene.live(Live(lx=300, ry=-300)), [])  # a resting stick
        names = [item[0] for item in scene.live(Live(
            0x3FFFFFFF, 32767, 10, 32767, 0, 0, -32768, 32767, 32767, 0, 0))]
        self.assertEqual(names.count("face"), 4)
        self.assertEqual(names.count("arm"), 4)
        self.assertEqual(names.count("pull"), 1)
        self.assertLessEqual(set(names), set(scene.SPRITES))
        finger = scene.live(Live(1 << 25, lpad_x=0, lpad_y=0))
        self.assertEqual(finger, [("finger", -scene.PAD_X, scene.PAD_Y, 1.0)])
