"""Classic Bluetooth HID: the wireless transport of the Pro Controller, as a Switch
expects it, and of the DualSense.

BlueZ pairs and announces the service; the two HID channels are served here, so
bluetoothd runs without its plugins, one of which would take these channels.
"""

import errno
import logging
import os
import select
import socket
import struct
import threading
import time

from . import gamepads, switch
from .bluetooth import ADAPTER, BLUEZ, BlueZ, configure_daemon
from .dbus import DBusError, Variant
from .i18n import message

log = logging.getLogger(__name__)

CONTROL, INTERRUPT = 17, 19  # L2CAP channels of HID
GAMEPAD_CLASS = 0x002508
PROFILE_PATH = "/sdcontroller_hid"
PROFILE_UUID = "00001000-0000-1000-8000-00805f9b34fb"


def classic_config(name, device_id):
    return {"General": {
        "Name": name, "Class": "0x000508", "DeviceID": device_id,
        "ControllerMode": "bredr", "JustWorksRepairing": "always", "FastConnectable": "true",
        "DiscoverableTimeout": "0",
    }}


_SOL_BLUETOOTH, _BT_SECURITY, _MEDIUM = 274, 4, 2
_ATTEMPTS = 4  # to reach a console; each takes up to 5 s


def service_record(report_map=switch.BLUETOOTH_REPORT_MAP,
                   names=("Wireless Gamepad", "Gamepad", "Nintendo")):
    """What a controller tells about its service."""
    def sequence(*items):
        return f"<sequence>{''.join(items)}</sequence>"

    def uuid(value):
        return f'<uuid value="0x{value:04x}"/>'

    def number(value, bits=16):
        return f'<uint{bits} value="0x{value:0{bits // 4}x}"/>'

    def string(value):
        return f'<text value="{value}"/>'

    yes, no = '<boolean value="true"/>', '<boolean value="false"/>'
    channels = [sequence(sequence(uuid(0x0100), number(psm)), sequence(uuid(0x0011)))
                for psm in (CONTROL, INTERRUPT)]
    report_map = f'<text encoding="hex" value="{report_map.hex()}"/>'
    attributes = {
        0x0001: sequence(uuid(0x1124)), 0x0004: channels[0], 0x0005: sequence(uuid(0x1002)),
        0x0006: sequence(number(0x656E), number(0x006A), number(0x0100)),
        0x0009: sequence(sequence(uuid(0x1124), number(0x0101))),
        0x000D: sequence(channels[1]),
        0x0100: string(names[0]), 0x0101: string(names[1]), 0x0102: string(names[2]),
        0x0201: number(0x0111), 0x0202: number(0x08, 8), 0x0203: number(0x21, 8),
        0x0204: yes, 0x0205: yes, 0x0206: sequence(sequence(number(0x22, 8), report_map)),
        0x0207: sequence(sequence(number(0x0409), number(0x0100))),
        0x0209: yes, 0x020A: yes, 0x020C: number(0x0C80), 0x020D: no, 0x020E: no,
    }
    return '<?xml version="1.0" encoding="UTF-8" ?><record>' + "".join(
        f'<attribute id="0x{number:04x}">{value}</attribute>'
        for number, value in attributes.items()) + "</record>"


def _channel():
    channel = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    channel.setsockopt(_SOL_BLUETOOTH, _BT_SECURITY, struct.pack("BB", _MEDIUM, 0))
    return channel


def _listen(number):
    channel = _channel()
    try:
        channel.bind((socket.BDADDR_ANY, number))
        channel.listen(1)
    except OSError:
        channel.close()
        raise
    return channel


def _call(address, number):
    channel = _channel()
    try:
        channel.settimeout(8)
        channel.connect((address, number))
        channel.settimeout(None)
    except OSError:
        channel.close()
        raise
    return channel


def _set_class(adapter):
    """The kernel composes the device class itself, and not the one a console looks
    for while pairing. Write it to the radio directly."""
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI) as hci:
        hci.bind((adapter,))
        hci.send(struct.pack("<BHB", 1, 0x0C24, 3) + GAMEPAD_CLASS.to_bytes(3, "little"))


