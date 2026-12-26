import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from sdcontroller import bluetooth as bt, dbus, protocol as p
from sdcontroller.core import Controller
from sdcontroller.dbus import CALL, ERROR, RETURN, SIGNAL, Message, Variant, decode
from sdcontroller.protocol import PadState
from tests.fakes import FakePad

HOST = "/org/bluez/hci0/dev_AA"


class Marshalling(unittest.TestCase):
    def test_known_bytes(self):
        """A Hello call exactly as libdbus sends it (field order aside)."""
        m = Message(CALL, path="/org/freedesktop/DBus", interface="org.freedesktop.DBus",
                    member="Hello", destination="org.freedesktop.DBus", serial=1)
        self.assertEqual(
            m.encode(),
            b"l\x01\x00\x01\x00\x00\x00\x00\x01\x00\x00\x00\x6d\x00\x00\x00"
            b"\x01\x01o\x00\x15\x00\x00\x00/org/freedesktop/DBus\x00\x00\x00"
            b"\x02\x01s\x00\x14\x00\x00\x00org.freedesktop.DBus\x00\x00\x00\x00"
            b"\x03\x01s\x00\x05\x00\x00\x00Hello\x00\x00\x00"
            b"\x06\x01s\x00\x14\x00\x00\x00org.freedesktop.DBus\x00\x00\x00\x00")

    def test_round_trip(self):
        signature = "ya{oa{sa{sv}}}(nq)asayb"
        body = (7, {"/a": {"i": {"p": Variant("as", ["x", "yy"]), "q": Variant("ay", b"\1\2")}},
                    "/b": {}}, (-2, 3), [], b"abc", True)
        data = Message(SIGNAL, signature, body, path="/", interface="a.b", member="C",
                       serial=9).encode()
        for cut in (0, 10, len(data) - 1):
            self.assertEqual(decode(data[:cut]), (None, 0))
        message, used = decode(data + b"next")
        self.assertEqual((used, message.body), (len(data), body))


class FakeBluez:
    """The bus and bluetoothd on the other end of a socket pair."""

    def __init__(self):
        self.client, self.sock = socket.socketpair()
        self.calls, self.signals, self.replies = [], [], {}
        self.serial = 1000
        self.busy = 2
        self.properties = {"Alias": Variant("s", "steamdeck"), "Powered": Variant("b", False),
                           "Pairable": Variant("b", True)}
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def send(self, message):
        with self.lock:
            self.serial += 1
            message.serial = self.serial
            self.sock.sendall(message.encode())
            return self.serial

    def ask(self, path, interface, member, signature="", *args):
        event = threading.Event()
        with self.lock:
            serial = self.serial + 1
            self.replies[serial] = [event, None]
        assert self.send(Message(CALL, signature, args, path=path, interface=interface,
                                 member=member, sender=":1.2")) == serial
        assert event.wait(3), member
        return self.replies[serial][1]

    def _run(self):
        data = b""
        while b"\r\n" not in data:
            data += self.sock.recv(100)
        self.sock.sendall(b"OK 1234\r\n")
        data = b""
        while b"BEGIN\r\n" not in data:
            data += self.sock.recv(100)
        data = data.split(b"BEGIN\r\n", 1)[1]
        while True:
            message, used = decode(data)
            if message:
                data = data[used:]
                self._handle(message)
                continue
            try:
                chunk = self.sock.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            data += chunk

    def _handle(self, m):
        if m.kind == SIGNAL:
            self.signals.append(m)
        elif m.kind == CALL:
            self.calls.append(m)
            signature, body = "", ()
            if m.member == "Hello":
                signature, body = "s", (":1.9",)
            elif m.member == "GetManagedObjects":
                signature, body = "a{oa{sa{sv}}}", ({"/org/bluez/hci0": {
                    bt.ADAPTER: {}, "org.bluez.GattManager1": {}}},)
            elif m.member == "Get":
                signature, body = "v", (self.properties.get(m.body[1], Variant("s", "")),)
            elif m.member == "Set" and m.body[1] == "Powered" and self.busy:
                self.busy -= 1
                self.send(Message(ERROR, "", (), reply_to=m.serial, error="org.bluez.Error.Busy"))
                return
            elif m.member == "Set":
                self.properties[m.body[1]] = m.body[2]
            self.send(Message(RETURN, signature, body, reply_to=m.serial))
        else:
            waiter = self.replies.get(m.reply_to)
            if waiter:
                waiter[1] = m
                waiter[0].set()

    def connected(self, value):
        self.send(Message(SIGNAL, "sa{sv}as", (bt.DEVICE, {"Connected": Variant("b", value)}, []),
                          path=HOST, interface=bt.PROPERTIES, member="PropertiesChanged",
                          sender=":1.2"))


