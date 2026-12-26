"""What a controller can do, told to a PC over low energy (the ATT protocol).

bluetoothd answers only under the adapter's own address. A controller with an address
of its own needs this server: it takes the same GattApplication and serves it there.
Pairing and advertising stay with bluetoothd and the kernel.
"""

import ctypes
import logging
import os
import select
import socket
import struct
import threading

log = logging.getLogger(__name__)

_CID = 4
_LE_RANDOM = 2
_SOL_BLUETOOTH, _BT_SECURITY = 274, 4
_ENCRYPTED = 2  # security level "medium"
MTU = 517
_SEND_BUFFER = 4096  # a few reports: a slow link must not collect old ones

_PRIMARY, _INCLUDE, _CHARACTERISTIC, _CCC = 0x2800, 0x2802, 0x2803, 0x2902
_READ, _WRITE_COMMAND, _WRITE, _NOTIFY, _INDICATE = 0x02, 0x04, 0x08, 0x10, 0x20
_BASE = bytes.fromhex("fb349b5f80000080001000000000")  # of 16-bit UUIDs, little endian

BAD_HANDLE, NO_READ, NO_WRITE, BAD_PDU, NOT_PAIRED = 1, 2, 3, 4, 5
UNSUPPORTED, BAD_OFFSET, NOT_FOUND, UNLIKELY, BAD_GROUP = 6, 7, 0x0A, 0x0E, 0x10


class AttError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class Entry:
    """One row of the table: an attribute with a handle."""

    def __init__(self, handle, uuid, value=b"", source=None, flags=("read",), end=0):
        self.handle, self.uuid, self.value, self.source = handle, uuid, value, source
        self.flags, self.end = flags, end  # end: the last handle of a service

    def read(self):
        if not self.source:
            return self.value
        return self.source.read() if self.source.read else self.source.value


def _short(uuid):
    return int(uuid[4:8], 16)


class Table:
    def __init__(self, app, name, appearance, device_id):
        self.entries = []
        self.values = {}  # attribute -> the entry of its value
        vendor, product, version = (int(part, 16) for part in device_id.split(":")[1:])
        self._service(0x1800, (
            (0x2A00, _READ, name.encode()), (0x2A01, _READ, struct.pack("<H", appearance)),
            (0x2A04, _READ, struct.pack("<4H", 6, 9, 0, 400))))  # 7.5-11.25 ms, 4 s
        self._service(0x1801, ((0x2A05, _INDICATE, bytes(4)),))
        self._service(0x180A, ((0x2A50, _READ, struct.pack("<BHHH", 2, vendor, product, version)),))
        for path, service in app.services.items():
            start = self._add(_PRIMARY, struct.pack("<H", _short(service["UUID"].value)))
            for a in app.attributes:
                if not a.path.startswith(path + "/"):
                    continue
                flags = a.properties["Flags"].value
                uuid = _short(a.properties["UUID"].value)
                if "Service" in a.properties:
                    properties = (_READ * ("read" in flags or "encrypt-read" in flags)
                                  | _WRITE_COMMAND * ("write-without-response" in flags)
                                  | _WRITE * ("encrypt-write" in flags)
                                  | _NOTIFY * ("notify" in flags))
                    self._declare(properties, uuid)
                    self.values[a] = self._add(uuid, source=a, flags=flags)
                    if "notify" in flags:
                        self._add(_CCC, source=a, flags=flags)
                else:
                    self._add(uuid, source=a, flags=flags)
            start.end = len(self.entries)

    def _add(self, uuid, value=b"", **options):
        self.entries.append(Entry(len(self.entries) + 1, uuid, value, **options))
        return self.entries[-1]

    def _declare(self, properties, uuid):
        self._add(_CHARACTERISTIC, struct.pack("<BHH", properties, len(self.entries) + 2, uuid))

    def _service(self, uuid, characteristics):
        start = self._add(_PRIMARY, struct.pack("<H", uuid))
        for kind, properties, value in characteristics:
            self._declare(properties, kind)
            self._add(kind, value, flags=("read",) if properties & _READ else ())
            if properties & _INDICATE:
                self._add(_CCC)
        start.end = len(self.entries)

    def between(self, first, last):
        if not first or first > last:
            raise AttError(BAD_HANDLE)
        return self.entries[first - 1:last]

    def __getitem__(self, handle):
        if not 0 < handle <= len(self.entries):
            raise AttError(BAD_HANDLE)
        return self.entries[handle - 1]


