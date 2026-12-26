"""Command line and the connection to the service."""

import argparse
import json
import socket
import sys
import time

from .config import CHOICES, SOCKET
from .i18n import language, text


def request(command, **arguments):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(10)
        s.connect(SOCKET)
        s.sendall(json.dumps(dict(arguments, command=command)).encode() + b"\n")
        return json.loads(s.makefile("r").readline())


def _show(status, lang):
    if status.get("error"):
        print(f"{text('error', lang)}: {text(status['error'], lang)}")
    if "mode" in status:
        print(f"{status['mode']}: {text(status['message'], lang)}")


def main():
    parser = argparse.ArgumentParser(
        prog="sdcontroller", description="Use the Steam Deck as a controller for a PC or a console")
    parser.add_argument("command", nargs="?", default="gui",
                        choices=("gui", "usb", "bluetooth", "pair", "off", "status", "steam", "service",
                                 "controller"))
    parser.add_argument("value", nargs="?", choices=CHOICES["device"],
                        help="for controller: which one to be")
    arguments = parser.parse_args()
    command = arguments.command
    if (command == "controller") != bool(arguments.value):
        parser.error("controller steam or controller switch")
    if command == "service":
        from .service import main as service
        return service()
    if command == "gui":
        from .gui import main as gui
        return gui()
    if command == "steam":
        from .steam import main as steam
        return steam()
    lang = language()
    try:
        if command in ("usb", "bluetooth", "off"):
            status = request("mode", mode=command)
            while status.get("busy"):
                time.sleep(0.3)
                status = request("status")
        elif command == "controller":
            status = request("set", name="device", value=arguments.value)
        else:
            status = request(command)
    except OSError as e:
        sys.exit(text("no_service", lang, detail=str(e)) + "\nsystemctl status steamdeck-controller")
    _show(status, lang)
    if status.get("error"):
        sys.exit(1)
