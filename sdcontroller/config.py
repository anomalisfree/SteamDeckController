"""Settings and the identity this Deck presents to hosts."""

import configparser
import hashlib

CONFIG = "/etc/steamdeck-controller.conf"
STATE_DIR = "/var/lib/steamdeck-controller"
SOCKET = "/run/sdcontroller/control.sock"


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
