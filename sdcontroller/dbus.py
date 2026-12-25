"""A small D-Bus client and object server on the standard library alone.

SteamOS has a read-only system, so the service must not need extra packages.
Only what talking to BlueZ takes is here; file descriptors are not supported.
"""

import logging
import os
import queue
import socket
import struct
import threading

log = logging.getLogger(__name__)

CALL, RETURN, ERROR, SIGNAL = 1, 2, 3, 4
_NO_REPLY = 1
_PATH, _INTERFACE, _MEMBER, _ERROR_NAME, _REPLY, _DEST, _SENDER, _SIGNATURE = range(1, 9)
_HEADER_TYPES = {_PATH: "o", _INTERFACE: "s", _MEMBER: "s", _ERROR_NAME: "s",
                 _REPLY: "u", _DEST: "s", _SENDER: "s", _SIGNATURE: "g"}
_FIXED = {"y": ("B", 1), "b": ("I", 4), "n": ("h", 2), "q": ("H", 2), "i": ("i", 4),
          "u": ("I", 4), "x": ("q", 8), "t": ("Q", 8), "d": ("d", 8), "h": ("I", 4)}
_ALIGN = {"s": 4, "o": 4, "g": 1, "v": 1, "a": 4, "(": 8, "{": 8}


class DBusError(Exception):
    def __init__(self, name, message=""):
        super().__init__(f"{name}: {message}" if message else name)
        self.name = name


class Variant:
    __slots__ = ("signature", "value")

    def __init__(self, signature, value):
        self.signature, self.value = signature, value

    def __eq__(self, other):
        return (isinstance(other, Variant)
                and (self.signature, self.value) == (other.signature, other.value))

    def __repr__(self):
        return f"Variant({self.signature!r}, {self.value!r})"


def _end(signature, i):
    """Index just past the single complete type that starts at i."""
    c = signature[i]
    if c == "a":
        return _end(signature, i + 1)
    if c in "({":
        close = ")" if c == "(" else "}"
        i += 1
        while signature[i] != close:
            i = _end(signature, i)
    return i + 1


def split_signature(signature):
    out, i = [], 0
    while i < len(signature):
        end = _end(signature, i)
        out.append(signature[i:end])
        i = end
    return out


def _alignment(signature):
    c = signature[0]
    return _FIXED[c][1] if c in _FIXED else _ALIGN[c]


def _pad(buffer, alignment):
    buffer.extend(bytes(-len(buffer) % alignment))


def _put(buffer, signature, value):
    c = signature[0]
    if c in _FIXED:
        code, size = _FIXED[c]
        _pad(buffer, size)
        buffer += struct.pack("<" + code, value)
    elif c in "so":
        data = value.encode()
        _pad(buffer, 4)
        buffer += struct.pack("<I", len(data)) + data + b"\0"
    elif c == "g":
        data = value.encode()
        buffer += bytes((len(data),)) + data + b"\0"
    elif c == "v":
        _put(buffer, "g", value.signature)
        _put(buffer, value.signature, value.value)
    elif c == "a":
        element = signature[1:]
        _pad(buffer, 4)
        at = len(buffer)
        buffer += bytes(4)
        _pad(buffer, _alignment(element))
        start = len(buffer)
        if element == "y":
            buffer += bytes(value)
        elif element[0] == "{":
            key, item = split_signature(element[1:-1])
            for k, v in value.items():
                _pad(buffer, 8)
                _put(buffer, key, k)
                _put(buffer, item, v)
        else:
            for v in value:
                _put(buffer, element, v)
        struct.pack_into("<I", buffer, at, len(buffer) - start)
    else:  # struct
        _pad(buffer, 8)
        for s, v in zip(split_signature(signature[1:-1]), value):
            _put(buffer, s, v)


