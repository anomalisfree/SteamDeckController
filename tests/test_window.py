import unittest

try:
    from sdcontroller import gui, scene
except (ImportError, ValueError):
    gui = None  # needs GTK 4
from sdcontroller import i18n


@unittest.skipUnless(gui, "GTK is not available")
class WindowTest(unittest.TestCase):
    def test_controls_are_where_they_are_drawn(self):
        for x, y, expected in ((486, 490, "usb"), (794, 490, "bluetooth"), (640, 279, "off"),
                               (640, 652, "pair"), (640, 490, None), (20, 20, None),
                               (420, 415, "usb"), (552, 415, None), (860, 415, "bluetooth")):
            self.assertEqual(scene.hit(x, y, True), expected)
        self.assertIsNone(scene.hit(640, 652, False))

    def test_moving_the_highlight(self):
        steps = (("down", "usb"), ("right", "off"), ("right", "bluetooth"), ("right", "bluetooth"),
                 ("down", "pair"), ("up", "off"), ("left", "usb"))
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
                    "gamepad": True, "pulse": 0.5}, lang)
