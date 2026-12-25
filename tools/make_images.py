"""Renders assets/ and docs/ again after a change to scene.py. Run it on a Deck."""

import os
import sys

import cairo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sdcontroller import scene  # noqa: E402
from sdcontroller.i18n import message  # noqa: E402

scene.artwork("assets")
STATE = {"mode": "off", "message": message("off"), "error": None, "connected": False,
         "busy": False, "pair": False, "focus": "usb", "gamepad": True, "pulse": 1.0}
for name, change in (
    ("start", {}),
    ("connected", {"mode": "bluetooth", "connected": True, "focus": None, "gamepad": False,
                   "message": message("bt_connected")}),
):
    surface = cairo.ImageSurface(cairo.Format.ARGB32, scene.WIDTH, scene.HEIGHT)
    scene.window(cairo.Context(surface), scene.WIDTH, scene.HEIGHT, {**STATE, **change})
    surface.write_to_png(f"docs/{name}.png")
