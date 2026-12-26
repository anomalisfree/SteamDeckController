"""Everything drawn: the window and the artwork for the Steam library.

From top to bottom: which controller to be, that controller with the controls in
use, and how to connect it. The settings are on both sides. This is the same for
every controller; targets() says where everything is.

The window is one still picture plus SPRITES, small pictures that live() puts
on top of it. So the window redraws nothing while the controls move.
"""

import math

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from .config import CHOICES  # noqa: E402
from .i18n import text  # noqa: E402
from .protocol import PRESSED, Buttons as B  # noqa: E402

WIDTH, HEIGHT = 1280, 800
CENTER, SCALE = (640, 420), 0.56  # of the controller
BLUE, WHITE, GREY, RED = (0.10, 0.62, 1), (0.93, 0.95, 0.97), (0.56, 0.61, 0.67), (1, 0.45, 0.40)
PAD_X, PAD_Y, PAD_HALF, PAD_TILT = 232, 94, 120, math.radians(10)
GUIDE_Y, GUIDE_R = -222, 45
DEVICES = {"steam": "Steam Controller", "xbox": "Xbox Controller", "dualsense": "DualSense",
           "switch": "Switch Pro Controller"}

TAB_W, TAB_H, TAB_Y = 148, 34, 50        # half sizes
CARD_W, CARD_H = 122, 42
BUTTON_W, BUTTON_H, BUTTON_Y = 105, 33, 690
COLUMNS = 146, 1134
ROWS = 294, 392, 490
SLIDER = (1134, 307, 98)  # center, half length

_FACE = (("Y", 0, -1), ("B", 1, 0), ("A", 0, 1), ("X", -1, 0))


def targets(view):
    """What can be chosen: name -> center and half sizes."""
    out, settings = {}, view["settings"]
    for i, name in enumerate(DEVICES):
        x = 640 + (2 * i - len(DEVICES) + 1) * (TAB_W + 5)
        out["device_" + name] = x, TAB_Y, TAB_W, TAB_H
    own = {"steam": ("grip",), "switch": ("buttons",)}.get(settings["device"], ())
    columns = [(*own, "start", "idle")]
    if view["brightness"] is not None:
        columns.append(("brightness", "dim", "dark"))
    for x, names in zip(COLUMNS, columns):
        for y, name in zip(ROWS, names):
            out[name] = x, y, CARD_W, CARD_H
    row = ["usb", "bluetooth"] + ["pair"] * view["pair"] + ["off"] * (view["mode"] != "off")
    for i, name in enumerate(row):
        x = 640 + (2 * i - len(row) + 1) * (BUTTON_W + 9)
        out[name] = x, BUTTON_Y, BUTTON_W, BUTTON_H
    return out


def hit(x, y, view):
    """What is at a point of the 1280x800 scene."""
    for name, (cx, cy, w, h) in targets(view).items():
        if abs(x - cx) <= w + 4 and abs(y - cy) <= h + 4:
            return name
    return None


def move(focus, direction, view):
    """Where the highlight goes: to the nearest target in a direction."""
    places = targets(view)
    if focus not in places:
        return "usb"
    x0, y0, *_ = places[focus]
    dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[direction]
    best, found = None, focus
    for name, (x, y, *_) in places.items():
        ahead = (x - x0) * dx + (y - y0) * dy
        aside = abs((x - x0) * dy) + abs((y - y0) * dx)
        if ahead > 5 and (best is None or ahead + 2 * aside < best):
            best, found = ahead + 2 * aside, name
    return found


def slide(x):
    """The brightness a point of the slider stands for."""
    return max(0.0, min(1.0, (x - SLIDER[0] + SLIDER[2]) / (2 * SLIDER[2])))


# --- primitives

def _circle(cr, x, y, r):
    cr.new_sub_path()
    cr.arc(x, y, r, 0, 2 * math.pi)


def _pill(cr, x, y, half_width, r):
    cr.new_sub_path()
    cr.arc(x + half_width - r, y, r, -math.pi / 2, math.pi / 2)
    cr.arc(x - half_width + r, y, r, math.pi / 2, 3 * math.pi / 2)
    cr.close_path()


def _box(cr, x, y, half_width, half_height, r):
    cr.new_sub_path()
    for cx, cy, quarter in ((1, -1, -1), (1, 1, 0), (-1, 1, 1), (-1, -1, 2)):
        cr.arc(x + cx * (half_width - r), y + cy * (half_height - r), r,
               quarter * math.pi / 2, (quarter + 1) * math.pi / 2)
    cr.close_path()


def _gradient(x0, y0, x1, y1, *stops):
    gradient = cairo.LinearGradient(x0, y0, x1, y1)
    for offset, color in stops:
        gradient.add_color_stop_rgb(offset, *color)
    return gradient


def _glow(cr, x, y, inner, outer, color, strength):
    gradient = cairo.RadialGradient(x, y, inner, x, y, outer)
    gradient.add_color_stop_rgba(0, *color, strength)
    gradient.add_color_stop_rgba(1, *color, 0)
    cr.set_source(gradient)
    _circle(cr, x, y, outer)
    cr.fill()


