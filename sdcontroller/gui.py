"""The window. While a PC is attached only the touchscreen still controls it.

It is made of ready textures: the still picture, the glow and the sprites of
the controls in use. They are drawn once and then only placed by the GPU.
"""

import math
import os
import sys
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Gio, GLib, Graphene, Gtk  # noqa: E402

from . import scene  # noqa: E402
from .client import request  # noqa: E402
from .config import CHOICES  # noqa: E402
from .deck import battery  # noqa: E402
from .gamepad import Gamepad  # noqa: E402
from .i18n import language, message  # noqa: E402
from .live import Reader  # noqa: E402
from .power import Backlight, time_left  # noqa: E402

APP_ID = "io.github.anomalisfree.SteamDeckController"
_KEYS = {Gdk.KEY_Left: "left", Gdk.KEY_Right: "right", Gdk.KEY_Up: "up", Gdk.KEY_Down: "down",
         Gdk.KEY_Return: "select", Gdk.KEY_KP_Enter: "select", Gdk.KEY_space: "select",
         Gdk.KEY_Escape: "exit"}
_ROW = ("usb", "off", "bluetooth")
_SIDES = (("grip", "start", "idle"), ("brightness", "dim", "dark"))
_FRAME_MS = 33


def move(focus, direction, pair):
    """Where the highlight goes from one control to the next."""
    if focus is None:
        return "usb"
    if focus == "pair":
        return {"up": "off", "left": "usb", "right": "bluetooth"}.get(direction, focus)
    step = {"left": -1, "right": 1}.get(direction, 0)
    for side, inner, column in ((-1, "usb", _SIDES[0]), (1, "bluetooth", _SIDES[1])):
        if focus in column:
            if step:
                return inner if step == -side else focus
            row = column.index(focus) + (1 if direction == "down" else -1)
            return column[max(0, min(2, row))]
        if focus == inner and step == side:
            return column[1]
    if direction == "down":
        return "pair" if pair else focus
    return _ROW[max(0, min(2, _ROW.index(focus) + step))]


def _texture(width, height, draw):
    surface = cairo.ImageSurface(cairo.Format.ARGB32, max(1, width), max(1, height))
    draw(cairo.Context(surface))
    surface.flush()
    return Gdk.MemoryTexture.new(
        surface.get_width(), surface.get_height(), Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
        GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())


def _rect(x, y, width, height):
    return Graphene.Rect().init(x, y, width, height)


