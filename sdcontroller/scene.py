"""Everything drawn: the window and the artwork for the Steam library.

The controller itself is the interface. Its left trackpad turns on USB, the
right one Bluetooth, and the round button above them turns both off.

The window is one still picture plus SPRITES, small pictures that live() puts
on top of it. So the window redraws nothing while the controls move.
"""

import math

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from .i18n import text  # noqa: E402
from .protocol import Buttons as B  # noqa: E402

WIDTH, HEIGHT = 1280, 800
CENTER, SCALE = (640, 427), 0.665
BLUE, WHITE, GREY, RED = (0.10, 0.62, 1), (0.93, 0.95, 0.97), (0.56, 0.61, 0.67), (1, 0.45, 0.40)
PAD_X, PAD_Y, PAD_HALF, PAD_TILT = 232, 94, 120, math.radians(10)
GUIDE_Y, GUIDE_R = -222, 45
PAIR = (640, 652, 205, 30)  # center, half width, half height

CARD_W, CARD_H = 106, 37  # half sizes
CARDS = {"grip": (128, 330), "start": (128, 420), "idle": (128, 510),
         "brightness": (1152, 330), "dim": (1152, 420), "dark": (1152, 510)}
SLIDER = (1152, 344, 88)  # center, half length

_FACE = (("Y", 0, -1), ("B", 1, 0), ("A", 0, 1), ("X", -1, 0))


def _screen(x, y):
    return CENTER[0] + x * SCALE, CENTER[1] + y * SCALE


def hit(x, y, pairing):
    """What is at a point of the 1280x800 scene."""
    for name, side in (("usb", -1), ("bluetooth", 1)):
        cx, cy = _screen(side * PAD_X, PAD_Y)
        dx, dy, a = (x - cx) / SCALE, (y - cy) / SCALE, side * PAD_TILT
        if max(abs(dx * math.cos(a) - dy * math.sin(a)),
               abs(dx * math.sin(a) + dy * math.cos(a))) <= PAD_HALF:
            return name
    cx, cy = _screen(0, GUIDE_Y)
    if math.hypot(x - cx, y - cy) <= GUIDE_R * 1.7 * SCALE:
        return "off"
    if pairing and abs(x - PAIR[0]) <= PAIR[2] and abs(y - PAIR[1]) <= PAIR[3]:
        return "pair"
    for name, (cx, cy) in CARDS.items():
        if abs(x - cx) <= CARD_W and abs(y - cy) <= CARD_H:
            return name
    return None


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


def _outline(cr):
    cr.new_path()
    cr.move_to(0, -394)
    for curve in _RIGHT:
        cr.curve_to(*curve)
    cr.line_to(-255, 268)
    points = [(0, -394)] + [(c[i], c[i + 1]) for c in _RIGHT for i in (0, 2, 4)]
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


def _pad(cr, side, active, focus):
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
    if active or focus:
        _box(cr, 0, 0, half + 2, half + 2, 35)
        cr.set_line_width(8)
        cr.set_source_rgb(*(BLUE if active else WHITE))
        cr.stroke()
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


def controller(cr, active=None, focus=None, light=0.0):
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

    _pad(cr, -1, active == "usb", focus == "usb")
    _pad(cr, 1, active == "bluetooth", focus == "bluetooth")
    _stick(cr, -173, -134)
    _stick(cr, 173, -134)

    # D-pad
    x, y, long, wide = -367, -222, 90, 31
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
    cr.set_source_rgb(*(WHITE if focus == "off"
                        else tuple(0.36 + (c - 0.36) * light for c in (0.55, 0.82, 1))))
    cr.stroke()


def glow(cr, active=None, light=0.0):
    """The light around the active trackpad and the round button."""
    for side, name in ((-1, "usb"), (1, "bluetooth")):
        if active != name:
            continue
        cr.save()
        # Around the pad and the stick, not over them
        cr.rectangle(-900, -600, 1800, 1200)
        _circle(cr, side * 173, -134, 92)
        cr.set_fill_rule(cairo.FillRule.EVEN_ODD)
        cr.clip()
        cr.translate(side * PAD_X, PAD_Y)
        cr.rotate(-side * PAD_TILT)
        cr.rectangle(-900, -900, 1800, 1800)
        _box(cr, 0, 0, PAD_HALF + 6, PAD_HALF + 6, 38)
        cr.clip()
        for i in range(12):
            _box(cr, 0, 0, PAD_HALF + 2, PAD_HALF + 2, 32)
            cr.set_line_width(8 + 7 * i)
            cr.set_source_rgba(*BLUE, 0.08)
            cr.stroke()
        cr.restore()
    if light:
        cr.save()
        cr.rectangle(-200, GUIDE_Y - 200, 400, 400)
        _circle(cr, 0, GUIDE_Y, GUIDE_R + 2)
        cr.set_fill_rule(cairo.FillRule.EVEN_ODD)
        cr.clip()
        cr.set_fill_rule(cairo.FillRule.WINDING)
        _glow(cr, 0, GUIDE_Y, GUIDE_R * 0.8, GUIDE_R * 2.2, BLUE, 0.8 * light)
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