def _get(data, at, signature, order="<"):
    c = signature[0]
    alignment = _alignment(signature)
    at += -at % alignment
    if c in _FIXED:
        code, size = _FIXED[c]
        value, = struct.unpack_from(order + code, data, at)
        return (bool(value) if c == "b" else value), at + size
    if c in "so":
        size, = struct.unpack_from(order + "I", data, at)
        return data[at + 4:at + 4 + size].decode(), at + 5 + size
    if c == "g":
        size = data[at]
        return data[at + 1:at + 1 + size].decode(), at + 2 + size
    if c == "v":
        inner, at = _get(data, at, "g", order)
        value, at = _get(data, at, inner, order)
        return Variant(inner, value), at
    if c == "a":
        element = signature[1:]
        size, = struct.unpack_from(order + "I", data, at)
        at += 4
        at += -at % _alignment(element)
        end = at + size
        if element == "y":
            return bytes(data[at:end]), end
        if element[0] == "{":
            key, item = split_signature(element[1:-1])
            out = {}
            while at < end:
                at += -at % 8
                k, at = _get(data, at, key, order)
                out[k], at = _get(data, at, item, order)
            return out, at
        items = []
        while at < end:
            v, at = _get(data, at, element, order)
            items.append(v)
        return items, at
    values = []
    for s in split_signature(signature[1:-1]):
        v, at = _get(data, at, s, order)
        values.append(v)
    return tuple(values), at


class Message:
    def __init__(self, kind, signature="", body=(), flags=0, serial=0, **fields):
        self.kind, self.flags, self.serial = kind, flags, serial
        self.signature, self.body = signature, tuple(body)
        self.path = fields.get("path")
        self.interface = fields.get("interface")
        self.member = fields.get("member")
        self.error = fields.get("error")
        self.reply_to = fields.get("reply_to")
        self.destination = fields.get("destination")
        self.sender = fields.get("sender")

    def encode(self):
        body = bytearray()
        for s, v in zip(split_signature(self.signature), self.body):
            _put(body, s, v)
        fields = [(code, Variant(_HEADER_TYPES[code], value)) for code, value in (
            (_PATH, self.path), (_INTERFACE, self.interface), (_MEMBER, self.member),
            (_ERROR_NAME, self.error), (_REPLY, self.reply_to), (_DEST, self.destination),
            (_SENDER, self.sender), (_SIGNATURE, self.signature or None)) if value is not None]
        out = bytearray(struct.pack("<cBBBII", b"l", self.kind, self.flags, 1,
                                    len(body), self.serial))
        _put(out, "a(yv)", fields)
        _pad(out, 8)
        return bytes(out + body)


def decode(data):
    """(message, bytes used), or (None, 0) when data is not a whole message yet."""
    if len(data) < 16:
        return None, 0
    order = "<" if data[0:1] == b"l" else ">"
    kind, flags, _, body_size, serial, fields_size = struct.unpack_from(order + "xBBBIII", data)
    start = 16 + fields_size
    start += -start % 8
    if len(data) < start + body_size:
        return None, 0
    data = bytes(data[:start + body_size])
    fields = {code: v.value for code, v in _get(data, 12, "a(yv)", order)[0]}
    signature = fields.get(_SIGNATURE, "")
    body, payload, at = [], data[start:], 0
    for s in split_signature(signature):
        value, at = _get(payload, at, s, order)
        body.append(value)
    return Message(
        kind, signature, body, flags, serial, path=fields.get(_PATH),
        interface=fields.get(_INTERFACE), member=fields.get(_MEMBER),
        error=fields.get(_ERROR_NAME), reply_to=fields.get(_REPLY),
        destination=fields.get(_DEST), sender=fields.get(_SENDER)), len(data)


