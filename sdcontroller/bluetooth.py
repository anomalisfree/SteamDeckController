"""Wireless transport: HID over GATT served through BlueZ.

While it runs, bluetoothd uses a temporary configuration from /run: low energy
only (as the real controller), Valve's product ID and a short connection
interval. Stopping the transport, or a reboot, restores the original.
"""

import ctypes
import hashlib
import json
import logging
import os
import re
import shlex
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass

from . import att, protocol as p
from .dbus import Bus, DBusError, Variant
from .i18n import Problem, message

log = logging.getLogger(__name__)

BLUEZ = "org.bluez"
OBJECTS = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
ADAPTER, DEVICE = "org.bluez.Adapter1", "org.bluez.Device1"
SERVICE = "org.bluez.GattService1"
CHARACTERISTIC = "org.bluez.GattCharacteristic1"
DESCRIPTOR = "org.bluez.GattDescriptor1"
ADVERTISEMENT, AGENT = "org.bluez.LEAdvertisement1", "org.bluez.Agent1"

APP = "/sdcontroller"
ADVERT_PATH, AGENT_PATH = "/sdcontroller_advert", "/sdcontroller_agent"

RUNTIME = "/run/sdcontroller"
RUNTIME_CONF = RUNTIME + "/bluetooth.conf"
SYSTEM_CONF = "/etc/bluetooth/main.conf"
DROPIN_DIR = "/run/systemd/system/bluetooth.service.d"
DROPIN = DROPIN_DIR + "/sdcontroller.conf"

PAIRING_SECONDS = 180
INPUT, OUTPUT, FEATURE = 1, 2, 3
_APPEARANCE = 0x03C4  # gamepad
_SET_STATIC_ADDRESS = 0x002B  # of the kernel's management interface


def _uuid(short):
    return "0000%04x-0000-1000-8000-00805f9b34fb" % short


# --- bluetoothd configuration -----------------------------------------------

def low_energy_config(name, device_id):
    return {
        "General": {
            "Name": name, "DeviceID": device_id, "ControllerMode": "le",
            "JustWorksRepairing": "always", "Privacy": "off",
        }, **_LINK}


_LINK = {
    # Advertise every 30-50 ms: a PC scans for paired devices only now and then
    # and misses the default 1.28 s. Once connected: 7.5-11.25 ms between radio
    # events, no skipped ones, 4 s to give up.
    "LE": {"MinAdvertisementInterval": "48", "MaxAdvertisementInterval": "80",
           "MinConnectionInterval": "6", "MaxConnectionInterval": "9",
           "ConnectionLatency": "0", "ConnectionSupervisionTimeout": "400"},
}


@dataclass(frozen=True)
class LowEnergy:
    """A controller as a host sees it over low energy."""

    name: str
    device_id: str
    hosts_file: str
    report_map: bytes
    inputs: tuple   # (report ID, size)
    outputs: tuple
    state_report: int     # the one that is only worth sending while it is new
    identity: str         # what its address and its pairings are kept under
    feature: int = 0      # its ID, if there is one
    old_hosts_file: str = ""  # of hosts that know it by the adapter's own address


STEAM = LowEnergy(
    name=p.PRODUCT_NAME, device_id="usb:%04X:%04X:0100" % (p.VENDOR_ID, p.PRODUCT_ID_BLE),
    hosts_file="steam.json", old_hosts_file="hosts.json", identity="steam",
    report_map=p.BLE_REPORT_MAP, inputs=p.BLE_INPUT_REPORTS,
    outputs=p.BLE_OUTPUT_REPORTS, state_report=p.REPORT_STATE_BLE, feature=p.FEATURE_CONTROLLER)
STEAM_CONFIG = low_energy_config(STEAM.name, STEAM.device_id)


def make_config(original, settings=STEAM_CONFIG):
    """bluetoothd's own configuration with our settings replaced."""
    ours = dict(settings)
    out, section = [], None

    def flush():
        out.extend(f"{k}={v}" for k, v in ours.pop(section, {}).items())

    for line in original.splitlines():
        header = re.match(r"\s*\[(.+)\]", line)
        if header:
            flush()
            section = header.group(1)
        elif line.split("=")[0].strip() in ours.get(section, {}):
            continue
        out.append(line)
    flush()
    for section in list(ours):
        out.append(f"[{section}]")
        flush()
    return "\n".join(out) + "\n"


def _systemctl(*args):
    subprocess.run(["systemctl", *args], check=True, capture_output=True, text=True, timeout=60)