class Connection:
    """One host. table: what it may ask for; changed(): it listens to something else."""

    def __init__(self, sock, table, changed, subscribed=()):
        self._sock, self._table, self._changed = sock, table, changed
        self._mtu = 23
        self.encrypted = False
        self.subscribed = set(subscribed)  # handles of values

    def _check(self, need):
        if need and not self.encrypted:
            self.update()
            if not self.encrypted:
                raise AttError(NOT_PAIRED)

    def update(self):
        """Notice when the link becomes encrypted; a paired host then goes on listening."""
        if not self.encrypted and self._security() >= _ENCRYPTED:
            self.encrypted = True
            self._changed(self)

    def _security(self):
        return self._sock.getsockopt(_SOL_BLUETOOTH, _BT_SECURITY, 2)[0]

    def listens(self, attribute):
        return self.encrypted and self._table.values[attribute].handle in self.subscribed

    def notify(self, attribute, value):
        handle = self._table.values[attribute].handle
        self._sock.send(struct.pack("<BH", 0x1B, handle) + value[:self._mtu - 3])

    def close(self):
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()

    def run(self):
        poll = select.poll()
        poll.register(self._sock, select.POLLIN)
        while True:
            ready = poll.poll(None if self.encrypted else 100)
            self.update()
            if ready:
                data = self._sock.recv(1024)
                if not data:
                    return
                answer = self.handle(data)
                if answer:
                    self._sock.send(answer)

    # --- requests

    def handle(self, data):
        code = data[0]
        handler = self._HANDLERS.get(code)
        if not handler:  # commands and confirmations get no answer
            return None if code & 0x40 or code == 0x1E else self._error(code, 0, UNSUPPORTED)
        handle = struct.unpack_from("<H", data, 1)[0] if len(data) >= 3 else 0
        try:
            answer = handler(self, data[1:])
        except AttError as e:
            answer = self._error(code, handle, e.code)
        except struct.error:
            answer = self._error(code, 0, BAD_PDU)
        except Exception:
            log.exception("request %s", data.hex(" "))
            answer = self._error(code, handle, UNLIKELY)
        return None if code & 0x40 else answer and answer[:self._mtu]

    @staticmethod
    def _error(code, handle, error):
        return struct.pack("<BBHB", 1, code, handle, error)

    def _exchange_mtu(self, body):
        theirs, = struct.unpack("<H", body)
        self._mtu = max(23, min(MTU, theirs))
        return b"\x03" + struct.pack("<H", MTU)

    def _find_information(self, body):
        entries = self._table.between(*struct.unpack("<HH", body))
        if not entries:
            raise AttError(NOT_FOUND)
        room = (self._mtu - 2) // 4
        return b"\x05\x01" + b"".join(struct.pack("<HH", e.handle, e.uuid) for e in entries[:room])

    def _find_by_value(self, body):
        first, last, uuid = struct.unpack_from("<HHH", body)
        found = [struct.pack("<HH", e.handle, e.end) for e in self._table.between(first, last)
                 if e.uuid == uuid == _PRIMARY and e.value == self._uuid(body[6:])]
        if not found:
            raise AttError(NOT_FOUND)
        return b"\x07" + b"".join(found[:(self._mtu - 1) // 4])

    @staticmethod
    def _uuid(data):
        """Two bytes, also of the long form."""
        if len(data) == 16 and data[:12] == _BASE[:12] and data[14:] == bytes(2):
            return data[12:14]
        return data

    def _type(self, body):
        first, last = struct.unpack_from("<HH", body)
        uuid = self._uuid(body[4:])
        if len(body) not in (6, 20):
            raise AttError(BAD_PDU)
        kind = int.from_bytes(uuid, "little")
        return [e for e in self._table.between(first, last) if e.uuid == kind], kind

    def _read_by_type(self, body):
        entries, _ = self._type(body)
        if not entries:
            raise AttError(NOT_FOUND)
        out = b""
        size = None
        for e in entries:
            try:
                value = self._value(e)[:min(253, self._mtu - 4)]
            except AttError as error:
                if not out:
                    raise AttError(error.code) from None
                break
            if size not in (None, len(value)) or len(out) + 2 + len(value) > self._mtu - 2:
                break
            size = len(value)
            out += struct.pack("<H", e.handle) + value
        return bytes((9, size + 2)) + out

    def _read_by_group(self, body):
        entries, kind = self._type(body)
        if kind != _PRIMARY:
            raise AttError(BAD_GROUP)
        if not entries:
            raise AttError(NOT_FOUND)
        return b"\x11\x06" + b"".join(struct.pack("<HH", e.handle, e.end) + e.value
                                      for e in entries[:(self._mtu - 2) // 6])

    def _value(self, entry):
        if entry.uuid == _CCC:
            on = entry.source and self._table.values[entry.source].handle in self.subscribed
            return struct.pack("<H", bool(on))
        if not {"read", "encrypt-read"} & set(entry.flags):
            raise AttError(NO_READ)
        self._check("encrypt-read" in entry.flags)
        return entry.read()

    def _read(self, body):
        handle, = struct.unpack("<H", body)
        return b"\x0b" + self._value(self._table[handle])

    def _read_blob(self, body):
        handle, offset = struct.unpack("<HH", body)
        value = self._value(self._table[handle])
        if offset > len(value):
            raise AttError(BAD_OFFSET)
        return b"\x0d" + value[offset:]

    def _read_multiple(self, body):
        handles = [handle for handle, in struct.iter_unpack("<H", body)]
        return b"\x0f" + b"".join(self._value(self._table[handle]) for handle in handles)

    def _write(self, body):
        handle, = struct.unpack_from("<H", body)
        entry, value = self._table[handle], body[2:]
        if entry.uuid == _CCC:
            if entry.source:
                self._check("encrypt-read" in entry.flags)
                target = self._table.values[entry.source].handle
                (self.subscribed.add if value[:1] == b"\x01" else self.subscribed.discard)(target)
                self._changed(self)
        elif {"encrypt-write", "write-without-response"} & set(entry.flags):
            self._check("encrypt-write" in entry.flags)
            if entry.source.write:
                entry.source.write(value)
            else:
                entry.source.value = value
        else:
            raise AttError(NO_WRITE)
        return b"\x13"

    _HANDLERS = {0x02: _exchange_mtu, 0x04: _find_information, 0x06: _find_by_value,
                 0x08: _read_by_type, 0x0A: _read, 0x0C: _read_blob, 0x0E: _read_multiple,
                 0x10: _read_by_group, 0x12: _write, 0x52: _write}


def listen(address, adapter=0):
    """A listening socket for ATT on a static random address."""
    server = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    # Python cannot name the type of the address before 3.14
    where = struct.pack("<HH6sHBx", socket.AF_BLUETOOTH, 0, address[::-1], _CID, _LE_RANDOM)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.bind(server.fileno(), where, len(where)):
        error = ctypes.get_errno()
        server.close()
        raise OSError(error, os.strerror(error))
    server.listen(2)
    return server


class Server:
    """seen(host): it uses the controller; refresh(): who listens to what has changed.
    known: what each host listened to before, by its address; saved by save()."""

    def __init__(self, server, table, seen, refresh, known, save):
        self._server, self._table = server, table
        self._seen, self._refresh, self._known, self._save = seen, refresh, known, save
        self._connections = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._accept, name="att", daemon=True).start()

    def _accept(self):
        while True:
            try:
                sock, address = self._server.accept()
            except OSError:
                return
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, _SEND_BUFFER)
            except OSError:
                pass
            self.serve(sock, address[0])

    def serve(self, sock, host):
        connection = Connection(sock, self._table, self._changed, self._known.get(host, ()))
        with self._lock:
            self._connections[connection] = host
        log.info("host %s connected", host[-5:])
        threading.Thread(target=self._run, args=(connection, host), name="att-host",
                         daemon=True).start()

    def _run(self, connection, host):
        try:
            connection.run()
        except OSError as e:
            log.info("host %s: %s", host[-5:], e)
        with self._lock:
            self._connections.pop(connection, None)
        connection.close()
        log.info("host %s disconnected", host[-5:])
        self._update()

    def _changed(self, connection):
        with self._lock:
            host = self._connections.get(connection)
        if not host or not connection.encrypted:
            return
        self._seen(host)
        if sorted(connection.subscribed) != sorted(self._known.get(host, ())):
            self._known[host] = sorted(connection.subscribed)
            self._save(self._known)
        self._update()

    def _update(self):
        with self._lock:
            for attribute in self._table.values:
                attribute.notifying = any(c.listens(attribute) for c in self._connections)
        self._refresh()

    def notify(self, attribute, value):
        with self._lock:
            connections = [c for c in self._connections if c.listens(attribute)]
        for connection in connections:
            try:
                connection.notify(attribute, value)
            except OSError:  # it is about to be noticed that it has gone
                pass

    def close(self):
        try:
            self._server.shutdown(socket.SHUT_RDWR)  # wakes accept()
        except OSError:
            pass
        self._server.close()
        with self._lock:
            connections = list(self._connections)
        for connection in connections:
            connection.close()