class Canvas(Gtk.Widget):
    """Shows a view of the scene."""

    def __init__(self, lang):
        super().__init__(hexpand=True, vexpand=True)
        self._lang = lang
        self._view = self._items = self._pulse = None
        self._still = self._glow = (None, None)
        self._sprites = {}, None

    def show(self, view, items, pulse):
        """view None: a black screen."""
        if (view, items, pulse) != (self._view, self._items, self._pulse):
            self._view, self._items, self._pulse = view, items, pulse
            self.queue_draw()

    def do_snapshot(self, snapshot):
        width, height, view = self.get_width(), self.get_height(), self._view
        whole = _rect(0, 0, width, height)
        if view is None:
            black = Gdk.RGBA()
            black.parse("black")
            snapshot.append_color(black, whole)
            return
        density = self.get_scale_factor()
        size = width, height, density
        scale, left, top = scene.transform(width, height)

        def full(draw):
            def scaled(cr):
                cr.scale(density, density)
                draw(cr)
            return _texture(width * density, height * density, scaled)

        if self._still[0] != (size, view):
            self._still = (size, view), full(
                lambda cr: scene.still(cr, width, height, view, self._lang))
        snapshot.append_texture(self._still[1], whole)

        unit = scale * scene.SCALE
        x0, y0 = left + scale * scene.CENTER[0], top + scale * scene.CENTER[1]
        light = scene.light(view)
        if light[1]:
            if self._glow[0] != (size, light):
                def draw(cr):
                    cr.translate(x0, y0)
                    cr.scale(unit, unit)
                    scene.glow(cr, *light)
                self._glow = (size, light), full(draw)
            snapshot.push_opacity(self._pulse)
            snapshot.append_texture(self._glow[1], whole)
            snapshot.pop()

        if self._sprites[1] != size:
            self._sprites = {}, size
        for name, x, y, part in self._items:
            texture, dx, dy, w, h = self._sprite(name, unit, density)
            at = _rect(x0 + x * unit + dx, y0 + y * unit + dy, w, h)
            if part < 1:
                snapshot.push_clip(_rect(at.get_x(), at.get_y(), w * part, h))
            snapshot.append_texture(texture, at)
            if part < 1:
                snapshot.pop()

    def _sprite(self, name, unit, density):
        cache = self._sprites[0]
        if name not in cache:
            left, top, right, bottom, draw = scene.SPRITES[name]
            pixels = unit * density
            w, h = math.ceil((right - left) * pixels), math.ceil((bottom - top) * pixels)

            def scaled(cr):
                cr.scale(pixels, pixels)
                cr.translate(-left, -top)
                draw(cr)
            cache[name] = (_texture(w, h, scaled), left * unit, top * unit, w / density, h / density)
        return cache[name]


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Steam Deck Controller")
        self.set_default_size(1000, 625)
        self._status = {"mode": "off", "busy": False, "connected": False, "pairing": False,
                        "finding": False, "message": message("off"), "error": None, "dark": False,
                        "settings": {name: choices[0] for name, choices in CHOICES.items()}}
        self._focus = None
        self._gamepad = Gamepad()
        self._live = Reader()
        self._backlight = Backlight()
        self._brightness = None
        self._battery = 100, False, None
        self._dark = False
        self._touched = time.monotonic()
        self._timer, self._due = None, {}
        self._canvas = Canvas(language())
        self.set_child(self._canvas)
        press = Gtk.GestureClick()
        press.connect("pressed", self._pressed)
        press.connect("released", self._clicked)
        self._canvas.add_controller(press)
        drag = Gtk.GestureDrag()
        drag.connect("drag-update", self._dragged)
        self._canvas.add_controller(drag)
        press.group(drag)
        self._woke = False
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        if "gamescope" in (GLib.getenv("XDG_CURRENT_DESKTOP") or ""):
            self.fullscreen()
        self._send("status")
        status = self._status
        if status["settings"]["start"] == "last" and status["mode"] == "off" \
                and not status["busy"] and status["settings"]["last"] != "off":
            self._send("mode", mode=status["settings"]["last"])
        self._tick()

    # --- input

    def _touch(self):
        """Somebody is here. True if that only turned the screen on."""
        self._touched = time.monotonic()
        if self._dark:
            self._set_dark(False)
            return True
        return False

    def _point(self, x, y):
        scale, left, top = scene.transform(self._canvas.get_width(), self._canvas.get_height())
        return (x - left) / scale, (y - top) / scale

    def _hit(self, x, y):
        target = scene.hit(x, y, self._can_pair())
        return None if target in _SIDES[1] and self._brightness is None else target

    def _pressed(self, _gesture, _count, x, y):
        self._woke = self._touch()

    def _clicked(self, _gesture, _count, x, y):
        if self._woke:
            return
        x, y = self._point(x, y)
        self._focus = None
        target = self._hit(x, y)
        if target == "brightness":
            self._set_brightness(scene.slide(x))
        else:
            self._activate(target)
        self._show()

    def _dragged(self, gesture, dx, _dy):
        _, x, y = gesture.get_start_point()
        self._touched = time.monotonic()
        if not self._woke and self._hit(*self._point(x, y)) == "brightness":
            self._set_brightness(scene.slide(self._point(x + dx, y)[0]))
            self._show()

    def _key(self, _controller, key, _code, _state):
        action = _KEYS.get(key)
        if action:
            self._act(action)
        return bool(action)

    def _act(self, action):
        if self._touch():
            return
        if action == "exit":
            self.close()
        elif action == "select":
            if self._focus == "brightness":  # five steps, then from the start
                step = round(self._brightness * 5) % 5 + 1
                self._set_brightness(step / 5)
            else:
                self._activate(self._focus)
        else:
            focus = move(self._focus, action, self._can_pair())
            if focus not in _SIDES[1] or self._brightness is not None:
                self._focus = focus
        self._show()

    def _activate(self, target):
        if target == "pair":
            self._send("pair")
        elif target == "dark":
            self._set_dark(True)
        elif target in CHOICES:
            choices = CHOICES[target]
            value = choices[(choices.index(self._status["settings"][target]) + 1) % len(choices)]
            self._send("set", name=target, value=value)
        elif target in _ROW and not self._status["busy"] and target != self._status["mode"]:
            self._send("mode", mode=target)

    def _can_pair(self):
        status = self._status
        return status["mode"] == "bluetooth" and not (
            status["busy"] or status["pairing"] or status["connected"])

    # --- the screen

    def _set_brightness(self, level):
        try:
            self._backlight.set(level)
            self._brightness = round(self._backlight.get(), 2)
        except OSError:
            self._brightness = None

    def _set_dark(self, on):
        self._dark = on
        self._send("dark", value=on)
        self._show()

    # --- the service

    def _send(self, command, **arguments):
        try:
            answer = request(command, **arguments)
        except (OSError, ValueError) as e:
            answer = {"error": message("no_service", detail=str(e)), "dark": False}
        self._status = {**self._status, **answer}
        if self._focus == "pair" and not self._can_pair():
            self._focus = "bluetooth"

    def _every(self, name, seconds):
        now = time.monotonic()
        if now < self._due.get(name, 0):
            return False
        self._due[name] = now + seconds
        return True

    def _tick(self):
        """Look at the service and the controls, less often if nobody sees it."""
        status = self._status
        used = status["mode"] != "off" and status["connected"]
        if self._every("status", 1 if used or self._dark else 0.5):
            if self._dark:
                self._send("dark", value=True)
                # The controls were taken back, or this screen cannot go dark.
                self._dark = self._status["dark"]
                if not self._dark:
                    self._touched = time.monotonic()
            else:
                self._send("status")
        if self._status["finding"]:  # let the screen be seen
            self._touch()
        if self._every("battery", 10):
            percent, charging, _ = battery()
            hours = None if charging else time_left()
            self._battery = percent, charging, hours and round(hours * 12) / 12
        if not self._dark and self._every("brightness", 3):
            self._brightness = (round(self._backlight.get(), 2) if self._backlight.usable else None)
        if not used:
            if self._every("scan", 2):
                self._gamepad.scan()
            for action in self._gamepad.actions():
                if self.is_active():
                    self._act(action)
        minutes = self._status["settings"]["dim"]
        if used and minutes and not self._dark and self._brightness is not None \
                and self.is_active() and time.monotonic() - self._touched > minutes * 60:
            self._set_dark(True)
        self._show()
        self._timer = GLib.timeout_add(500 if self._dark else _FRAME_MS, self._tick)
        return GLib.SOURCE_REMOVE

    def _show(self):
        if self._dark:
            self._canvas.show(None, None, None)
            return
        status = self._status
        waiting = status["busy"] or status["finding"] or status["mode"] != "off" and not status["connected"]
        live = self._live.read() if status["connected"] else None
        pulse = 0.55 + 0.45 * math.sin(time.monotonic() * 3.5) if waiting else 1.0
        view = {name: status[name] for name in (
            "mode", "busy", "connected", "message", "error", "settings")}
        view.update(pair=self._can_pair(), focus=self._focus, gamepad=bool(self._gamepad),
                    battery=self._battery, brightness=self._brightness)
        self._canvas.show(view, scene.live(live) if live else [], round(pulse * 12) / 12)

    def do_close_request(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        if self._dark:
            self._set_dark(False)
        return False


def main():
    os.nice(10)  # the controls come first
    GLib.set_prgname(APP_ID)
    app = Gtk.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
    app.connect("activate", lambda app: (app.get_active_window() or Window(app)).present())
    return app.run(sys.argv[:1])