def _daemon_command():
    text = subprocess.run(["systemctl", "show", "bluetooth", "-p", "ExecStart", "--value"],
                          capture_output=True, text=True, timeout=10).stdout
    match = re.search(r"argv\[\]=(.*?) ;", text)
    argv = shlex.split(match.group(1)) if match else ["/usr/lib/bluetooth/bluetoothd"]
    return " ".join(argv)


def configure_daemon(settings=STEAM_CONFIG, arguments="", storage=None):
    """storage: a directory for the pairings instead of bluetoothd's own."""
    restore_daemon(restart=False)
    try:
        with open(SYSTEM_CONF) as f:
            original = f.read()
    except OSError:
        original = "[General]\n"
    command = _daemon_command()
    os.makedirs(RUNTIME, exist_ok=True)
    os.makedirs(DROPIN_DIR, exist_ok=True)
    with open(RUNTIME_CONF, "w") as f:
        f.write(make_config(original, settings))
    with open(DROPIN, "w") as f:
        f.write(f"[Service]\nExecStart=\nExecStart={command} -f {RUNTIME_CONF}{arguments}\n")
        if storage:
            os.makedirs(storage, mode=0o700, exist_ok=True)
            f.write(f"BindPaths={storage}:/var/lib/bluetooth\n")
    _systemctl("daemon-reload")
    _systemctl("restart", "bluetooth")


def restore_daemon(restart=True):
    if not os.path.exists(DROPIN):
        return
    os.unlink(DROPIN)
    try:
        _systemctl("daemon-reload")
        if restart:
            # Not waiting: when this service is being stopped, systemd restarts
            # bluetooth only after that, and both would wait for each other.
            _systemctl("--no-block", "restart", "bluetooth")
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("could not restore bluetoothd: %s", e)


# --- addresses --------------------------------------------------------------
#
# A PC remembers a controller by its address: what it can do, and the key. Another
# kind of controller under the same address confuses it, so each has its own.

def separate_addresses(release=None):
    """Older kernels advertise the adapter's address whatever they are told."""
    version = re.match(r"(\d+)\.(\d+)", release or os.uname().release)
    return bool(version) and (int(version[1]), int(version[2])) >= (6, 16)


def make_address(adapter, identity):
    """A static random address, always the same for a Deck and a kind of controller."""
    digest = hashlib.sha256(f"{adapter} {identity}".encode()).digest()[:6]
    return bytes((digest[0] | 0xC0,)) + digest[1:]


def set_static_address(adapter, address):
    """Six zero bytes: none. The adapter has to be off."""
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI) as mgmt:
        # Python cannot bind to the management channel before 3.14
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.bind(mgmt.fileno(), struct.pack("<HHH", socket.AF_BLUETOOTH, 0xFFFF, 3), 6):
            raise OSError(ctypes.get_errno(), "management channel")
        mgmt.settimeout(3)
        mgmt.send(struct.pack("<HHH", _SET_STATIC_ADDRESS, adapter, 6) + address[::-1])
        while True:
            answer = mgmt.recv(1024)
            if len(answer) >= 9:
                event, _, _, command, status = struct.unpack_from("<HHHHB", answer)
                if event in (1, 2) and command == _SET_STATIC_ADDRESS:
                    if status:
                        raise OSError(f"static address: status {status}")
                    return


def keep_awake(adapter, on):
    """A radio that has to wake up first may lose the first request of a PC."""
    try:
        with open(f"/sys/class/bluetooth/hci{adapter}/device/../power/control", "w") as f:
            f.write("on" if on else "auto")
    except OSError as e:
        log.info("radio's power: %s", e)


# --- GATT database ----------------------------------------------------------

class Attribute:
    """A characteristic or descriptor exported to BlueZ."""

    def __init__(self, path, interface, uuid, parent, flags, value=b"", read=None, write=None):
        self.path, self.interface = path, interface
        self.value, self.read, self.write = value, read, write
        self.notifying = False
        owner = "Service" if interface == CHARACTERISTIC else "Characteristic"
        self.properties = {"UUID": Variant("s", uuid), owner: Variant("o", parent),
                           "Flags": Variant("as", flags)}


