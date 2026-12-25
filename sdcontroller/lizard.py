"""Mouse and keyboard emulation used while no Steam is talking to the controller."""

from .protocol import REPORT_KEYBOARD, REPORT_MOUSE, Buttons as B

_KEYS = (
    (B.A, 0x28), (B.B, 0x29), (B.MENU, 0x29), (B.VIEW, 0x2B),
    (B.UP, 0x52), (B.DOWN, 0x51), (B.LEFT, 0x50), (B.RIGHT, 0x4F),
)
_CURSOR_DIVISOR = 128
_SCROLL_DIVISOR = 2048


def _split(total, divisor):
    """Whole steps (limited to a signed byte) and what is left over."""
    steps = int(total / divisor)
    steps = max(-127, min(127, steps))
    return steps, total - steps * divisor


class _Pad:
    def __init__(self, divisor):
        self.divisor = divisor
        self.last = None
        self.rest = (0, 0)

    def move(self, touched, x, y):
        if not touched:
            self.last, self.rest = None, (0, 0)
            return 0, 0
        if self.last is None:
            self.last = (x, y)
            return 0, 0
        dx, rest_x = _split(self.rest[0] + x - self.last[0], self.divisor)
        dy, rest_y = _split(self.rest[1] + y - self.last[1], self.divisor)
        self.last, self.rest = (x, y), (rest_x, rest_y)
        return dx, dy


class Lizard:
    def __init__(self):
        self.reset()

    def reset(self):
        self._right = _Pad(_CURSOR_DIVISOR)
        self._left = _Pad(_SCROLL_DIVISOR)
        self._keys = bytes(8)
        self._mouse_buttons = 0

    def release(self):
        """Reports that let go of whatever is held, then forget everything."""
        reports = []
        if any(self._keys):
            reports.append((REPORT_KEYBOARD, bytes(8)))
        if self._mouse_buttons:
            reports.append((REPORT_MOUSE, bytes(5)))
        self.reset()
        return reports

    def update(self, state):
        reports = []
        buttons = state.buttons
        codes = list(dict.fromkeys(code for bit, code in _KEYS if buttons & bit))[:6]
        keys = bytes([0, 0] + codes).ljust(8, b"\0")
        if keys != self._keys:
            self._keys = keys
            reports.append((REPORT_KEYBOARD, keys))

        dx, dy = self._right.move(buttons & B.RPAD_TOUCH, state.rpad_x, state.rpad_y)
        pan, wheel = self._left.move(buttons & B.LPAD_TOUCH, state.lpad_x, state.lpad_y)
        mouse = (1 if buttons & (B.R2 | B.RPAD_CLICK) else 0) | (2 if buttons & B.L2 else 0)
        if mouse != self._mouse_buttons or dx or dy or pan or wheel:
            self._mouse_buttons = mouse
            reports.append((REPORT_MOUSE, bytes(
                v & 0xFF for v in (mouse, dx, -dy, wheel, pan))))
        return reports
