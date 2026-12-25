"""The window. While a PC is attached only the touchscreen still controls it."""

import math
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import scene  # noqa: E402
from .client import request  # noqa: E402
from .gamepad import Gamepad  # noqa: E402
from .i18n import language, message  # noqa: E402

APP_ID = "io.github.anomalisfree.SteamDeckController"
_KEYS = {Gdk.KEY_Left: "left", Gdk.KEY_Right: "right", Gdk.KEY_Up: "up", Gdk.KEY_Down: "down",
         Gdk.KEY_Return: "select", Gdk.KEY_KP_Enter: "select", Gdk.KEY_space: "select",
         Gdk.KEY_Escape: "exit"}
_ROW = ("usb", "off", "bluetooth")


def move(focus, direction, pair):
    """Where the highlight goes from one control to the next."""
    if focus is None:
        return "usb"
    if focus == "pair":
        return {"up": "off", "left": "usb", "right": "bluetooth"}.get(direction, focus)
    if direction == "down":
        return "pair" if pair else focus
    step = {"left": -1, "right": 1}.get(direction, 0)
    return _ROW[max(0, min(2, _ROW.index(focus) + step))]


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Steam Deck Controller")
        self.set_default_size(1000, 625)
        self._lang = language()
        self._status = {"mode": "off", "busy": False, "connected": False, "pairing": False,
                        "message": message("off"), "error": None}
        self._focus = None
        self._gamepad = Gamepad()
        self._area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self._area.set_draw_func(self._draw)
        self.set_child(self._area)
        click = Gtk.GestureClick()
        click.connect("released", self._clicked)
        self._area.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        if "gamescope" in (GLib.getenv("XDG_CURRENT_DESKTOP") or ""):
            self.fullscreen()
        self._refresh()
        self._scan()
        GLib.timeout_add(500, self._refresh)
        GLib.timeout_add(2000, self._scan)
        GLib.timeout_add(40, self._tick)

    # --- input

    def _clicked(self, _gesture, _count, x, y):
        scale, left, top = scene.transform(self._area.get_width(), self._area.get_height())
        self._focus = None
        self._activate(scene.hit((x - left) / scale, (y - top) / scale, self._can_pair()))

    def _key(self, _controller, key, _code, _state):
        action = _KEYS.get(key)
        if action:
            self._act(action)
        return bool(action)

    def _act(self, action):
        if action == "exit":
            self.close()
        elif action == "select":
            self._activate(self._focus)
        else:
            self._focus = move(self._focus, action, self._can_pair())
        self._area.queue_draw()

    def _activate(self, target):
        if target == "pair":
            self._send("pair")
        elif target and not self._status["busy"] and target != self._status["mode"]:
            self._send("mode", mode=target)

    def _can_pair(self):
        status = self._status
        return status["mode"] == "bluetooth" and not (
            status["busy"] or status["pairing"] or status["connected"])

    # --- the service

    def _send(self, command, **arguments):
        try:
            answer = request(command, **arguments)
        except (OSError, ValueError) as e:
            answer = {"error": message("no_service", detail=str(e))}
        self._status = {**self._status, **answer}
        if self._focus == "pair" and not self._can_pair():
            self._focus = "bluetooth"
        self._area.queue_draw()

    def _refresh(self):
        self._send("status")
        return GLib.SOURCE_CONTINUE

    def _scan(self):
        self._gamepad.scan()
        return GLib.SOURCE_CONTINUE

    def _tick(self):
        for action in self._gamepad.actions():
            if self.is_active():
                self._act(action)
        status = self._status
        if status["busy"] or status["mode"] != "off" and not status["connected"]:
            self._area.queue_draw()
        return GLib.SOURCE_CONTINUE

    def _draw(self, _area, cr, width, height):
        scene.window(cr, width, height, {
            **self._status, "pair": self._can_pair(), "focus": self._focus,
            "gamepad": bool(self._gamepad),
            "pulse": 0.55 + 0.45 * math.sin(time.monotonic() * 3.5)}, self._lang)


def main():
    GLib.set_prgname(APP_ID)
    app = Gtk.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
    app.connect("activate", lambda app: (app.get_active_window() or Window(app)).present())
    return app.run(sys.argv[:1])