class GattApplication:
    """HID, and the battery service hosts expect next to it."""

    def __init__(self, controller, kind=STEAM):
        self._controller = controller
        self.attributes = []
        self.inputs = {}
        self.services = {}
        hid = self._service(0x1812)
        self._characteristic(hid, 0x2A4E, ["read", "write-without-response"], b"\x01")
        for report_id, size in kind.inputs:
            self.inputs[report_id] = self._report(
                hid, report_id, INPUT, ["encrypt-read", "notify"], value=bytes(size))
        for report_id, size in kind.outputs:
            self._report(hid, report_id, OUTPUT,
                         ["encrypt-read", "encrypt-write", "write-without-response"],
                         value=bytes(size),
                         write=lambda data, i=report_id: controller.output(i, data))
        if kind.feature:
            self._report(hid, kind.feature, FEATURE,
                         ["encrypt-read", "encrypt-write", "write-without-response"],
                         read=lambda: controller.feature_read().ljust(p.BLE_FEATURE_SIZE, b"\0"),
                         write=controller.feature_write)
        self._characteristic(hid, 0x2A4B, ["read"], kind.report_map)
        # HID 1.11, no country, remote wake and normally connectable
        self._characteristic(hid, 0x2A4A, ["read"], b"\x11\x01\x00\x03")
        self._characteristic(hid, 0x2A4C, ["write-without-response"])
        battery = self._service(0x180F)
        self.battery = self._characteristic(battery, 0x2A19, ["read", "notify"], b"\x64")

    def _service(self, uuid):
        path = f"{APP}/service{len(self.services)}"
        self.services[path] = {"UUID": Variant("s", _uuid(uuid)), "Primary": Variant("b", True)}
        return path

    def _add(self, attribute):
        self.attributes.append(attribute)
        return attribute

    def _characteristic(self, service, uuid, flags, value=b"", read=None, write=None):
        return self._add(Attribute(f"{service}/char{len(self.attributes):04d}", CHARACTERISTIC,
                                   _uuid(uuid), service, flags, value, read, write))

    def _report(self, service, report_id, kind, flags, **options):
        report = self._characteristic(service, 0x2A4D, flags, **options)
        self._add(Attribute(report.path + "/desc0", DESCRIPTOR, _uuid(0x2908), report.path,
                            ["read"], bytes((report_id, kind))))
        return report

    def managed_objects(self):
        objects = {path: {SERVICE: properties} for path, properties in self.services.items()}
        for a in self.attributes:
            objects[a.path] = {a.interface: a.properties}
        return objects


# --- transport --------------------------------------------------------------

