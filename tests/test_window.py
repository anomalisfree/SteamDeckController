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
    def view(self, device="steam", **changes):
        settings = {**{name: c[0] for name, c in CHOICES.items()}, "device": device}
        return {"mode": "off", "message": i18n.message("off"), "error": None, "connected": False,
                "busy": False, "pair": False, "focus": None, "gamepad": True, "brightness": 0.5,
                "settings": settings, "battery": (12, False, 1.5), **changes}

    def test_everything_can_be_touched(self):
        for device, own in (("steam", {"grip"}), ("switch", {"buttons"}), ("xbox", set()),
                            ("dualsense", set())):
            view = self.view(device, mode="bluetooth", pair=True)
            places = scene.targets(view)
            self.assertEqual(set(places), own | {
                "device_steam", "device_switch", "device_xbox", "device_dualsense", "start", "idle", "brightness", "dim", "dark",
                "usb", "bluetooth", "pair", "off"})
            for name, (x, y, w, h) in places.items():
                self.assertGreaterEqual(min(w, h), 33)  # room for a finger
                self.assertTrue(0 < x - w and x + w < 1280 and 0 < y - h and y + h < 800)
                for dx, dy in ((0, 0), (-w, -h), (w, h)):
                    self.assertEqual(scene.hit(x + dx, y + dy, view), name)
            self.assertIsNone(scene.hit(640, 400, view))
        few = scene.targets(self.view(brightness=None))
        self.assertFalse({"off", "pair", "dim", "dark"} & set(few))

    def test_everything_can_be_reached_with_buttons(self):
        for changes in ({}, {"mode": "usb"}, {"mode": "bluetooth", "pair": True}, {"brightness": None}):
            view = self.view(**changes)
            self.assertEqual(scene.move(None, "down", view), "usb")
            reached, new = set(), {"usb"}
            while new:
                reached |= new
                new = {scene.move(name, way, view) for name in new
                       for way in ("left", "right", "up", "down")} - reached
            self.assertEqual(reached, set(scene.targets(view)))
        self.assertEqual(scene.move("usb", "right", view), "bluetooth")
        self.assertEqual(scene.move("device_steam", "right", view), "device_xbox")
        self.assertEqual(scene.move("start", "down", view), "idle")

    def test_every_state_draws_in_every_language(self):
        import cairo
        for lang in i18n.TEXTS:
            for device, error in (("steam", None), ("switch", i18n.message("usb_unsupported")),
                                  ("xbox", None), ("dualsense", None)):
                surface = cairo.ImageSurface(cairo.Format.ARGB32, 640, 400)
                scene.window(cairo.Context(surface), 640, 400, self.view(
                    device, mode="bluetooth", message=i18n.message("bt_waiting"), error=error,
                    pair=True, focus="pair"), lang)

    def test_pro_controller_shows_what_the_console_gets(self):
        def shown(layout, **values):
            return scene.live(Live(**values), {"device": "switch", "buttons": layout})

        a = 1 << 0
        self.assertEqual(shown("labels", buttons=a), [("face", 406, -165, 1.0)])  # on the right
        self.assertEqual(shown("places", buttons=a), [("face", 338, -97, 1.0)])   # at the bottom
        self.assertEqual(shown("labels", rtrigger=5000), [])
        for device in ("xbox", "dualsense"):
            settings = {"device": device, "buttons": "labels"}
            items = scene.live(Live(buttons=0x3FFFFFFF, lx=9000, ltrigger=16384), settings)
            self.assertLessEqual({item[0] for item in items}, set(scene.SPRITES))
            self.assertIn(("pull", -352, -404, 0.5), items)
        everything = shown("labels", buttons=0x3FFFFFFF, lx=9000, ltrigger=30000)
        self.assertLessEqual({item[0] for item in everything}, set(scene.SPRITES))

    def test_slider(self):
        self.assertEqual([scene.slide(x) for x in (0, scene.SLIDER[0], 1270)], [0.0, 0.5, 1.0])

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
