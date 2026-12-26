"""Settings and the identity this Deck presents to hosts."""

import configparser
import hashlib
import json
import logging
import os

CONFIG = "/etc/steamdeck-controller.conf"
STATE_DIR = "/var/lib/steamdeck-controller"
SOCKET = "/run/sdcontroller/control.sock"
LIVE = "/run/sdcontroller/live"
DARK = "/run/sdcontroller/brightness"

log = logging.getLogger(__name__)

# What can be chosen in the window; the first choice is the default
CHOICES = {
    "device": ("steam", "xbox", "dualsense", "switch"),  # the controller to be
    "buttons": ("labels", "places"),  # A on a Switch: the button called A, or the one in its place
    "grip": ("sticks", "always", "off"),
    "start": ("off", "last"),       # connect when the window opens
    "idle": (30, 60, 0, 15),        # minutes without input until turning off
    "dim": (5, 10, 0, 1),           # minutes without a touch until the screen goes dark
    "last": ("off", "usb", "bluetooth"),
}


class Config:
    def __init__(self, path=CONFIG):
        parser = configparser.ConfigParser()
        parser.read(path, encoding="utf-8")
        section = parser["controller"] if parser.has_section("controller") else {}
        self.user = section.get("user", "deck")
        self.autostart = section.get("autostart", "off")
        self.grip_touch = section.get("grip_touch", "sticks")
        self.bluetooth_rate = max(30, min(250, int(section.get("bluetooth_rate", "250"))))
        self.keep_awake = section.get("keep_awake", "yes").lower() in ("yes", "true", "1", "on")


class Settings:
    """The choices made in the window, kept over restarts."""

    def __init__(self, path=STATE_DIR + "/settings.json", **defaults):
        self._path = path
        self.values = {name: choices[0] for name, choices in CHOICES.items()}
        try:
            with open(path) as f:
                saved = dict(json.load(f))
        except (OSError, ValueError, TypeError):
            saved = {}
        for name, value in {**defaults, **saved}.items():
            if name in CHOICES and value in CHOICES[name]:
                self.values[name] = value

    def __getitem__(self, name):
        return self.values[name]

    def set(self, name, value):
        if value not in CHOICES[name]:
            raise ValueError(value)
        if self.values[name] == value:
            return
        self.values = {**self.values, name: value}
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            with open(self._path + ".new", "w") as f:
                json.dump(self.values, f)
            os.replace(self._path + ".new", self._path)
        except OSError as e:
            log.warning("settings are not saved: %s", e)


def usb_address(serial):
    """The address a wired controller gives as its own. Not the Deck's: a
    console must not take the wireless one for the same controller."""
    return b"\x02" + hashlib.sha256(serial.encode()).digest()[:5]


def serials(seed=None):
    """Stable (unit, board) serials in Valve's format, unique to this Deck.

    Steam accepts only unit serials starting with F and stores the
    controller's layouts under it.
    """
    if seed is None:
        with open("/etc/machine-id") as f:
            seed = f.read().strip()
    digest = hashlib.sha256(b"steamdeck-controller:" + seed.encode()).digest()
    digits = "%08d" % (int.from_bytes(digest[:8], "big") % 10**8)
    return "FXA99" + digits, "MXA99" + digits