class BlueZ:
    """The adapter under another name, pairing without questions and the paired
    hosts. A transport adds what it offers them in _register()."""

    name = "bluetooth"
    alias = p.PRODUCT_NAME
    hosts_file = "hosts.json"
    _needs = {ADAPTER}  # interfaces of a usable adapter

    def __init__(self, controller, state_dir):
        self._controller = controller
        self._hosts_file = os.path.join(state_dir, self.hosts_file)
        self._adapter_file = os.path.join(state_dir, "adapter.json")
        self._hosts = set(self._load(self._hosts_file, []))
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._bus = None
        self._active = threading.Event()
        self._pairing_until = 0.0
        self._supervisor = None
        self.message = message("starting")

    @staticmethod
    def _load(path, default):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    @staticmethod
    def _save(path, value):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(value, f)

    @property
    def connected(self):
        return self._active.is_set()

    @property
    def pairing(self):
        return time.monotonic() < self._pairing_until

    # --- lifecycle

    def start(self):
        try:
            self._configure()
            self._connect()
        except BaseException:
            self.stop()
            raise
        self._supervisor = threading.Thread(target=self._supervise, name="bluetooth", daemon=True)
        self._supervisor.start()

    def _configure(self):
        configure_daemon()

    def _connect(self):
        """Register everything with BlueZ, which may still be starting."""
        self._bus = bus = Bus()
        self._registered = True
        deadline = time.monotonic() + 20
        while True:
            try:
                self._adapter = self._find_adapter()
                break
            except DBusError:
                if time.monotonic() > deadline or self._stop.is_set():
                    raise Problem("bt_no_adapter") from None
                time.sleep(0.5)

        bus.export(AGENT_PATH, self._serve_agent)
        self._export(bus)
        self._prepare(deadline)
        self._power(True, deadline)
        # Our configuration already sets the name; only an alias the user chose
        # hides it, and only that one has to be remembered.
        alias = bus.get(BLUEZ, self._adapter, ADAPTER, "Alias")
        if not os.path.exists(self._adapter_file):  # else left behind by a crash
            self._save(self._adapter_file, {
                "alias": None if alias == self.alias else alias,
                "pairable": bool(bus.get(BLUEZ, self._adapter, ADAPTER, "Pairable"))})
        if alias != self.alias:
            self._set_adapter("Alias", Variant("s", self.alias))
        bus.call(BLUEZ, "/org/bluez", "org.bluez.AgentManager1", "RegisterAgent", "os",
                 AGENT_PATH, "NoInputNoOutput")
        bus.call(BLUEZ, "/org/bluez", "org.bluez.AgentManager1", "RequestDefaultAgent", "o",
                 AGENT_PATH)
        self._register(bus)
        self._hosts &= self._paired_devices()
        self.set_pairing(not self._hosts)

    def _prepare(self, deadline):
        """Before the adapter is used."""

    def _power(self, on, deadline):
        """A restarted bluetoothd powers the adapter itself and is busy meanwhile."""
        while bool(self._bus.get(BLUEZ, self._adapter, ADAPTER, "Powered")) != on:
            try:
                self._set_adapter("Powered", Variant("b", on))
            except DBusError as e:
                if time.monotonic() > deadline or self._stop.is_set():
                    raise Problem("bt_power", detail=str(e)) from None
                time.sleep(0.3)

    def _find_adapter(self):
        for path, interfaces in self._bluez_objects().items():
            if self._needs <= interfaces.keys():
                return path
        raise DBusError("NoAdapter")

    def _bluez_objects(self):
        return self._bus.call(BLUEZ, "/", OBJECTS, "GetManagedObjects")[0]

    def _paired_devices(self):
        return {path for path, i in self._bluez_objects().items()
                if DEVICE in i and i[DEVICE].get("Paired", Variant("b", False)).value}

    def _set_adapter(self, name, value):
        self._bus.set(BLUEZ, self._adapter, ADAPTER, name, value)

    def _supervise(self):
        """Close the pairing window in time and survive bluetoothd restarts."""
        was_pairing = True
        while not self._stop.wait(0.5):
            try:
                if self._bus.closed.is_set():
                    raise DBusError("Disconnected")
                if was_pairing and not self.pairing:
                    self._set_adapter("Pairable", Variant("b", False))
                was_pairing = self.pairing
                self._update_message()
                if int(time.monotonic()) % 5 == 0:
                    self._probe()
                    if not self._registered:
                        raise DBusError("Released")
            except (DBusError, OSError) as e:
                if self._stop.is_set():
                    return
                log.warning("Bluetooth lost (%s), registering again", e)
                self.message = message("bt_restarting")
                self._lost()
                self._bus.close()
                try:
                    self._connect()
                except (DBusError, OSError) as error:
                    log.warning("Bluetooth: %s", error)

    def _update_message(self):
        if self.connected:
            self.message = message("bt_connected")
        elif self.pairing:
            left = int(self._pairing_until - time.monotonic())
            self.message = message("bt_pairing", name=self.alias, seconds=max(0, left))
        else:
            self.message = message("bt_waiting")

    def set_pairing(self, enabled):
        self._pairing_until = time.monotonic() + PAIRING_SECONDS if enabled else 0.0
        self._set_adapter("Pairable", Variant("b", bool(enabled)))
        self._update_message()

    def stop(self):
        self._stop.set()
        if self._supervisor:
            self._supervisor.join(30)
        self._lost()
        if self._bus and not self._bus.closed.is_set():
            original = self._load(self._adapter_file, None)
            try:
                self._unregister()
                for path in self._hosts:
                    try:
                        self._bus.call(BLUEZ, path, DEVICE, "Disconnect", timeout=5)
                    except DBusError:
                        pass
                # BlueZ resets Pairable when the default agent goes away.
                self._bus.call(BLUEZ, "/org/bluez", "org.bluez.AgentManager1",
                               "UnregisterAgent", "o", AGENT_PATH)
                if original:
                    self._restore_pairable(original["pairable"])
                    if original["alias"] is not None:
                        self._set_adapter("Alias", Variant("s", original["alias"]))
                    os.unlink(self._adapter_file)
            except (AttributeError, DBusError, OSError) as e:
                log.warning("Bluetooth cleanup: %s", e)
            self._bus.close()
        restore_daemon()

    def _restore_pairable(self, value):
        for attempt in range(10):  # it is busy while it still resets it
            try:
                return self._set_adapter("Pairable", Variant("b", value))
            except DBusError as e:
                if "Busy" not in str(e) or attempt == 9:
                    raise
                time.sleep(0.1)

    def _serve_agent(self, message):
        if message.member in ("Release", "Cancel"):
            return None
        # Known hosts may reconnect; new ones only while pairing is open.
        device = message.body[0] if message.body else None
        if self.pairing or device in self._hosts:
            return None
        raise DBusError("org.bluez.Error.Rejected", "pairing is closed")

    def _remember(self, device):
        if device not in self._hosts:
            self._hosts.add(device)
            self._save(self._hosts_file, sorted(self._hosts))

    # --- for the transports

    def _export(self, bus):
        """Objects for BlueZ to call, before anything is registered."""

    def _register(self, bus):
        raise NotImplementedError

    def _unregister(self):
        pass

    def _probe(self):
        """Fails if bluetoothd has forgotten us."""
        self._bus.get(BLUEZ, self._adapter, ADAPTER, "Powered")

    def _lost(self):
        """No host any more."""
        raise NotImplementedError