class SwitchBluetooth(BlueZ):
    alias = switch.NAME
    hosts_file = "switch.json"
    device_id = "usb:057E:2009:0001"
    replaceable = switch.IN_STATE,  # reports not worth sending late
    identity = None  # its pairings are among the Deck's own

    def __init__(self, controller, state_dir):
        super().__init__(controller, state_dir)
        self._storage = self.identity and os.path.join(state_dir, "bluetooth", self.identity)
        self._link = threading.Lock()
        self._channels = None  # (control, interrupt) of the connected console
        self._calls = threading.Event()
        self._calls.set()
        self._calling = False
        self._servers = {}
        self._workers = []

    def start(self):
        super().start()
        try:
            self._servers = {number: _listen(number) for number in (CONTROL, INTERRUPT)}
        except BaseException:
            self.stop()
            raise
        for target in (self._serve, self._reach):
            worker = threading.Thread(target=target, name="switch" + target.__name__, daemon=True)
            worker.start()
            self._workers.append(worker)

    def stop(self):
        self._stop.set()
        self._calls.set()
        self._lost()
        super().stop()
        for worker in self._workers:
            worker.join(10)
        for server in self._servers.values():
            server.close()
        self._servers = {}

    # --- BlueZ

    def _configure(self):
        configure_daemon(classic_config(self.alias, self.device_id), " --noplugin=*",
                         self._storage)

    def _record(self):
        return service_record()

    def _export(self, bus):
        bus.export(PROFILE_PATH, lambda m: None)

    def _register(self, bus):
        address = bus.get(BLUEZ, self._adapter, ADAPTER, "Address")
        self._controller.address = bytes.fromhex(address.replace(":", ""))
        bus.call(BLUEZ, "/org/bluez", "org.bluez.ProfileManager1", "RegisterProfile", "osa{sv}",
                 PROFILE_PATH, PROFILE_UUID, {
                     "ServiceRecord": Variant("s", self._record()),
                     "Role": Variant("s", "server"),
                     "RequireAuthentication": Variant("b", False),
                     "RequireAuthorization": Variant("b", False)})

    def set_pairing(self, enabled):
        super().set_pairing(enabled)
        self._set_adapter("Discoverable", Variant("b", bool(enabled)))
        if enabled:
            self._announce()

    def _announce(self):
        try:
            _set_class(int(self._adapter.rsplit("hci", 1)[1]))
        except (OSError, ValueError) as e:
            log.warning("device class: %s", e)

    def _probe(self):
        super()._probe()
        if self.pairing:  # something may have changed it meanwhile
            self._announce()
        elif self._bus.get(BLUEZ, self._adapter, ADAPTER, "Discoverable"):
            self._set_adapter("Discoverable", Variant("b", False))

    def _update_message(self):
        if self.connected:
            self.message = message("sw_bt_connected")
        elif self.pairing:
            left = int(self._pairing_until - time.monotonic())
            self.message = message("sw_bt_pairing", seconds=max(0, left))
        else:
            self.message = message("sw_bt_calling" if self._calling else "sw_bt_waiting")

    # --- connecting

    def reconnect(self):
        """Call the console, which also wakes it. Only when somebody asks for it:
        otherwise a console put to sleep would wake up again at once."""
        if not self.connected:
            self._calls.set()

    def _device(self, address):
        return f"{self._adapter}/dev_{address.replace(':', '_')}"

    def _reach(self):
        while not self._stop.is_set():
            self._calls.wait()
            self._calls.clear()
            hosts = [path.rsplit("dev_", 1)[1].replace("_", ":") for path in sorted(self._hosts)]
            self._calling = bool(hosts)
            for address in hosts * _ATTEMPTS:
                if self._stop.is_set() or self.connected or self.pairing:
                    break
                control = None
                try:
                    control = _call(address, CONTROL)
                    self._begin(address, control, _call(address, INTERRUPT))
                except OSError as e:
                    log.info("console %s: %s", address[-5:], e)
                    if control:
                        control.close()
                    self._stop.wait(1)
            self._calling = False

    def _serve(self):
        """Accept a console that connects by itself: while pairing, or a known one."""
        poll = select.poll()
        numbers = {}
        for number, server in self._servers.items():
            poll.register(server, select.POLLIN)
            numbers[server.fileno()] = number
        waiting = {}  # address -> control channel
        while not self._stop.is_set():
            for descriptor, _ in poll.poll(300):
                number = numbers[descriptor]
                try:
                    channel, (address, *_) = self._servers[number].accept()
                except OSError as e:
                    log.warning("Bluetooth channel: %s", e)
                    self._stop.wait(0.2)
                    continue
                log.info("console %s opened channel %d", address[-5:], number)
                if not self.pairing and self._device(address) not in self._hosts:
                    channel.close()
                elif number == CONTROL:
                    if address in waiting:
                        waiting.pop(address).close()
                    waiting[address] = channel
                elif address in waiting:
                    self._begin(address, waiting.pop(address), channel)
                else:
                    channel.close()
        for channel in waiting.values():
            channel.close()

    def _begin(self, address, control, interrupt):
        with self._link:
            if self._channels or self._stop.is_set():
                control.close()
                interrupt.close()
                return
            self._channels = control, interrupt
            # Never wait for a slow radio: the next report is newer anyway
            interrupt.setblocking(False)
            self._remember(self._device(address))
            self._controller.attach()
            self._active.set()
        log.info("console %s connected", address[-5:])
        for target in (self._send, self._receive):
            threading.Thread(target=target, args=(control, interrupt),
                             name="switch" + target.__name__, daemon=True).start()
        try:
            super().set_pairing(False)
            self._set_adapter("Discoverable", Variant("b", False))
        except (DBusError, OSError) as e:
            log.warning("closing the pairing: %s", e)

    def _lost(self):
        self._end(None)

    def _end(self, interrupt):
        """The console has gone. interrupt: which one; None for any."""
        with self._link:
            if not self._channels or interrupt not in (None, self._channels[1]):
                return
            channels, self._channels = self._channels, None
            self._active.clear()
            for channel in channels[::-1]:
                try:
                    channel.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                channel.close()
            self._controller.detach()

    # --- the two channels

    def _send(self, _control, interrupt):
        while self._active.is_set() and self._channels and self._channels[1] is interrupt:
            report = self._controller.next_report(0.2, bluetooth=True)
            if not report:
                continue
            data = bytes((0xA1, report[0])) + report[1]
            try:
                while True:
                    try:
                        interrupt.send(data)
                        break
                    except BlockingIOError:
                        if report[0] in self.replaceable:
                            break
                        time.sleep(0.004)  # an answer has to arrive
            except (OSError, ValueError):
                return  # _receive notices it as well

    def _receive(self, control, interrupt):
        poll = select.poll()
        try:
            for channel in (control, interrupt):
                poll.register(channel, select.POLLIN)
            files = {control.fileno(): control, interrupt.fileno(): interrupt}
            while True:
                for descriptor, _ in poll.poll():
                    channel = files[descriptor]
                    try:
                        data = channel.recv(1024)
                    except BlockingIOError:
                        continue
                    if not data:
                        raise ConnectionResetError(errno.ECONNRESET, "closed")
                    if channel is control:
                        self._controlled(control, data)
                    elif data[0] == 0xA2 and len(data) > 1:
                        self._controller.output(data[1], data[2:])
        except (OSError, ValueError, KeyError) as e:
            ours = self._stop.is_set() or not self._channels
            if not ours:
                log.info("console disconnected: %s", e)
            self._end(interrupt)
            # Out of reach for a moment, not put to sleep: call it again
            if not ours and getattr(e, "errno", None) == errno.ETIMEDOUT:
                self._calls.set()

    def _controlled(self, control, data):
        """Requests on the control channel. A Switch hardly uses it, PCs do."""
        kind = data[0] >> 4
        if kind == 1:
            if data[0] & 15 == 5:  # forget each other
                raise ConnectionResetError(errno.ECONNRESET, "unplugged")
        elif kind == 5:  # SET_REPORT
            if len(data) > 2 and data[0] & 3 == 2:
                self._controller.output(data[1], data[2:])
            control.send(b"\x00")
        elif kind == 4:  # GET_REPORT
            report = self._controller.feature_get(data[1], bluetooth=True) \
                if data[0] & 3 == 3 and len(data) > 1 else None
            control.send(b"\xa3" + report if report else b"\x02")  # no such report
        elif kind == 6:  # GET_PROTOCOL
            control.send(b"\xa0\x01")
        elif kind == 7:  # SET_PROTOCOL
            control.send(b"\x00")
        elif kind != 0:
            control.send(b"\x03")  # not supported


class DualSenseBluetooth(SwitchBluetooth):
    """The same for a PC. The DualSense calls the PC it knows, too."""

    alias = gamepads.DUALSENSE_NAME
    hosts_file = "dualsense.json"
    identity = "dualsense"
    device_id = "usb:054C:0CE6:0100"
    replaceable = gamepads.DS_IN, gamepads.DS_IN_BLUETOOTH

    def _record(self):
        return service_record(gamepads.DUALSENSE_REPORT_MAP, (
            "Wireless Controller", "Game Controller", "Sony Interactive Entertainment"))

    def _update_message(self):
        BlueZ._update_message(self)