def _shoulder(side):
    def draw(cr):
        cr.save()
        _outline(cr)  # the body stays in front
        cr.rectangle(-700, -500, 1400, 1000)
        cr.set_fill_rule(cairo.FillRule.EVEN_ODD)
        cr.clip()
        _bumper(cr, side)
        _lit(cr)
        cr.restore()
    return (min(side * 250, side * 462), -428, max(side * 250, side * 462), -326, draw)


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
    "shoulder_l": _shoulder(-1), "shoulder_r": _shoulder(1),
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


def live(state):
    """Where each sprite goes for a live.Live, as (name, x, y, visible part) tuples."""
    items = [(name, x, y, 1.0) for bit, name, x, y in _PRESSED if state.buttons & bit]
    for side, pull in ((-1, state.ltrigger), (1, state.rtrigger)):
        part = round(pull / 32767 * 50) / 50
        if part > 0:
            items.append(("pull", side * TRIGGER[0], TRIGGER[1], part))
    for side, x, y, touch, click in (
            (-1, state.lx, state.ly, B.LSTICK_TOUCH, B.L3),
            (1, state.rx, state.ry, B.RSTICK_TOUCH, B.R3)):
        name = ("cap_click" if state.buttons & click
                else "cap_touch" if state.buttons & touch else "cap")
        dx, dy = round(x / 32767 * 26), round(-y / 32767 * 26)
        if name != "cap" or abs(dx) > 1 or abs(dy) > 1:
            items.append(("well", side * 173, -134, 1.0))
            items.append((name, side * 173 + dx, -138 + dy, 1.0))
    for side, x, y, touch, click in (
            (-1, state.lpad_x, state.lpad_y, B.LPAD_TOUCH, B.LPAD_CLICK),
            (1, state.rpad_x, state.rpad_y, B.RPAD_TOUCH, B.RPAD_CLICK)):
        if state.buttons & (touch | click):
            x, y, a = x / 32767 * (PAD_HALF - 14), -y / 32767 * (PAD_HALF - 14), -side * PAD_TILT
            items.append(("finger_click" if state.buttons & click else "finger",
                          round(side * PAD_X + x * math.cos(a) - y * math.sin(a)),
                          round(PAD_Y + x * math.sin(a) + y * math.cos(a)), 1.0))
    return items


def button(cr, name, x, y, r):
    _circle(cr, x, y, r)
    _raised(cr, y - r, y + r)
    write(cr, name, x, y, r * 1.15, (0.80, 0.83, 0.86), 700)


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


def _card(cr, name, label, value, focus):
    x, y = CARDS[name]
    _box(cr, x, y, CARD_W, CARD_H, 14)
    cr.set_source_rgba(1, 1, 1, 0.055)
    cr.fill_preserve()
    cr.set_line_width(2)
    cr.set_source_rgba(*WHITE, 0.95 if focus == name else 0.10)
    cr.stroke()
    if value is None:
        write(cr, label, x, y, 17, WHITE, 600, fit=CARD_W * 2 - 20)
        return
    write(cr, label, x, y - 15, 14, GREY, 500, fit=CARD_W * 2 - 20)
    if value:
        write(cr, value, x, y + 11, 18, WHITE, 600, fit=CARD_W * 2 - 20)


