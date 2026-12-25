"""Puts the app and its artwork into the Steam library, as the Deck's user."""

import glob
import os
import shutil
import struct
import subprocess
import time

from .i18n import language, text

DESKTOP_FILE = "~/.local/share/applications/steamdeck-controller.desktop"
ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
OURS = "steamdeck-controller/sdcontroller-cli"
_FILES = {"poster": "p", "header": "", "hero": "_hero", "logo": "_logo"}


def parse_vdf(data, position=0):
    """(dict, next position) from Steam's binary key-value format."""
    result = {}
    while position < len(data):
        kind = data[position]
        position += 1
        if kind == 8:
            break
        end = data.index(b"\0", position)
        key = data[position:end].decode("utf-8", "replace").lower()
        position = end + 1
        if kind == 0:
            result[key], position = parse_vdf(data, position)
        elif kind == 1:
            end = data.index(b"\0", position)
            result[key] = data[position:end].decode("utf-8", "replace")
            position = end + 1
        elif kind == 2:
            result[key] = struct.unpack_from("<I", data, position)[0]
            position += 4
        else:
            raise ValueError(f"unknown value type {kind}")
    return result, position


def shortcuts(root):
    """(config directory, app ID) of every library entry of this app."""
    found = []
    for path in glob.glob(os.path.join(root, "userdata/*/config/shortcuts.vdf")):
        try:
            with open(path, "rb") as f:
                entries = parse_vdf(f.read())[0].get("shortcuts", {})
        except (OSError, ValueError, struct.error):
            continue
        found += [(os.path.dirname(path), entry["appid"]) for entry in entries.values()
                  if OURS in entry.get("exe", "") and "appid" in entry]
    return found


def add_artwork(entries, assets=ASSETS):
    """Artwork the user has chosen in the meantime stays."""
    for config, app_id in entries:
        grid = os.path.join(config, "grid")
        os.makedirs(grid, exist_ok=True)
        for name, suffix in _FILES.items():
            target = os.path.join(grid, f"{app_id}{suffix}")
            if not any(os.path.exists(target + e) for e in (".png", ".jpg")):
                shutil.copyfile(os.path.join(assets, name + ".png"), target + ".png")


def main():
    root = os.path.expanduser("~/.local/share/Steam")
    entries = shortcuts(root)
    if not entries:
        try:
            subprocess.run(["steamos-add-to-steam", os.path.expanduser(DESKTOP_FILE)],
                           check=True, timeout=15, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass
        deadline = time.monotonic() + 10
        while not entries and time.monotonic() < deadline:
            time.sleep(0.5)
            entries = shortcuts(root)
    add_artwork(entries)
    print(text("steam_added" if entries else "steam_failed", language()))
