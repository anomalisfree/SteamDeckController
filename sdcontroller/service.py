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

from . import bluetooth, deck, gamepads, rawusb, switch, switch_bluetooth, usb
from .awake import KeepAwake
from .config import SOCKET, STATE_DIR, Config, Settings, serials, usb_address
from .core import Controller
from .i18n import ENGLISH, Problem, describe, message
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
        shared = {
            "pad": deck.DeckPad(), "battery": deck.battery,
            "on_release": lambda: self._commands.put(("mode", "off")),
            "on_activity": self._awake.activity if self._awake else None,
            "show": Writer(config.user).write}
        self._controllers = {
            "steam": Controller(self._unit_serial, board_serial,
                                grip_touch=self._settings["grip"], **shared),
            "xbox": gamepads.XboxController(**shared),
            "dualsense": gamepads.DualSense(usb_address(self._unit_serial), **shared),
            "switch": switch.ProController(usb_address(self._unit_serial),
                                           layout=self._settings["buttons"], **shared)}
        self._controller = self._controllers[self._settings["device"]]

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

    def _open(self, mode):
        """The transport for the chosen controller."""
        device = self._settings["device"]
        self._controller = controller = self._controllers[device]
        if mode == "usb":
            controller.address = usb_address(self._unit_serial)
            if device == "xbox":
                return rawusb.RawUsbTransport(controller, gamepads.XBOX_USB)
            return usb.UsbTransport(controller, {
                "dualsense": gamepads.DUALSENSE_USB,
                "switch": switch.USB}.get(device) or usb.steam(self._unit_serial))
        if device == "switch":
            return switch_bluetooth.SwitchBluetooth(controller, STATE_DIR)
        if device == "dualsense":
            return switch_bluetooth.DualSenseBluetooth(controller, STATE_DIR)
        return bluetooth.BluetoothTransport(
            controller, STATE_DIR, self._config.bluetooth_rate,
            gamepads.XBOX_BLUETOOTH if device == "xbox" else bluetooth.STEAM)

    def _switch(self, mode):
        self._busy = True
        try:
            if mode == self._mode and self._can_call() \
                    and self._controller is self._controllers[self._settings["device"]]:
                self._transport.reconnect()
                return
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
            transport = self._open(mode)
            log.info("starting %s as %s", mode, self._settings["device"])
            transport.start()
            self._transport = transport
        except Exception as e:
            log.exception("switching to %s", mode)
            self._mode, self._error = "off", describe(e)
        finally:
            self._busy = False

    def _can_call(self):
        """Whether the console can be called, which only happens when asked for."""
        transport = self._transport
        return hasattr(transport, "reconnect") and not transport.connected

    def _released(self, transport):
        """A Switch uses the cable for the controls only if its settings allow it."""
        return transport.name == "usb" and transport.connected \
            and getattr(self._controller, "released", False)

    def _message(self, transport):
        if self._controller.finding:
            return message("finding")
        if self._released(transport):
            return message("sw_usb_wired")
        said = transport.message
        console = "sw_" + said["key"]  # the text for a console, if it differs
        return {**said, "key": console} if self._controller is self._controllers["switch"] \
            and console in ENGLISH else said

    def status(self):
        transport = self._transport
        return {
            "mode": self._mode,
            "busy": self._busy,
            "connected": bool(transport and transport.connected and not self._released(transport)),
            "pairing": bool(getattr(transport, "pairing", False)),
            "finding": self._controller.finding,
            "message": self._message(transport) if transport
            else message("switching" if self._busy else "off"),
            "callable": self._can_call(),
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
            if not isinstance(self._transport, bluetooth.BlueZ):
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
            self._controllers["steam"].grip_touch = self._settings["grip"]
            self._controllers["switch"].layout = self._settings["buttons"]
            if request["name"] == "device" and self._mode != "off" \
                    and self._controller is not self._controllers[self._settings["device"]]:
                self._busy = True
                self._commands.put(("mode", self._mode))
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