def _side(cr, view, lang):
    """The settings on both sides and the battery."""
    chosen, focus = view["settings"], view["focus"]
    minutes = {name: text("ui_minutes", lang, n=chosen[name]) if chosen[name]
               else text("ui_never", lang) for name in ("idle", "dim")}
    _card(cr, "grip", text("ui_grip", lang), text(f"ui_grip_{chosen['grip']}", lang), focus)
    _card(cr, "start", text("ui_start", lang), text(f"ui_start_{chosen['start']}", lang), focus)
    _card(cr, "idle", text("ui_idle", lang), minutes["idle"], focus)
    if view["brightness"] is not None:
        _card(cr, "brightness", text("ui_brightness", lang), "", focus)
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
        _card(cr, "dim", text("ui_dim", lang), minutes["dim"], focus)
        _card(cr, "dark", text("ui_dark", lang), None, focus)
        write(cr, text("ui_wake", lang), CARDS["dark"][0], CARDS["dark"][1] + 52, 13, GREY, 400,
              fit=CARD_W * 2)

    percent, charging, hours = view["battery"]
    color = RED if percent <= 15 and not charging else WHITE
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


def _to_controller(cr):
    cr.translate(*CENTER)
    cr.scale(SCALE, SCALE)


def light(view):
    """(active trackpad, brightness of the round button) for glow()."""
    mode = view["mode"]
    return (None if mode == "off" else mode,
            1.0 if view["connected"] else 0.6 if mode != "off" else 0.0)


def window(cr, width, height, view, lang="en"):
    """The whole window at once, for pictures of it; the window itself keeps the layers."""
    still(cr, width, height, view, lang)
    scale, x, y = transform(width, height)
    cr.save()
    cr.translate(x, y)
    cr.scale(scale, scale)
    _to_controller(cr)
    glow(cr, *light(view))
    for name, x, y, part in live(view["live"]) if view.get("live") else ():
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
    mode, connected = view["mode"], view["connected"]

    write(cr, "STEAM DECK CONTROLLER", 640, 42, 17, GREY, 700, spacing=5)
    if view["error"]:
        write(cr, text(view["error"], lang), 640, 98, 26, RED, 600, width=1100)
    else:
        headline = text("ui_choose", lang) if mode == "off" and not view["busy"] \
            else text(view["message"], lang)
        write(cr, headline, 640, 98, 32, BLUE if connected else WHITE, 700, width=1160)

    cr.save()
    _to_controller(cr)
    active, shine = light(view)
    controller(cr, active, view["focus"], shine)
    if connected:  # what the front does not show: triggers and the buttons on the back
        for side in (-1, 1):
            _pill(cr, side * TRIGGER[0], TRIGGER[1], TRIGGER[2], 8)
            cr.set_source_rgb(0.20, 0.22, 0.25)
            cr.fill()
        for _, name, side, y in _BACK:
            _pill(cr, side * 522, y, 38, 17)
            cr.set_line_width(2)
            cr.set_source_rgba(1, 1, 1, 0.16)
            cr.stroke()
            write(cr, name, side * 522, y, 20, GREY, 600)
    for name, side, label in (("usb", -1, text("ui_usb", lang)), ("bluetooth", 1, "Bluetooth")):
        color = WHITE if mode in ("off", name) else GREY
        _icon(cr, name, side * PAD_X, PAD_Y - 26, 92, BLUE if mode == name else color)
        write(cr, label, side * PAD_X, PAD_Y + 62, 31, color, 600, width=212)
    on = mode != "off"
    _icon(cr, "off", 0, GUIDE_Y, 44, WHITE if on else (0.45, 0.48, 0.52))
    if on:
        write(cr, text("ui_off", lang), 0, GUIDE_Y + 82, 25, WHITE, 600, width=170)
    cr.restore()

    if view["pair"]:
        _pill(cr, PAIR[0], PAIR[1], PAIR[2], PAIR[3])
        cr.set_source_rgb(0.16, 0.19, 0.23)
        cr.fill_preserve()
        cr.set_line_width(3)
        cr.set_source_rgba(*WHITE, 0.95 if view["focus"] == "pair" else 0.18)
        cr.stroke()
        write(cr, text("ui_pair", lang), PAIR[0], PAIR[1], 21, WHITE, 600)

    write(cr, text("ui_release", lang), 640, 738, 18, GREY, 500, width=1200)
    if view["gamepad"]:
        left = 40
        for name, label in (("A", text("ui_select", lang)), ("B", text("ui_exit", lang))):
            button(cr, name, left + 14, 772, 14)
            left += 38 + write(cr, label, left + 36, 772, 17, GREY, 500, align="left")[0] + 26
    _side(cr, view, lang)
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
    controller(cr, light=1.0)
    glow(cr, light=1.0)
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
    controller(cr, light=1.0)
    glow(cr, light=1.0)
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