class Bus:
    """A bus connection. Incoming calls and signals run on one worker thread,
    in order, so handlers may themselves make blocking calls elsewhere."""

    def __init__(self, sock=None, address="/run/dbus/system_bus_socket"):
        if sock is None:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.connect(address)
        self._sock = sock
        self._send_lock = threading.Lock()
        self._serial = 0
        self._pending = {}
        self._handlers = {}
        self._signals = []
        self._incoming = queue.Queue()
        self._buffer = bytearray()
        self.closed = threading.Event()
        self._authenticate()
        threading.Thread(target=self._receive, name="dbus-rx", daemon=True).start()
        threading.Thread(target=self._dispatch, name="dbus", daemon=True).start()
        self.name = self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                              "org.freedesktop.DBus", "Hello")[0]

    def _authenticate(self):
        uid = str(os.getuid() if hasattr(os, "getuid") else 0).encode().hex()
        self._sock.sendall(b"\0AUTH EXTERNAL " + uid.encode() + b"\r\n")
        answer = b""
        while not answer.endswith(b"\r\n"):
            chunk = self._sock.recv(256)
            if not chunk:
                break
            answer += chunk
        if not answer.startswith(b"OK "):
            raise DBusError("AuthenticationFailed", answer.decode(errors="replace").strip())
        self._sock.sendall(b"BEGIN\r\n")

    def close(self):
        self.closed.set()
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()

    def _send(self, message, waiter=None):
        with self._send_lock:
            self._serial = self._serial % 0xFFFFFFFF + 1
            message.serial = self._serial
            if waiter is not None:
                self._pending[message.serial] = waiter
            self._sock.sendall(message.encode())
        return message.serial

    def call(self, destination, path, interface, member, signature="", *args, timeout=25):
        waiter = queue.Queue(1)
        serial = self._send(Message(CALL, signature, args, destination=destination, path=path,
                                    interface=interface, member=member), waiter)
        try:
            reply = waiter.get(timeout=timeout)
        except queue.Empty:
            raise DBusError("Timeout", member) from None
        finally:
            self._pending.pop(serial, None)
        if reply is None:
            raise DBusError("Disconnected", member)
        if reply.kind == ERROR:
            raise DBusError(reply.error, str(reply.body[0]) if reply.body else "")
        return reply.body

    def emit(self, path, interface, member, signature="", *args):
        self._send(Message(SIGNAL, signature, args, path=path, interface=interface,
                           member=member))

    def get(self, destination, path, interface, name):
        return self.call(destination, path, "org.freedesktop.DBus.Properties", "Get", "ss",
                         interface, name)[0].value

    def set(self, destination, path, interface, name, value):
        self.call(destination, path, "org.freedesktop.DBus.Properties", "Set", "ssv",
                  interface, name, value)

    def subscribe(self, rule, handler):
        """handler(message) for every incoming signal that matches a rule of
        interface/member/sender; the sender is matched by the bus itself."""
        self._signals.append((rule, handler))
        self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                  "AddMatch", "s", ",".join(
                      f"{k}='{v}'" for k, v in dict(rule, type="signal").items()))

    def export(self, path, handler):
        """handler(message) -> (signature, values) or None for an empty reply."""
        self._handlers[path] = handler

    def _receive(self):
        try:
            while True:
                chunk = self._sock.recv(65536)
                if not chunk:
                    break
                self._buffer += chunk
                while True:
                    message, used = decode(self._buffer)
                    if message is None:
                        break
                    del self._buffer[:used]
                    if message.kind in (RETURN, ERROR):
                        waiter = self._pending.pop(message.reply_to, None)
                        if waiter:
                            waiter.put(message)
                    else:
                        self._incoming.put(message)
        except OSError:
            pass
        except Exception:
            log.exception("D-Bus receive")
        self.closed.set()
        for waiter in list(self._pending.values()):
            waiter.put(None)
        self._incoming.put(None)

    def _dispatch(self):
        while (message := self._incoming.get()) is not None:
            try:
                if message.kind == SIGNAL:
                    for rule, handler in list(self._signals):
                        if all(getattr(message, k) == rule[k]
                               for k in ("interface", "member") if k in rule):
                            handler(message)
                elif message.kind == CALL:
                    self._serve(message)
            except OSError:
                break
            except Exception:
                log.exception("D-Bus handler")

    def _serve(self, message):
        reply = {"destination": message.sender, "reply_to": message.serial}
        try:
            handler = self._handlers.get(message.path)
            if handler is None:
                raise DBusError("org.freedesktop.DBus.Error.UnknownObject", message.path)
            signature, values = handler(message) or ("", ())
            answer = Message(RETURN, signature, values, **reply)
        except DBusError as e:
            answer = Message(ERROR, "s", (str(e),), error=e.name, **reply)
        except Exception as e:
            log.exception("D-Bus method %s", message.member)
            answer = Message(ERROR, "s", (str(e),), error="org.bluez.Error.Failed", **reply)
        if not message.flags & _NO_REPLY:
            self._send(answer)