class BluetoothTransport(BlueZ):
    """A controller over low energy."""

    _needs = {ADAPTER, "org.bluez.GattManager1"}

    def __init__(self, controller, state_dir, rate=250, kind=STEAM):
        self._kind = kind
        self.alias, self.hosts_file, self._identity = kind.name, kind.hosts_file, kind.identity
        old = kind.old_hosts_file
        if not separate_addresses() or old and self._load(os.path.join(state_dir, old), []):
            self._identity = None
            self.hosts_file = old or self.hosts_file
        self._storage = self._identity and os.path.join(state_dir, "bluetooth", self._identity)
        self._listeners_file = os.path.join(state_dir, f"{self._identity}-listeners.json")
        self._server = None  # ours, for an address bluetoothd does not serve
        super().__init__(controller, state_dir)
        self._interval = 1.0 / rate
        self._host = None
        self._sender = None

    def set_rate(self, rate):
        self._interval = 1.0 / rate

    def _configure(self):
        configure_daemon(low_energy_config(self._kind.name, self._kind.device_id), "",
                         self._storage)

    def _prepare(self, deadline):
        adapter = self._bus.get(BLUEZ, self._adapter, ADAPTER, "Address")
        self._address = make_address(adapter, self._identity) if self._identity else bytes(6)
        number = int(self._adapter.rsplit("hci", 1)[1])
        keep_awake(number, True)
        self._power(False, deadline)
        set_static_address(number, self._address)

    def _export(self, bus):
        self._app = GattApplication(self._controller, self._kind)
        bus.export(APP, self._serve_root)
        for attribute in self._app.attributes:
            bus.export(attribute.path, lambda m, a=attribute: self._serve_attribute(a, m))
        bus.export(ADVERT_PATH, self._serve_advertisement)
        bus.subscribe({"sender": BLUEZ, "interface": PROPERTIES,
                       "member": "PropertiesChanged"}, self._properties_changed)

    def _register(self, bus):
        if self._identity:
            self._serve()
        else:
            bus.call(BLUEZ, self._adapter, "org.bluez.GattManager1", "RegisterApplication",
                     "oa{sv}", APP, {})
        bus.call(BLUEZ, self._adapter, "org.bluez.LEAdvertisingManager1",
                 "RegisterAdvertisement", "oa{sv}", ADVERT_PATH, {})

    def _serve(self):
        self._close_server()
        table = att.Table(self._app, self.alias, _APPEARANCE, self._kind.device_id)
        self._server = att.Server(
            att.listen(self._address), table,
            lambda host: self._seen(f"{self._adapter}/dev_{host.replace(':', '_')}"),
            self._refresh, self._load(self._listeners_file, {}),
            lambda known: self._save(self._listeners_file, known))

    def _close_server(self):
        server, self._server = self._server, None
        if server:
            server.close()

    def stop(self):
        super().stop()
        self._close_server()
        if hasattr(self, "_adapter"):
            keep_awake(int(self._adapter.rsplit("hci", 1)[1]), False)

    def _unregister(self):
        # Silence first: a PC that reconnects while our services vanish
        # concludes that this is no controller and stops connecting.
        self._bus.call(BLUEZ, self._adapter, "org.bluez.LEAdvertisingManager1",
                       "UnregisterAdvertisement", "o", ADVERT_PATH)

    def _probe(self):
        self._bus.get(BLUEZ, self._adapter, "org.bluez.LEAdvertisingManager1",
                      "SupportedInstances")

    def _lost(self):
        self._set_host(None, False)

    # --- objects BlueZ calls

    def _serve_root(self, message):
        if message.member == "GetManagedObjects":
            return "a{oa{sa{sv}}}", (self._app.managed_objects(),)
        raise DBusError("org.freedesktop.DBus.Error.UnknownMethod", message.member)

    def _serve_attribute(self, attribute, message):
        member = message.member
        if member in ("ReadValue", "WriteValue"):
            options = message.body[-1]
            offset = options["offset"].value if "offset" in options else 0
            if "device" in options:
                self._seen(options["device"].value)
            if member == "ReadValue":
                value = attribute.read() if attribute.read else attribute.value
                return "ay", (value[offset:],)
            if offset:
                raise DBusError("org.bluez.Error.InvalidOffset")
            if attribute.write:
                attribute.write(message.body[0])
            else:
                attribute.value = message.body[0]
        elif member in ("StartNotify", "StopNotify"):
            attribute.notifying = member == "StartNotify"
            self._refresh()
        elif message.interface == PROPERTIES and member == "GetAll":
            return "a{sv}", (attribute.properties,)
        else:
            raise DBusError("org.freedesktop.DBus.Error.UnknownMethod", member)

    def _serve_advertisement(self, message):
        properties = {
            "Type": Variant("s", "peripheral"),
            "ServiceUUIDs": Variant("as", [_uuid(0x1812), _uuid(0x180F)]),
            "Appearance": Variant("q", _APPEARANCE),
            "LocalName": Variant("s", self.alias),
            "Discoverable": Variant("b", True),
        }
        if message.member == "GetAll":
            return "a{sv}", (properties,)
        if message.member == "GetManagedObjects":
            return "a{oa{sa{sv}}}", ({ADVERT_PATH: {ADVERTISEMENT: properties}},)
        if message.member == "Release":
            self._registered = False
            return None
        raise DBusError("org.freedesktop.DBus.Error.UnknownMethod", message.member)

    # --- connection state

    def _seen(self, device):
        """A host that reads or writes our reports is a PC using the controller."""
        if device == self._host:
            return
        self._set_host(device, True)

    def _properties_changed(self, message):
        interface, changed = message.body[0], message.body[1]
        if interface != DEVICE:
            return
        if "Paired" in changed and changed["Paired"].value and message.path == self._host:
            self._remember(message.path)
        if "Connected" in changed:
            if changed["Connected"].value:
                if message.path in self._hosts:
                    self._set_host(message.path, True)
            elif message.path == self._host:
                self._set_host(None, False)

    def _set_host(self, device, connected):
        with self._lock:
            self._host = device if connected else None
        self._refresh()

    def _refresh(self):
        """Hold the Deck's controls exactly while a host listens to them."""
        with self._lock:
            listening = bool(self._host and not self._stop.is_set()
                             and self._app.inputs[self._kind.state_report].notifying)
            if listening == self._active.is_set():
                return
            if listening:
                self._remember(self._host)
                self._pairing_until = 0.0
                self._active.set()
                self._controller.attach()
                self._sender = threading.Thread(target=self._send, name="bt-send", daemon=True)
                self._sender.start()
            else:
                self._active.clear()
                self._sender.join(2)
                self._controller.detach()

    def _send(self):
        """Newest state at a steady pace; a slow link drops samples, not time."""
        due = time.monotonic()
        while self._active.is_set():
            report = self._controller.next_report(0.2, bluetooth=True)
            if not report:
                continue
            report_id, body = report
            attribute = self._app.inputs[report_id]
            attribute.value = body
            try:
                if attribute.notifying:
                    self._notify(attribute, body)
                if report_id == p.REPORT_BATTERY:
                    level = body[1:2]
                else:
                    level = bytes((getattr(self._controller, "charge", self._app.battery.value[0]),))
                if level != self._app.battery.value:
                    self._app.battery.value = level
                    if self._app.battery.notifying:
                        self._notify(self._app.battery, level)
            except OSError:
                return
            if report_id == self._kind.state_report:
                now = time.monotonic()
                due = max(due + self._interval, now)
                time.sleep(due - now)

    def _notify(self, attribute, value):
        if self._server:
            self._server.notify(attribute, value)
            return
        self._bus.emit(attribute.path, PROPERTIES, "PropertiesChanged", "sa{sv}as",
                       CHARACTERISTIC, {"Value": Variant("ay", value)}, [])
