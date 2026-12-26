"""Renders assets/ and docs/ again after a change to scene.py. Run it on a Deck."""

import os
import sys

import cairo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sdcontroller import scene  # noqa: E402
from sdcontroller.config import CHOICES  # noqa: E402
from sdcontroller.i18n import message  # noqa: E402
from sdcontroller.live import Live  # noqa: E402
from sdcontroller.protocol import Buttons as B  # noqa: E402

scene.artwork("assets")
STATE = {"mode": "off", "message": message("off"), "error": None, "connected": False,
         "busy": False, "pair": False, "focus": "usb", "gamepad": True, "brightness": 0.6,
         "settings": {name: choices[0] for name, choices in CHOICES.items()},
         "battery": (82, False, 6.4)}
for name, change in (
    ("start", {}),
    ("connected", {"mode": "bluetooth", "connected": True, "focus": None, "gamepad": False,
                   "message": message("bt_connected"),
                   "live": Live(B.A | B.L1 | B.LSTICK_TOUCH | B.RPAD_TOUCH | B.R4
                                | B.LGRIP_TOUCH | B.RGRIP_TOUCH,
                                rtrigger=21000, lx=-18000, ly=21000, rpad_x=9000, rpad_y=15000)}),
    ("switch", {"mode": "bluetooth", "connected": True, "focus": None, "gamepad": False,
                "settings": {**STATE["settings"], "device": "switch"},
                "message": message("sw_bt_connected"),
                "live": Live(B.A | B.L1 | B.UP | B.RSTICK_TOUCH, rtrigger=21000,
                             lx=-18000, ly=21000)}),
):
    surface = cairo.ImageSurface(cairo.Format.ARGB32, scene.WIDTH, scene.HEIGHT)
    scene.window(cairo.Context(surface), scene.WIDTH, scene.HEIGHT, {**STATE, **change})
    surface.write_to_png(f"docs/{name}.png")
