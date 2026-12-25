"""The root service: owns the hardware, obeys commands on a local socket."""

import json
import logging
import os
import pwd
import queue
import signal
import socket
import threading
import time

from . import bluetooth, deck, usb
from .awake import KeepAwake
from .config import SOCKET, STATE_DIR, Config, Settings, serials
from .core import Controller
from .i18n import Problem, describe, message
from .live import Writer
from .power import Dark

log = logging.getLogger("sdcontroller")

MODES = ("off", "usb", "bluetooth")


class Service:
    def __init__(self, config):
        self._config = config
        self._unit_serial, board_serial = serials()
        self._awake = KeepAwake() if config.keep_awake else None
        self._settings = Settings(grip=config.grip_touch)
        self._dark = Dark()
        self._since = time.monotonic()
        self._commands = queue.Queue()
        self._transport = None
        self._mode = "off"
        self._busy = False
        self._error = None
        self._controller = Controller(
            self._unit_serial, board_serial, deck.DeckPad(), deck.battery,
            on_release=lambda: self._commands.put(("mode", "off")),
            on_activity=self._awake.activity if self._awake else None,
            grip_touch=self._settings["grip"], show=Writer(config.user).write)

    def run(self):
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, lambda *_: self._commands.put(("quit", None)))
        # Leftovers of a crash: controls still taken, gadget, Bluetooth settings.
        usb.remove_gadget()
        bluetooth.restore_daemon()
        deck.give_back()
        threading.Thread(target=self._listen, name="control", daemon=True).start()
        if self._config.autostart in MODES[1:]:
            self._commands.put(("mode", self._config.autostart))
        while True:
            try:
                command, value = self._commands.get(timeout=1)
            except queue.Empty:
                self._watch()
                continue
            if command == "quit":
                self._switch("off")
                break
            self._switch(value)
        self._dark.set(False)
        if self._awake:
            self._awake.close()

    def _watch(self):
        """Every second: the screen's light and turning off when unused."""
        self._dark.check()
        minutes = self._settings["idle"]
        used = max(self._since, self._controller.active_at)
        if self._mode != "off" and minutes and time.monotonic() - used > minutes * 60:
            log.info("unused for %d minutes", minutes)
            self._switch("off")

    def _switch(self, mode):
        self._busy = True
        try:
            self._error = None
            if self._transport:
                transport, self._transport = self._transport, None
                transport.stop()
                self._controller.detach()
            self._mode = mode
            self._since = time.monotonic()
            if mode == "off":
                self._dark.set(False)
                return
            self._settings.set("last", mode)
            if mode == "usb":
                transport = usb.UsbTransport(self._controller, self._unit_serial)
            else:
                transport = bluetooth.BluetoothTransport(
                    self._controller, STATE_DIR, self._config.bluetooth_rate)
            log.info("starting %s", mode)
            transport.start()
            self._transport = transport
        except Exception as e:
            log.exception("switching to %s", mode)
            self._mode, self._error = "off", describe(e)
        finally:
            self._busy = False

    def status(self):
        transport = self._transport
        return {
            "mode": self._mode,
            "busy": self._busy,
            "connected": bool(transport and transport.connected),
            "pairing": bool(getattr(transport, "pairing", False)),
            "finding": self._controller.finding,
            "message": message("finding") if transport and self._controller.finding
            else transport.message if transport
            else message("switching" if self._busy else "off"),
            "error": self._error or self._controller.error,
            "serial": self._unit_serial,
            "dark": self._dark.on,
            "settings": self._settings.values,
        }

    def handle(self, request):
        command = request.get("command")
        if command == "mode":
            if request.get("mode") not in MODES:
                raise Problem("bad_request")
            self._busy = True
            self._commands.put(("mode", request["mode"]))
        elif command == "pair":
            if not isinstance(self._transport, bluetooth.BluetoothTransport):
                raise Problem("need_bluetooth")
            self._transport.set_pairing(True)
        elif command == "rate":  # try another Bluetooth rate without reconnecting
            if not isinstance(self._transport, bluetooth.BluetoothTransport):
                raise Problem("need_bluetooth")
            self._transport.set_rate(max(30, min(250, int(request["value"]))))
        elif command == "set":
            try:
                self._settings.set(request["name"], request["value"])
            except (KeyError, ValueError, TypeError):
                raise Problem("bad_request") from None
            self._controller.grip_touch = self._settings["grip"]
        elif command == "dark":  # has to be repeated while it is wanted
            self._dark.set(bool(request.get("value")))
        elif command != "status":
            raise Problem("bad_request")
        return self.status()

    def _listen(self):
        os.makedirs(os.path.dirname(SOCKET), exist_ok=True)
        if os.path.exists(SOCKET):
            os.unlink(SOCKET)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(SOCKET)
        os.chmod(SOCKET, 0o600)
        try:
            os.chown(SOCKET, pwd.getpwnam(self._config.user).pw_uid, -1)
        except KeyError:
            log.warning("unknown user %s: only root can control the service", self._config.user)
        server.listen(4)
        while True:
            client, _ = server.accept()
            with client:
                client.settimeout(2)
                try:
                    request = json.loads(client.makefile("r").readline(4096))
                    answer = self.handle(request)
                except Exception as e:
                    answer = {"error": describe(e)}
                try:
                    client.sendall(json.dumps(answer).encode() + b"\n")
                except OSError:
                    pass


def main():
    logging.basicConfig(level=os.environ.get("SDC_LOG", "INFO"),
                        format="%(levelname)s %(name)s: %(message)s")
    Service(Config()).run()