def wait(condition, timeout=3):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timeout")
        time.sleep(0.005)


class Transport(unittest.TestCase):
    separate = False

    def setUp(self):
        self.bluez = FakeBluez()
        self.addCleanup(self.bluez.sock.close)
        self.addCleanup(self.bluez.client.close)
        self.pad = FakePad()
        self.pad.sample = PadState(buttons=p.Buttons.A, lx=123)
        self.controller = Controller("F1", "M1", self.pad, lambda: (55, False, 0))
        self.addresses = []
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        real = dbus.Bus
        for name, value in (("configure_daemon", lambda *a: None), ("restore_daemon", lambda: None),
                            ("Bus", lambda: real(self.bluez.client)),
                            ("separate_addresses", lambda: self.separate),
                            ("keep_awake", lambda *a: None),
                            ("set_static_address", lambda *a: self.addresses.append(a))):
            patch = mock.patch.object(bt, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.t = bt.BluetoothTransport(self.controller, directory.name, 125)
        self.t.start()
        self.addCleanup(self.t.stop)

    def attribute(self, report_id, kind):
        for a in self.t._app.attributes:
            if a.interface == bt.DESCRIPTOR and a.value == bytes((report_id, kind)):
                return a.properties["Characteristic"].value
        raise KeyError(report_id)

    def ask(self, path, member, *args):
        signature = {"ReadValue": "a{sv}", "WriteValue": "aya{sv}"}.get(member, "")
        return self.bluez.ask(path, bt.CHARACTERISTIC, member, signature, *args)

    def subscribe(self):
        options = {"device": Variant("o", HOST)}
        report_map = next(a.path for a in self.t._app.attributes if a.value == p.BLE_REPORT_MAP)
        self.assertEqual(self.ask(report_map, "ReadValue", options).body[0], p.BLE_REPORT_MAP)
        options["offset"] = Variant("q", 300)
        self.assertEqual(self.ask(report_map, "ReadValue", options).body[0],
                         p.BLE_REPORT_MAP[300:])
        self.ask(self.attribute(0x45, 1), "StartNotify")

    def test_objects_are_complete(self):
        reply = self.bluez.ask(bt.APP, bt.OBJECTS, "GetManagedObjects")
        objects = reply.body[0]
        characteristics = [i[bt.CHARACTERISTIC] for i in objects.values() if bt.CHARACTERISTIC in i]
        self.assertEqual(len(characteristics), 4 + 6 + 10 + 1 + 1)
        for c in characteristics:
            self.assertIn(c["Service"].value, objects)
        members = [c.member for c in self.bluez.calls]
        for member in ("RegisterAgent", "RegisterApplication", "RegisterAdvertisement"):
            self.assertIn(member, members)
        advert = self.bluez.ask(bt.ADVERT_PATH, bt.PROPERTIES, "GetAll", "s", bt.ADVERTISEMENT)
        self.assertEqual(advert.body[0]["Appearance"], Variant("q", 0x03C4))

    def test_input_flows_only_while_a_host_listens(self):
        self.assertFalse(self.controller.attached)
        self.subscribe()
        wait(lambda: self.t.connected)
        path = self.attribute(0x45, 1)
        wait(lambda: len([s for s in self.bluez.signals if s.path == path]) > 10)
        value = [s for s in self.bluez.signals if s.path == path][0].body[1]["Value"].value
        self.assertEqual((len(value), value[1]), (45, 1))
        self.bluez.connected(False)
        wait(lambda: not self.controller.attached)
        wait(lambda: self.pad.opened == self.pad.closed)
        self.bluez.connected(True)  # a bonded host stays subscribed
        wait(lambda: self.controller.attached)

    def test_pace(self):
        self.subscribe()
        wait(lambda: self.t.connected)
        path = self.attribute(0x45, 1)
        time.sleep(1)
        count = len([s for s in self.bluez.signals if s.path == path])
        self.assertLess(count, 145)
        self.assertGreater(count, 30)

    def test_commands_and_haptics(self):
        self.subscribe()
        feature = self.attribute(1, 3)
        for prefix in (b"", b"\x01"):
            self.ask(feature, "WriteValue", prefix + b"\xae\x15\x01", {})
            answer = self.ask(feature, "ReadValue", {}).body[0]
            self.assertEqual((len(answer), answer[:5]), (64, b"\xae\x14\x01F1"))
        self.ask(self.attribute(0x80, 2), "WriteValue", bytes.fromhex("00000005000006" "0000"), {})
        wait(lambda: p.deck_rumble(5, 6) in self.pad.commands)

    def test_adapter_is_powered_and_alias_restored(self):
        self.assertEqual((self.bluez.busy, self.bluez.properties["Powered"].value), (0, True))
        self.assertEqual(self.bluez.properties["Alias"].value, p.PRODUCT_NAME)
        self.t.set_pairing(False)
        self.t.stop()
        self.assertEqual(self.bluez.properties["Alias"].value, "steamdeck")
        self.assertTrue(self.bluez.properties["Pairable"].value)

    def test_every_kind_has_its_own_address_and_pairings(self):
        from sdcontroller import gamepads
        self.assertEqual(self.addresses, [(0, bytes(6))])
        address = bt.make_address("A", "steam")
        self.assertEqual((len(address), address[0] & 0xC0), (6, 0xC0))
        make = lambda kind=bt.STEAM: bt.BluetoothTransport(self.controller, folder, 125, kind)
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(bt, "separate_addresses", lambda: True):
            steam, xbox = make(), make(gamepads.XBOX_BLUETOOTH)
            self.assertNotEqual(steam._storage, xbox._storage)
            self.assertNotEqual(*(bt.make_address("A", t._identity) for t in (steam, xbox)))
            with mock.patch.object(bt, "separate_addresses", lambda: False):
                self.assertEqual((make()._storage, make()._hosts_file[-10:]), (None, "hosts.json"))
            # PCs paired with an older version know the adapter's address
            bt.BlueZ._save(os.path.join(folder, "hosts.json"), [HOST])
            self.assertEqual((make()._storage, make()._hosts), (None, {HOST}))
            self.assertTrue(make(gamepads.XBOX_BLUETOOTH)._storage)

    def test_pairing_window(self):
        self.assertTrue(self.t.pairing)
        ask = lambda: self.bluez.ask(bt.AGENT_PATH, bt.AGENT, "RequestAuthorization", "o", HOST)
        self.assertEqual(ask().kind, RETURN)
        self.t.set_pairing(False)
        self.assertEqual(ask().error, "org.bluez.Error.Rejected")


class DaemonConfig(unittest.TestCase):
    def test_kernels(self):
        for release, new in (("6.11.11-valve12-1-neptune-611", False), ("6.16.12-valve", True),
                             ("7.2.15-valve-stable3.9", True), ("x", False)):
            self.assertEqual(bt.separate_addresses(release), new)

    def test_storage(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(
                bt, DROPIN=folder + "/d.conf", DROPIN_DIR=folder, RUNTIME=folder,
                RUNTIME_CONF=folder + "/c", _systemctl=mock.DEFAULT,
                _daemon_command=lambda: "bluetoothd"):
            bt.configure_daemon({}, "", folder + "/keys")
            with open(folder + "/d.conf") as f:
                self.assertIn(f"\nBindPaths={folder}/keys:/var/lib/bluetooth\n", f.read())
            self.assertTrue(os.path.isdir(folder + "/keys"))

    def test_overrides(self):
        text = bt.make_config("[General]\nName = X\n#ControllerMode = dual\nFastConnectable=true\n"
                              "\n[Policy]\nAutoEnable=true\n")
        self.assertIn("DeviceID=usb:28DE:1303:0100", text)
        self.assertNotIn("Name = X", text)
        self.assertLess(text.index("ControllerMode=le"), text.index("[Policy]"))
        for line in ("FastConnectable=true", "AutoEnable=true", "[LE]", "MinConnectionInterval=6",
                     "MinAdvertisementInterval=48"):
            self.assertIn(line, text)
        self.assertEqual(text.count("[General]"), 1)

    def test_restoring_does_not_wait_for_bluetooth(self):
        """systemd would hold that restart back until this service has stopped."""
        with tempfile.NamedTemporaryFile(delete=False) as dropin:
            pass
        with mock.patch.object(bt, "DROPIN", dropin.name), \
                mock.patch.object(bt, "_systemctl") as systemctl:
            bt.restore_daemon()
        self.assertEqual(systemctl.call_args.args, ("--no-block", "restart", "bluetooth"))