def write(cr, string, x, y, size, color=WHITE, weight=400, width=None, spacing=0, align="center",
          fit=None):
    """Text centered on y, made smaller to fit a width; returns its (width, height)."""
    layout = PangoCairo.create_layout(cr)
    font = Pango.FontDescription("Noto Sans")
    font.set_absolute_size(size * Pango.SCALE)
    font.set_weight(weight)
    layout.set_font_description(font)
    if spacing:
        attributes = Pango.AttrList()
        attributes.insert(Pango.attr_letter_spacing_new(int(spacing * Pango.SCALE)))
        layout.set_attributes(attributes)
    layout.set_text(string, -1)
    if width:
        layout.set_width(int(width * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_alignment(Pango.Alignment.CENTER)
    w, h = layout.get_pixel_size()
    if fit and w > fit:
        return write(cr, string, x, y, size * fit / w * 0.99, color, weight, width, spacing, align)
    left = x - (width or w) / 2 if align == "center" else x - w if align == "right" else x
    cr.move_to(left, y - h / 2)
    cr.set_source_rgb(*color)
    PangoCairo.show_layout(cr, layout)
    cr.new_path()
    return w, h


# --- icons, 48 units wide

def _icon(cr, name, x, y, size, color):
    cr.save()
    cr.translate(x, y)
    cr.scale(size / 48, size / 48)
    cr.set_source_rgb(*color)
    cr.set_line_width(4)
    cr.set_line_cap(cairo.LineCap.ROUND)
    cr.set_line_join(cairo.LineJoin.ROUND)
    if name == "bluetooth":
        cr.move_to(-12, -11)
        for point in ((12, 11), (0, 22), (0, -22), (12, -11), (-12, 11)):
            cr.line_to(*point)
        cr.stroke()
    elif name == "usb":
        cr.move_to(0, 14)
        cr.line_to(0, -16)
        cr.move_to(0, 9)
        cr.curve_to(0, 2, -13, 4, -13, -5)
        cr.move_to(0, 3)
        cr.curve_to(0, -4, 13, -2, 13, -11)
        cr.stroke()
        _circle(cr, 0, 18, 5)
        _circle(cr, -13, -7, 4)
        cr.rectangle(9, -17, 8, 8)
        cr.move_to(0, -25)
        cr.line_to(6, -14)
        cr.line_to(-6, -14)
        cr.close_path()
        cr.fill()
    else:  # power
        cr.set_line_width(5)
        cr.arc(0, 1, 16, -math.pi / 2 + 0.75, 1.5 * math.pi - 0.75)
        cr.new_sub_path()
        cr.move_to(0, -20)
        cr.line_to(0, -3)
        cr.stroke()
    cr.restore()


# --- the controller, around its own center

_RIGHT = ((160, -394, 260, -390, 330, -380), (420, -368, 470, -330, 500, -240),
          (540, -100, 594, 60, 594, 205), (594, 330, 530, 414, 428, 414),
          (385, 414, 365, 365, 345, 322), (322, 278, 300, 268, 255, 268))


def _outline(cr, right=_RIGHT, top=-394):
    cr.new_path()
    cr.move_to(0, top)
    for curve in right:
        cr.curve_to(*curve)
    cr.line_to(-right[-1][4], right[-1][5])
    points = [(0, top)] + [(c[i], c[i + 1]) for c in right for i in (0, 2, 4)]
    points.reverse()
    for i in range(0, len(points) - 1, 3):
        cr.curve_to(*(v for x, y in points[i + 1:i + 4] for v in (-x, y)))
    cr.close_path()


def _raised(cr, y0, y1, light=0.21):
    """Fill the path as a black button lit from above."""
    cr.set_source(_gradient(0, y0, 0, y1, (0, (light, light * 1.03, light * 1.08)),
                            (1, (0.055, 0.058, 0.064))))
    cr.fill_preserve()
    cr.set_line_width(2)
    cr.set_source_rgba(1, 1, 1, 0.10)
    cr.stroke()


def _pad(cr, side):
    half = PAD_HALF
    cr.save()
    cr.translate(side * PAD_X, PAD_Y)
    cr.rotate(-side * PAD_TILT)
    _box(cr, 0, 0, half + 5, half + 5, 37)
    cr.set_source(_gradient(0, -half, 0, half, (0, (0.03, 0.033, 0.037)), (1, (0.26, 0.27, 0.29))))
    cr.fill()
    _box(cr, 0, 0, half, half, 33)
    cr.set_source(_gradient(0, -half, 0, half, (0, (0.135, 0.142, 0.155)), (1, (0.075, 0.08, 0.088))))
    cr.fill()
    cr.restore()


def _stick(cr, x, y):
    _circle(cr, x, y, 92)
    cr.set_source(_gradient(0, y - 92, 0, y + 92, (0, (0.04, 0.043, 0.048)), (1, (0.21, 0.22, 0.235))))
    cr.fill()
    _circle(cr, x, y, 81)
    cr.set_source_rgb(0.045, 0.048, 0.053)
    cr.fill()
    _circle(cr, x, y - 4, 66)
    cr.set_source(_gradient(0, y - 70, 0, y + 62, (0, (0.29, 0.30, 0.32)), (1, (0.09, 0.095, 0.105))))
    cr.fill()
    _circle(cr, x, y - 4, 53)
    cr.set_source(_gradient(0, y - 57, 0, y + 49, (0, (0.10, 0.105, 0.115)), (1, (0.21, 0.22, 0.235))))
    cr.fill()


def _bumper(cr, side):
    cr.new_path()
    cr.move_to(side * 256, -380)
    cr.curve_to(side * 262, -424, side * 300, -420, side * 340, -416)
    cr.curve_to(side * 410, -408, side * 448, -380, side * 456, -330)
    cr.close_path()


def _body(cr, outline, top, middle, bottom, bumper):
    """A controller's shadow, shoulder buttons and front."""
    cr.save()
    cr.translate(0, 14)
    outline(cr)
    cr.set_source_rgba(0, 0, 0, 0.35)
    cr.fill()
    cr.restore()
    for side in (-1, 1):
        bumper(cr, side)
        _raised(cr, -372, -240, 0.17)
    outline(cr)
    cr.set_source(_gradient(0, -338, 0, 404, (0, top), (0.5, middle), (1, bottom)))
    cr.fill()


def _edge(cr, outline):
    outline(cr)
    cr.set_line_width(3)
    cr.set_source_rgba(1, 1, 1, 0.14)
    cr.stroke()


def _dpad(cr, x, y):
    long, wide = 90, 31
    corners = ((wide, -long), (wide, -wide), (long, -wide), (long, wide), (wide, wide),
               (wide, long), (-wide, long), (-wide, wide), (-long, wide), (-long, -wide),
               (-wide, -wide), (-wide, -long))
    for dx, dy in corners:
        cr.line_to(x + dx, y + dy)
    cr.close_path()
    cr.set_line_join(cairo.LineJoin.ROUND)
    cr.set_line_width(12)
    cr.set_source_rgb(0.05, 0.053, 0.058)
    cr.stroke_preserve()
    _raised(cr, y - long, y + long)


def controller(cr, light=0.0):
    """light: how bright the round button shines, 0 to 1."""
    cr.save()
    cr.translate(0, 14)
    _outline(cr)
    cr.set_source_rgba(0, 0, 0, 0.35)
    cr.fill()
    cr.restore()
    for side in (-1, 1):  # bumpers, behind the body
        _bumper(cr, side)
        _raised(cr, -420, -330, 0.17)
    _outline(cr)
    cr.set_source(_gradient(0, -394, 0, 414, (0, (0.235, 0.245, 0.26)), (0.5, (0.155, 0.163, 0.175)),
                            (1, (0.085, 0.09, 0.10))))
    cr.fill_preserve()
    cr.set_line_width(3)
    cr.set_source_rgba(1, 1, 1, 0.14)
    cr.stroke()

    # The seam around the lower half
    cr.set_line_width(3)
    cr.set_source_rgba(0, 0, 0, 0.45)
    cr.move_to(-463, 352)
    cr.curve_to(-455, 250, -440, 130, -410, 10)
    cr.curve_to(-390, -60, -340, -94, -250, -97)
    cr.line_to(250, -97)
    cr.curve_to(340, -94, 390, -60, 410, 10)
    cr.curve_to(440, 130, 455, 250, 463, 352)
    cr.stroke()

    _pad(cr, -1)
    _pad(cr, 1)
    _stick(cr, -173, -134)
    _stick(cr, 173, -134)

    _dpad(cr, -367, -222)
    for name, dx, dy in _FACE:
        button(cr, name, 367 + dx * 68, -222 + dy * 68, 36)

    # View, Menu and Quick Access
    cr.set_line_width(4)
    for x, y, half in ((-212, -306, 38), (212, -306, 38), (0, 94, 48)):
        _pill(cr, x, y, half, 17)
        _raised(cr, y - 17, y + 17)
    cr.set_source_rgb(0.62, 0.65, 0.68)
    cr.rectangle(-226, -313, 15, 10)
    cr.rectangle(-215, -307, 17, 11)
    for i in (-1, 0, 1):
        cr.rectangle(199, -307.5 + 7 * i, 26, 3)
        cr.new_sub_path()
        cr.arc(16 * i, 94, 4, 0, 2 * math.pi)
    cr.fill()

    # Status light and the round button
    _circle(cr, 0, -312, 5)
    cr.set_source_rgb(*(0.25 + (c - 0.25) * light for c in WHITE))
    cr.fill()
    _circle(cr, 0, GUIDE_Y, GUIDE_R)
    _raised(cr, GUIDE_Y - GUIDE_R, GUIDE_Y + GUIDE_R)
    _circle(cr, 0, GUIDE_Y, GUIDE_R)
    cr.set_line_width(6)
    cr.set_source_rgb(*(0.36 + (c - 0.36) * light for c in (0.55, 0.82, 1)))
    cr.stroke()


# --- the Pro Controller, around the same center

_PRO_TOP = -338
_PRO_RIGHT = ((170, -338, 290, -338, 360, -318), (450, -292, 500, -240, 525, -150),
              (565, -10, 598, 140, 598, 250), (598, 350, 555, 404, 492, 404),
              (425, 404, 392, 340, 362, 270), (335, 208, 300, 186, 240, 186))
_PRO_FACE = (("X", 0, -1), ("A", 1, 0), ("B", 0, 1), ("Y", -1, 0))
_PRO_FACE_AT, _PRO_DPAD, _PRO_STICKS = (338, -165), (-178, 45), ((-338, -165), (178, 45))
_PRO_SMALL = {"minus": (-140, -235), "plus": (140, -235), "capture": (-80, -155), "home": (80, -155)}


def _pro_outline(cr):
    _outline(cr, _PRO_RIGHT, _PRO_TOP)


def _pro_bumper(cr, side):
    cr.new_path()
    cr.move_to(side * 190, -326)
    cr.curve_to(side * 200, -372, side * 280, -378, side * 345, -366)
    cr.curve_to(side * 430, -350, side * 490, -300, side * 512, -215)
    cr.close_path()


def pro_controller(cr, player=False):
    """player: whether the light of the first player is on."""
    _body(cr, _pro_outline, (0.215, 0.22, 0.23), (0.135, 0.14, 0.148), (0.075, 0.078, 0.085),
          _pro_bumper)
    cr.save()  # the grips are of another, lighter material
    _pro_outline(cr)
    cr.clip()
    for side in (-1, 1):
        cr.move_to(side * 700, -150)
        cr.line_to(side * 522, -150)
        cr.curve_to(side * 468, 0, side * 420, 130, side * 352, 252)
        cr.line_to(side * 352, 500)
        cr.line_to(side * 700, 500)
        cr.close_path()
        cr.set_source(_gradient(0, -150, 0, 404, (0, (0.27, 0.275, 0.285)), (1, (0.15, 0.154, 0.162))))
        cr.fill_preserve()
        cr.set_line_width(5)
        cr.set_source_rgba(0, 0, 0, 0.5)
        cr.stroke()
    cr.restore()
    _edge(cr, _pro_outline)

    for x, y in _PRO_STICKS:
        _stick(cr, x, y)
    _dpad(cr, *_PRO_DPAD)
    for name, dx, dy in _PRO_FACE:
        button(cr, name, _PRO_FACE_AT[0] + dx * 68, _PRO_FACE_AT[1] + dy * 68, 36)

    for name, (x, y) in _PRO_SMALL.items():
        if name == "capture":
            _box(cr, x, y, 21, 21, 6)
        else:
            _circle(cr, x, y, 26 if name == "home" else 22)
        _raised(cr, y - 24, y + 24)
    cr.set_source_rgb(0.62, 0.65, 0.68)
    for name in ("minus", "plus"):
        x, y = _PRO_SMALL[name]
        cr.rectangle(x - 11, y - 2, 22, 4)
        if name == "plus":
            cr.rectangle(x - 2, y - 11, 4, 22)
    cr.fill()
    cr.set_line_width(4)
    cr.set_line_cap(cairo.LineCap.BUTT)
    _circle(cr, *_PRO_SMALL["capture"], 9)
    cr.stroke()
    x, y = _PRO_SMALL["home"]
    cr.set_line_join(cairo.LineJoin.ROUND)
    for dx, dy in ((-13, 1), (0, -11), (13, 1), (9, 1), (9, 11), (-9, 11), (-9, 1)):
        cr.line_to(x + dx, y + dy)
    cr.close_path()
    cr.fill()
    for i in range(4):
        cr.rectangle(-41 + 24 * i, 158, 10, 10)
        cr.set_source_rgb(*((0.45, 0.95, 0.45) if player and not i else (0.27, 0.28, 0.30)))
        cr.fill()


# --- the Xbox controller

_XBOX_RIGHT = ((130, -330, 225, -350, 320, -336), (430, -318, 490, -250, 520, -140),
               (560, 0, 600, 140, 600, 250), (600, 350, 545, 404, 480, 395),
               (420, 385, 392, 290, 335, 228), (295, 190, 250, 178, 180, 178))
_XBOX_FACE_AT, _XBOX_DPAD, _XBOX_STICKS = (338, -150), (-172, 48), ((-338, -150), (172, 48))
_XBOX_SMALL = {"view": (-78, -140), "menu": (78, -140), "share": (0, -88)}
_XBOX_GUIDE = 0, -238
_XBOX_COLORS = {"A": (0.45, 0.80, 0.35), "B": (0.92, 0.36, 0.32), "X": (0.35, 0.62, 0.95),
                "Y": (0.95, 0.78, 0.30)}


def _xbox_outline(cr):
    _outline(cr, _XBOX_RIGHT, -330)


def xbox_controller(cr, on=False):
    _body(cr, _xbox_outline, (0.20, 0.205, 0.21), (0.125, 0.128, 0.133), (0.07, 0.072, 0.076),
          _pro_bumper)
    _edge(cr, _xbox_outline)
    for x, y in _XBOX_STICKS:
        _stick(cr, x, y)
    _circle(cr, *_XBOX_DPAD, 104)
    _raised(cr, _XBOX_DPAD[1] - 104, _XBOX_DPAD[1] + 104, 0.13)
    _dpad(cr, *_XBOX_DPAD)
    for name, dx, dy in _FACE:
        button(cr, name, _XBOX_FACE_AT[0] + dx * 68, _XBOX_FACE_AT[1] + dy * 68, 36,
               _XBOX_COLORS[name])
    x, y = _XBOX_GUIDE
    _circle(cr, x, y, GUIDE_R)
    _raised(cr, y - GUIDE_R, y + GUIDE_R)
    cr.set_line_width(9)
    cr.set_line_cap(cairo.LineCap.ROUND)
    cr.set_source_rgb(*(WHITE if on else (0.50, 0.52, 0.55)))
    for side in (-1, 1):
        cr.move_to(x - side * 17, y - 19)
        cr.curve_to(x - side * 4, y - 9, x + side * 12, y + 8, x + side * 19, y + 21)
    cr.stroke()
    for name in ("view", "menu"):
        x, y = _XBOX_SMALL[name]
        _circle(cr, x, y, 22)
        _raised(cr, y - 22, y + 22)
    cr.set_line_width(3)
    cr.set_line_cap(cairo.LineCap.BUTT)
    cr.set_source_rgb(0.62, 0.65, 0.68)
    x, y = _XBOX_SMALL["view"]
    cr.rectangle(x - 10, y - 8, 13, 11)
    cr.rectangle(x - 3, y - 2, 13, 11)
    x, y = _XBOX_SMALL["menu"]
    for dy in (-7, 0, 7):
        cr.move_to(x - 10, y + dy)
        cr.line_to(x + 10, y + dy)
    cr.stroke()
    x, y = _XBOX_SMALL["share"]
    _pill(cr, x, y, 24, 12)
    _raised(cr, y - 12, y + 12)


# --- the DualSense

_DS_RIGHT = ((200, -330, 330, -338, 400, -320), (480, -300, 515, -250, 535, -170),
             (570, -20, 610, 140, 605, 270), (600, 365, 545, 410, 490, 395),
             (430, 375, 398, 285, 345, 205), (318, 165, 280, 150, 200, 150))
_DS_FACE_AT, _DS_DPAD, _DS_STICKS = (372, -158), (-372, -158), ((-172, 28), (172, 28))
_DS_SMALL = {"create": (-240, -268), "options": (240, -268), "ps": (0, 25), "mute": (0, 92)}
_DS_TOUCHPAD = 0, -205, 205, 100  # center, half sizes
_DS_COLORS = {"Y": (0.25, 0.70, 0.60), "B": (0.86, 0.35, 0.38), "A": (0.38, 0.52, 0.86),
              "X": (0.80, 0.45, 0.70)}


def _ds_outline(cr):
    _outline(cr, _DS_RIGHT, -330)


def _white(cr, y0, y1):
    """Fill the path as a white button on a white controller."""
    cr.set_source(_gradient(0, y0, 0, y1, (0, (0.93, 0.94, 0.95)), (1, (0.76, 0.77, 0.79))))
    cr.fill_preserve()
    cr.set_line_width(3)
    cr.set_source_rgba(0, 0, 0, 0.28)
    cr.stroke()


def dualsense(cr, on=False):
    _body(cr, _ds_outline, (0.88, 0.89, 0.90), (0.78, 0.79, 0.81), (0.58, 0.59, 0.62), _pro_bumper)
    cr.save()  # the black part around the sticks
    _ds_outline(cr)
    cr.clip()
    cr.move_to(-230, -112)
    cr.line_to(230, -112)
    cr.curve_to(290, -90, 300, 80, 365, 240)
    cr.line_to(-365, 240)
    cr.curve_to(-300, 80, -290, -90, -230, -112)
    cr.close_path()
    cr.set_source(_gradient(0, -112, 0, 200, (0, (0.13, 0.133, 0.14)), (1, (0.06, 0.062, 0.068))))
    cr.fill()
    cr.restore()
    _edge(cr, _ds_outline)
    x, y, w, h = _DS_TOUCHPAD
    _box(cr, x, y, w + 9, h + 9, 34)
    cr.set_source_rgb(*(BLUE if on else (0.50, 0.51, 0.54)))
    cr.fill()
    _box(cr, x, y, w, h, 26)
    _white(cr, y - h, y + h)
    for x, y in _DS_STICKS:
        _stick(cr, x, y)
    for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
        x, y = _DS_DPAD[0] + dx * 60, _DS_DPAD[1] + dy * 60
        _box(cr, x, y, 28, 28, 9)
        _white(cr, y - 28, y + 28)
    for name, dx, dy in _FACE:
        x, y = _DS_FACE_AT[0] + dx * 68, _DS_FACE_AT[1] + dy * 68
        _circle(cr, x, y, 34)
        _white(cr, y - 34, y + 34)
        cr.set_line_width(4.5)
        cr.set_line_join(cairo.LineJoin.MITER)
        cr.set_line_cap(cairo.LineCap.BUTT)
        cr.set_source_rgb(*_DS_COLORS[name])
        if name == "B":
            _circle(cr, x, y, 14)
        elif name == "X":
            cr.rectangle(x - 13, y - 13, 26, 26)
        elif name == "Y":
            for px, py in ((0, -17), (16, 11), (-16, 11)):
                cr.line_to(x + px, y + py)
            cr.close_path()
        else:
            for side in (-1, 1):
                cr.move_to(x - side * 13, y - 13)
                cr.line_to(x + side * 13, y + 13)
        cr.stroke()
    for name in ("create", "options"):
        x, y = _DS_SMALL[name]
        _box(cr, x, y, 9, 21, 9)
        _white(cr, y - 21, y + 21)
    x, y = _DS_SMALL["ps"]
    _circle(cr, x, y, 26)
    _raised(cr, y - 26, y + 26)
    write(cr, "PS", x, y, 22, WHITE if on else (0.62, 0.65, 0.68), 800)
    x, y = _DS_SMALL["mute"]
    _pill(cr, x, y, 24, 12)
    _raised(cr, y - 12, y + 12)


def guide_glow(cr, light=1.0):
    """The light around the round button of the Steam Controller."""
    cr.save()
    cr.rectangle(-200, GUIDE_Y - 200, 400, 400)
    _circle(cr, 0, GUIDE_Y, GUIDE_R + 2)
    cr.set_fill_rule(cairo.FillRule.EVEN_ODD)
    cr.clip()
    cr.set_fill_rule(cairo.FillRule.WINDING)
    _glow(cr, 0, GUIDE_Y, GUIDE_R * 0.8, GUIDE_R * 2.2, BLUE, 0.8 * light)
    cr.restore()


def glow(cr, place=None):
    """The light around the button of the connection that is on, in the scene."""
    if not place:
        return
    x, y, w, h = place
    cr.save()
    cr.rectangle(0, 0, WIDTH, HEIGHT)
    _box(cr, x, y, w + 2, h + 2, 18)
    cr.set_fill_rule(cairo.FillRule.EVEN_ODD)
    cr.clip()
    for i in range(9):
        _box(cr, x, y, w, h, 16)
        cr.set_line_width(5 + 4 * i)
        cr.set_source_rgba(*BLUE, 0.09)
        cr.stroke()
    cr.restore()


# --- the controls in use: small pictures around their own origin

def _lit(cr):
    """Light up the path."""
    cr.set_source_rgba(*BLUE, 0.42)
    cr.fill_preserve()
    cr.set_line_width(5)
    cr.set_source_rgb(0.55, 0.82, 1)
    cr.stroke()


def _disc(r):
    def draw(cr):
        _circle(cr, 0, 0, r)
        _lit(cr)
    return -r - 4, -r - 4, r + 4, r + 4, draw


def _bar(half):
    def draw(cr):
        _pill(cr, 0, 0, half, 17)
        _lit(cr)
    return -half - 4, -21, half + 4, 21, draw


def _arm(cr):
    _box(cr, 0, 0, 28, 28, 5)
    _lit(cr)


def _well(cr):
    _circle(cr, 0, 0, 82)
    cr.set_source_rgb(0.045, 0.048, 0.053)
    cr.fill()


def _cap(ring, fill):
    def draw(cr):
        cr.save()
        cr.translate(0, 4)
        _circle(cr, 0, -4, 66)
        cr.set_source(_gradient(0, -70, 0, 62, (0, (0.29, 0.30, 0.32)), (1, (0.09, 0.095, 0.105))))
        cr.fill()
        _circle(cr, 0, -4, 53)
        cr.set_source(_gradient(0, -57, 0, 49, (0, (0.10, 0.105, 0.115)), (1, (0.21, 0.22, 0.235))))
        cr.fill()
        if fill:
            _circle(cr, 0, -4, 60)
            _lit(cr)
        elif ring:
            _circle(cr, 0, -4, 60)
            cr.set_line_width(6)
            cr.set_source_rgb(*BLUE)
            cr.stroke()
        cr.restore()
    return -70, -70, 70, 70, draw


def _finger(strong):
    def draw(cr):
        _glow(cr, 0, 0, 0, 44, BLUE, 1.0 if strong else 0.6)
        _circle(cr, 0, 0, 22 if strong else 14)
        cr.set_source_rgb(*(WHITE if strong else (0.55, 0.82, 1)))
        cr.fill()
    return -46, -46, 46, 46, draw


def _shoulder(side, outline, bumper):
    def draw(cr):
        cr.save()
        outline(cr)  # the body stays in front
        cr.rectangle(-700, -500, 1400, 1000)
        cr.set_fill_rule(cairo.FillRule.EVEN_ODD)
        cr.clip()
        bumper(cr, side)
        _lit(cr)
        cr.restore()
    return (min(side * 185, side * 518), -428, max(side * 185, side * 518), -210, draw)


def _square(cr):
    _box(cr, 0, 0, 21, 21, 6)
    _lit(cr)


def _slim(w, h):
    def draw(cr):
        _box(cr, 0, 0, w, h, min(w, h))
        _lit(cr)
    return -w - 4, -h - 4, w + 4, h + 4, draw


def _grip(side):
    def draw(cr):
        cr.move_to(side * 535, -112)
        cr.curve_to(side * 562, -10, side * 582, 110, side * 582, 205)
        cr.curve_to(side * 582, 290, side * 548, 352, side * 500, 382)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.set_line_width(10)
        cr.set_source_rgba(*BLUE, 0.9)
        cr.stroke()
    return (min(side * 490, side * 592), -122, max(side * 490, side * 592), 392, draw)


def _pull(cr):
    _pill(cr, 0, 0, TRIGGER[2], 8)
    cr.set_source_rgb(*BLUE)
    cr.fill()


TRIGGER = (352, -450, 100)  # center, half length
_BACK = ((B.L4, "L4", -1, 120), (B.L5, "L5", -1, 190), (B.R4, "R4", 1, 120), (B.R5, "R5", 1, 190))

SPRITES = {  # name: left, top, right, bottom, how to draw it
    "face": _disc(36), "guide": _disc(GUIDE_R), "arm": (-32, -32, 32, 32, _arm),
    "bar": _bar(38), "wide": _bar(48), "back": _bar(38), "well": (-84, -84, 84, 84, _well),
    "cap": _cap(False, False), "cap_touch": _cap(True, False), "cap_click": _cap(True, True),
    "finger": _finger(False), "finger_click": _finger(True),
    "shoulder_l": _shoulder(-1, _outline, _bumper), "shoulder_r": _shoulder(1, _outline, _bumper),
    "pro_shoulder_l": _shoulder(-1, _pro_outline, _pro_bumper),
    "pro_shoulder_r": _shoulder(1, _pro_outline, _pro_bumper),
    "xbox_shoulder_l": _shoulder(-1, _xbox_outline, _pro_bumper),
    "xbox_shoulder_r": _shoulder(1, _xbox_outline, _pro_bumper),
    "ds_shoulder_l": _shoulder(-1, _ds_outline, _pro_bumper),
    "ds_shoulder_r": _shoulder(1, _ds_outline, _pro_bumper),
    "flat": _slim(24, 12), "upright": _slim(9, 21),
    "small": _disc(22), "home": _disc(26), "capture": (-25, -25, 25, 25, _square),
    "grip_l": _grip(-1), "grip_r": _grip(1), "pull": (-102, -10, 102, 10, _pull),
}
_PRESSED = (
    *((getattr(B, name), "face", 367 + dx * 68, -222 + dy * 68) for name, dx, dy in _FACE),
    (B.UP, "arm", -367, -282), (B.DOWN, "arm", -367, -162),
    (B.LEFT, "arm", -427, -222), (B.RIGHT, "arm", -307, -222),
    (B.VIEW, "bar", -212, -306), (B.MENU, "bar", 212, -306), (B.QAM, "wide", 0, 94),
    (B.STEAM, "guide", 0, GUIDE_Y), (B.L1, "shoulder_l", 0, 0), (B.R1, "shoulder_r", 0, 0),
    (B.LGRIP_TOUCH, "grip_l", 0, 0), (B.RGRIP_TOUCH, "grip_r", 0, 0),
    *((bit, "back", side * 522, y) for bit, _, side, y in _BACK),
)


def _arms(x, y):
    return tuple((bit, "arm", x + dx * 60, y + dy * 60) for bit, dx, dy in (
        (B.UP, 0, -1), (B.DOWN, 0, 1), (B.LEFT, -1, 0), (B.RIGHT, 1, 0)))


# The other controllers: buttons, center of A, B, X and Y, sticks, whether triggers are analog
_LOOKS = {
    "switch": ((
        *_arms(*_PRO_DPAD), (B.VIEW, "small", *_PRO_SMALL["minus"]),
        (B.MENU, "small", *_PRO_SMALL["plus"]), (B.QAM, "capture", *_PRO_SMALL["capture"]),
        (B.STEAM, "home", *_PRO_SMALL["home"]),
        (B.L1, "pro_shoulder_l", 0, 0), (B.R1, "pro_shoulder_r", 0, 0),
    ), _PRO_FACE_AT, _PRO_STICKS, False),
    "xbox": ((
        *_arms(*_XBOX_DPAD), (B.VIEW, "small", *_XBOX_SMALL["view"]),
        (B.MENU, "small", *_XBOX_SMALL["menu"]), (B.QAM, "flat", *_XBOX_SMALL["share"]),
        (B.STEAM, "guide", *_XBOX_GUIDE),
        (B.L1, "xbox_shoulder_l", 0, 0), (B.R1, "xbox_shoulder_r", 0, 0),
    ), _XBOX_FACE_AT, _XBOX_STICKS, True),
    "dualsense": ((
        *_arms(*_DS_DPAD), (B.VIEW, "upright", *_DS_SMALL["create"]),
        (B.MENU, "upright", *_DS_SMALL["options"]), (B.QAM, "flat", *_DS_SMALL["mute"]),
        (B.STEAM, "home", *_DS_SMALL["ps"]),
        (B.L1, "ds_shoulder_l", 0, 0), (B.R1, "ds_shoulder_r", 0, 0),
    ), _DS_FACE_AT, _DS_STICKS, True),
}
_OTHER_TRIGGER = -404


def _caps(state, places):
    """The sticks where they are, if they are used."""
    items = []
    for (left, top), x, y, touch, click in (
            (places[0], state.lx, state.ly, B.LSTICK_TOUCH, B.L3),
            (places[1], state.rx, state.ry, B.RSTICK_TOUCH, B.R3)):
        name = ("cap_click" if state.buttons & click
                else "cap_touch" if state.buttons & touch else "cap")
        dx, dy = round(x / 32767 * 26), round(-y / 32767 * 26)
        if name != "cap" or abs(dx) > 1 or abs(dy) > 1:
            items.append(("well", left, top, 1.0))
            items.append((name, left + dx, top - 4 + dy, 1.0))
    return items


def _other_live(state, settings):
    """The same for the other controllers: what the host is told, so A may be another button."""
    device = settings["device"]
    buttons, (left, top), sticks, analog = _LOOKS[device]
    items = [(name, x, y, 1.0) for bit, name, x, y in buttons if state.buttons & bit]
    face = _PRO_FACE if device == "switch" and settings["buttons"] == "labels" else _FACE
    for name, dx, dy in face:
        if state.buttons & getattr(B, name):
            items.append(("face", left + dx * 68, top + dy * 68, 1.0))
    for side, pull, click in ((-1, state.ltrigger, B.L2), (1, state.rtrigger, B.R2)):
        part = round(pull / 32767 * 50) / 50 if analog else float(
            pull > PRESSED or bool(state.buttons & click))
        if part > 0:
            items.append(("pull", side * TRIGGER[0], _OTHER_TRIGGER, part))
    if device == "dualsense":  # each trackpad is one half of the touchpad
        x, y, w, h = _DS_TOUCHPAD
        for side, px, py, touch, click in (
                (-1, state.lpad_x, state.lpad_y, B.LPAD_TOUCH, B.LPAD_CLICK),
                (1, state.rpad_x, state.rpad_y, B.RPAD_TOUCH, B.RPAD_CLICK)):
            if state.buttons & (touch | click):
                items.append(("finger_click" if state.buttons & click else "finger",
                              round(x + side * w / 2 + px / 32767 * (w / 2 - 14)),
                              round(y - py / 32767 * (h - 14)), 1.0))
    return items + _caps(state, sticks)


def live(state, settings=None):
    """Where each sprite goes for a live.Live, as (name, x, y, visible part) tuples."""
    if settings and settings["device"] != "steam":
        return _other_live(state, settings)
    items = [(name, x, y, 1.0) for bit, name, x, y in _PRESSED if state.buttons & bit]
    for side, pull in ((-1, state.ltrigger), (1, state.rtrigger)):
        part = round(pull / 32767 * 50) / 50
        if part > 0:
            items.append(("pull", side * TRIGGER[0], TRIGGER[1], part))
    items += _caps(state, ((-173, -134), (173, -134)))
    for side, x, y, touch, click in (
            (-1, state.lpad_x, state.lpad_y, B.LPAD_TOUCH, B.LPAD_CLICK),
            (1, state.rpad_x, state.rpad_y, B.RPAD_TOUCH, B.RPAD_CLICK)):
        if state.buttons & (touch | click):
            x, y, a = x / 32767 * (PAD_HALF - 14), -y / 32767 * (PAD_HALF - 14), -side * PAD_TILT
            items.append(("finger_click" if state.buttons & click else "finger",
                          round(side * PAD_X + x * math.cos(a) - y * math.sin(a)),
                          round(PAD_Y + x * math.sin(a) + y * math.cos(a)), 1.0))
    return items


def button(cr, name, x, y, r, color=(0.80, 0.83, 0.86)):
    _circle(cr, x, y, r)
    _raised(cr, y - r, y + r)
    write(cr, name, x, y, r * 1.15, color, 700)


def background(cr, width, height):
    cr.set_source_rgb(0.043, 0.051, 0.067)
    cr.paint()
    gradient = cairo.RadialGradient(width / 2, height * 0.42, 0, width / 2, height * 0.42,
                                    max(width, height) * 0.62)
    gradient.add_color_stop_rgb(0, 0.145, 0.19, 0.25)
    gradient.add_color_stop_rgb(1, 0.043, 0.051, 0.067)
    cr.set_source(gradient)
    cr.paint()


# --- the window

def transform(width, height):
    """Scale and offset that fit the scene into a window."""
    scale = min(width / WIDTH, height / HEIGHT)
    return scale, (width - WIDTH * scale) / 2, (height - HEIGHT * scale) / 2


def _frame(cr, place, radius, focused, fill=(1, 1, 1, 0.055), edge=(*WHITE, 0.10)):
    """The same outline for everything that can be chosen."""
    _box(cr, *place, radius)
    cr.set_source_rgba(*fill)
    cr.fill_preserve()
    cr.set_line_width(3 if focused else 2)
    cr.set_source_rgba(*((*WHITE, 0.95) if focused else edge))
    cr.stroke()


def _tabs(cr, places, view, lang):
    """Which controller to be."""
    for name in DEVICES:
        place = x, y, w, h = places["device_" + name]
        chosen = view["settings"]["device"] == name
        _frame(cr, place, 18, view["focus"] == "device_" + name,
               (*BLUE, 0.20) if chosen else (1, 1, 1, 0.04),
               (*BLUE, 1) if chosen else (*WHITE, 0.10))
        color = WHITE if chosen else GREY
        cr.save()  # the controller's silhouette
        cr.translate(x - w + 42, y)
        cr.scale(0.046, 0.046)
        outline, sticks = {"steam": (_outline, ((-190, -140), (190, -140))),
                           "xbox": (_xbox_outline, _XBOX_STICKS),
                           "dualsense": (_ds_outline, ((-172, 0), (172, 0))),
                           "switch": (_pro_outline, _PRO_STICKS)}[name]
        outline(cr)
        cr.set_source_rgb(*(BLUE if chosen else GREY))
        cr.fill()
        cr.set_source_rgb(0.07, 0.10, 0.14)
        for cx, cy in sticks:
            _circle(cr, cx, cy, 90)
            cr.fill()
        cr.restore()
        room = 2 * w - 92
        write(cr, DEVICES[name], x - w + 80, y - 10, 18, color, 700,
              align="left", fit=room)
        write(cr, text("ui_for_switch" if name == "switch" else "ui_for_steam", lang), x - w + 80, y + 13, 14,
              (0.62, 0.80, 0.95) if chosen else GREY, 500, align="left", fit=room)


def _connections(cr, places, view, lang):
    """How to connect, and the end of it."""
    mode = view["mode"]
    pair = "ui_pair_switch" if view["settings"]["device"] == "switch" else "ui_pair"
    for name, label in (("usb", text("ui_usb", lang)), ("bluetooth", "Bluetooth"),
                        ("pair", text(pair, lang)), ("off", text("ui_off", lang))):
        if name not in places:
            continue
        place = x, y, w, h = places[name]
        on = mode == name
        _frame(cr, place, 16, view["focus"] == name,
               (0.10, 0.20, 0.30, 1) if on else (0.135, 0.16, 0.195, 1),
               (*BLUE, 1) if on else (*WHITE, 0.16))
        if name == "pair":
            write(cr, label, x, y, 17, WHITE, 600, width=2 * w - 20)
            continue
        _icon(cr, name, x - w + 34, y, 34, BLUE if on else WHITE)
        write(cr, label, x + 20, y, 19, WHITE, 600, fit=2 * w - 76)


def _card(cr, places, name, label, value, view, note=None):
    """A setting. The dots show how many choices there are, and which one is taken."""
    if name not in places:
        return
    place = x, y, w, _ = places[name]
    _frame(cr, place, 14, view["focus"] == name)
    room = w * 2 - 24
    if note:
        write(cr, label, x, y - 9, 18, WHITE, 600, fit=room)
        write(cr, note, x, y + 16, 14, GREY, 500, fit=room)
        return
    write(cr, label, x, y - 21, 14, GREY, 500, fit=room)
    if value:
        write(cr, value, x, y + 3, 18, WHITE, 600, fit=room)
        choices = CHOICES[name]
        for i, choice in enumerate(choices):
            _circle(cr, x + (2 * i - len(choices) + 1) * 6, y + 26, 3)
            cr.set_source_rgb(*(BLUE if choice == view["settings"][name] else (0.30, 0.33, 0.37)))
            cr.fill()


def _side(cr, places, view, lang):
    """The settings on both sides and the battery."""
    chosen = view["settings"]
    minutes = {name: text("ui_minutes", lang, n=chosen[name]) if chosen[name]
               else text("ui_never", lang) for name in ("idle", "dim")}
    for x, title in zip(COLUMNS, ("ui_settings", "ui_screen")):
        if x == COLUMNS[0] or "dim" in places:
            write(cr, text(title, lang), x, 232, 16, GREY, 700, fit=CARD_W * 2)
    for name in ("grip", "buttons", "start"):
        _card(cr, places, name, text(f"ui_{name}", lang), text(f"ui_{name}_{chosen[name]}", lang), view)
    _card(cr, places, "idle", text("ui_idle", lang), minutes["idle"], view)
    _card(cr, places, "brightness", text("ui_brightness", lang), "", view)
    if "brightness" in places:
        x, y, half = SLIDER
        knob = x - half + 2 * half * view["brightness"]
        for right, color in ((x + half, (0.23, 0.25, 0.28)), (knob, BLUE)):
            cr.set_line_width(8)
            cr.set_line_cap(cairo.LineCap.ROUND)
            cr.move_to(x - half, y)
            cr.line_to(max(right, x - half + 0.1), y)
            cr.set_source_rgb(*color)
            cr.stroke()
        cr.set_line_cap(cairo.LineCap.BUTT)
        _circle(cr, knob, y, 10)
        cr.set_source_rgb(*WHITE)
        cr.fill()
    _card(cr, places, "dim", text("ui_dim", lang), minutes["dim"], view)
    _card(cr, places, "dark", text("ui_dark", lang), None, view, note=text("ui_wake", lang))

    percent, charging, hours = view["battery"]
    color = RED if percent <= 15 and not charging else WHITE
    cr.save()
    cr.translate(0, 722)
    _box(cr, 1226, 42, 20, 10, 4)
    cr.set_line_width(2)
    cr.set_source_rgb(*color)
    cr.stroke()
    cr.rectangle(1248, 38, 3, 8)
    cr.rectangle(1209, 35, 34 * percent / 100, 14)
    cr.fill()
    if charging:
        for points in ((1229, 31), (1219, 44), (1226, 44), (1223, 53), (1233, 40), (1226, 40)):
            cr.line_to(*points)
        cr.close_path()
        cr.set_source_rgb(0.05, 0.06, 0.08)
        cr.set_line_width(3)
        cr.stroke_preserve()
        cr.set_source_rgb(1, 0.85, 0.3)
        cr.fill()
    left = 1196 - write(cr, f"{percent}%", 1196, 42, 20, color, 700, align="right")[0]
    if hours is not None and not charging:
        whole, rest = divmod(round(hours * 60), 60)
        write(cr, text("ui_left", lang, h=whole, m=rest), left - 14, 42, 16, GREY, 500, align="right")
    cr.restore()


def _to_controller(cr):
    cr.translate(*CENTER)
    cr.scale(SCALE, SCALE)


def light(view):
    """The arguments of glow()."""
    return (targets(view)[view["mode"]] if view["mode"] != "off" else None,)


def window(cr, width, height, view, lang="en"):
    """The whole window at once, for pictures of it; the window itself keeps the layers."""
    still(cr, width, height, view, lang)
    scale, x, y = transform(width, height)
    cr.save()
    cr.translate(x, y)
    cr.scale(scale, scale)
    glow(cr, *light(view))
    _to_controller(cr)
    for name, x, y, part in live(view["live"], view["settings"]) if view.get("live") else ():
        left, top, right, bottom, draw = SPRITES[name]
        cr.save()
        cr.translate(x, y)
        cr.rectangle(left, top, (right - left) * part, bottom - top)
        cr.clip()
        draw(cr)
        cr.restore()
    cr.restore()


def still(cr, width, height, view, lang="en"):
    """Everything that does not move. view: mode, message, error, connected, busy, pair, focus,
    gamepad, settings, brightness, battery."""
    cr.save()
    background(cr, width, height)
    scale, x, y = transform(width, height)
    cr.translate(x, y)
    cr.scale(scale, scale)
    places, connected = targets(view), view["connected"]
    _tabs(cr, places, view, lang)
    if view["error"]:
        write(cr, text(view["error"], lang), 640, 124, 22, RED, 600, width=1160)
    else:
        idle = view["mode"] == "off" and not view["busy"]
        write(cr, text("ui_choose" if idle else view["message"], lang), 640, 124, 27,
              BLUE if connected else WHITE, 700, fit=1160)

    cr.save()
    _to_controller(cr)
    device = view["settings"]["device"]
    if device != "steam":
        {"switch": pro_controller, "xbox": xbox_controller, "dualsense": dualsense}[device](
            cr, connected)
    else:
        controller(cr, 1.0 if connected else 0.0)
        write(cr, "STEAM", 0, GUIDE_Y, 19, (0.80, 0.83, 0.86), 800)
        if connected:
            guide_glow(cr)
    if connected:  # what the front does not show: triggers and the buttons on the back
        for side in (-1, 1):
            _pill(cr, side * TRIGGER[0], TRIGGER[1] if device == "steam" else _OTHER_TRIGGER, TRIGGER[2], 8)
            cr.set_source_rgb(0.20, 0.22, 0.25)
            cr.fill()
        for _, name, side, y in _BACK if device == "steam" else ():
            _pill(cr, side * 522, y, 38, 17)
            cr.set_line_width(2)
            cr.set_source_rgba(1, 1, 1, 0.16)
            cr.stroke()
            write(cr, name, side * 522, y, 20, GREY, 600)
    cr.restore()

    _connections(cr, places, view, lang)
    if view["mode"] != "off":
        write(cr, text("ui_release", lang), 640, 760, 17, GREY, 500, width=760)
    if view["gamepad"]:
        left = 40
        for name, label in (("A", text("ui_select", lang)), ("B", text("ui_exit", lang))):
            button(cr, name, left + 14, 764, 14)
            left += 38 + write(cr, label, left + 36, 764, 17, GREY, 500, align="left")[0] + 26
    _side(cr, places, view, lang)
    cr.restore()


# --- Steam library artwork

def _title(cr, x, y, size, align="center"):
    write(cr, "STEAM DECK", x, y, size, WHITE, 800, spacing=size * 0.12, align=align)
    write(cr, "CONTROLLER", x, y + size * 1.15, size, BLUE, 800, spacing=size * 0.05, align=align)


def _hero(cr, x, y, scale):
    _glow(cr, x, y, 0, 860 * scale, BLUE, 0.20)
    cr.save()
    cr.translate(x, y)
    cr.scale(scale, scale)
    controller(cr, 1.0)
    guide_glow(cr)
    _icon(cr, "usb", -PAD_X, PAD_Y, 125, BLUE)
    _icon(cr, "bluetooth", PAD_X, PAD_Y, 125, BLUE)
    cr.restore()


def _icon_art(cr, w, h):
    s = w / 256
    cr.scale(s, s)
    cr.new_path()
    for x, y, a in ((200, 56, -0.5), (200, 200, 0), (56, 200, 0.5), (56, 56, 1)):
        cr.arc(x, y, 48, a * math.pi, (a + 0.5) * math.pi)
    cr.close_path()
    cr.set_source(_gradient(0, 8, 0, 248, (0, (0.15, 0.21, 0.29)), (1, (0.05, 0.06, 0.08))))
    cr.fill()
    cr.translate(128, 128)
    cr.scale(0.186, 0.186)
    controller(cr, 1.0)
    guide_glow(cr)
    for side in (-1, 1):
        cr.save()
        cr.translate(side * PAD_X, PAD_Y)
        cr.rotate(-side * PAD_TILT)
        _box(cr, 0, 0, PAD_HALF, PAD_HALF, 33)
        cr.set_line_width(20)
        cr.set_source_rgb(*BLUE)
        cr.stroke()
        cr.restore()


def _poster(cr, w, h):
    background(cr, w, h)
    _hero(cr, w / 2, 350, 0.455)
    _title(cr, w / 2, 660, 62)


def _header(cr, w, h):
    background(cr, w, h)
    _hero(cr, 672, 215, 0.4)
    cr.set_source(_shade(w))
    cr.paint()
    _title(cr, 40, 184, 46, "left")


def _shade(w):
    gradient = cairo.LinearGradient(0, 0, w * 0.62, 0)
    gradient.add_color_stop_rgba(0, 0.043, 0.051, 0.067, 1)
    gradient.add_color_stop_rgba(0.5, 0.043, 0.051, 0.067, 0.85)
    gradient.add_color_stop_rgba(1, 0.043, 0.051, 0.067, 0)
    return gradient


def _wide(cr, w, h):
    background(cr, w, h)
    _hero(cr, 1290, 350, 0.78)


def _logo(cr, w, h):
    _title(cr, 20, 78, 96, "left")


ARTWORK = {
    "icon": (256, 256, _icon_art),
    "poster": (600, 900, _poster),
    "header": (920, 430, _header),
    "hero": (1920, 620, _wide),
    "logo": (830, 270, _logo),
}


def artwork(directory):
    for name, (width, height, draw) in ARTWORK.items():
        surface = cairo.ImageSurface(cairo.Format.ARGB32, width, height)
        draw(cairo.Context(surface), width, height)
        surface.write_to_png(f"{directory}/{name}.png")
