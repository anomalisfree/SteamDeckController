"""Wired transport for controllers that FunctionFS cannot describe (raw gadget).

A wired Xbox controller has a descriptor of its own between the interface and the
endpoints. Windows needs it, and FunctionFS refuses it. The raw gadget module hands
over every request instead. Its calls block until the host answers, so they are made
in a process of their own: ending that process always frees the port.
"""

import fcntl
import logging
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
from dataclasses import dataclass

from . import usb
from .i18n import Problem, message

log = logging.getLogger(__name__)

_FULL_SPEED = 2
_CONNECT, _CONTROL, _SUSPEND, _RESUME, _RESET, _DISCONNECT = range(1, 7)


def _ioctl(number, direction=0, size=0):
    return direction << 30 | size << 16 | ord("U") << 8 | number


_WRITE, _READ = 1, 2
INIT, RUN = _ioctl(0, _WRITE, 257), _ioctl(1)
EVENT_FETCH = _ioctl(2, _READ, 8)
EP0_WRITE, EP0_READ = _ioctl(3, _WRITE, 8), _ioctl(4, _READ | _WRITE, 8)
EP_ENABLE = _ioctl(5, _WRITE, 9)
EP_WRITE, EP_READ = _ioctl(7, _WRITE, 8), _ioctl(8, _READ | _WRITE, 8)
CONFIGURE, VBUS_DRAW, EP0_STALL = _ioctl(9), _ioctl(10, _WRITE, 4), _ioctl(12)

# What the process tells the service
ENABLED, DISABLED, WRITTEN, OUTPUT = range(4)


@dataclass(frozen=True)
class Identity:
    """What a controller says about itself on the wire."""

    device: bytes
    config: bytes
    strings: tuple                  # manufacturer, product, serial
    vendor_answers: tuple = ()      # (request, value, answer)


class Device:
    """The controller as the host sees it. Runs in its own process."""

    def __init__(self, fd, link, identity, ioctl=fcntl.ioctl, leave=os._exit):
        self._fd, self._link, self._identity, self._ioctl = fd, link, identity, ioctl
        self._leave = leave
        self._configured = False

    def run(self, driver, port):
        self._ioctl(self._fd, INIT, struct.pack("128s128sB", driver.encode(), port.encode(),
                                                _FULL_SPEED))
        self._ioctl(self._fd, RUN, 0)
        while self.step():
            pass

    def step(self):
        """Handle one event; False once the port has to be given up."""
        event = bytearray(8 + 8)
        struct.pack_into("<II", event, 0, 0, 8)
        self._ioctl(self._fd, EVENT_FETCH, event)
        kind, _ = struct.unpack_from("<II", event)
        if kind == _CONTROL:
            self._setup(*struct.unpack_from("<BBHHH", event, 8))
        elif kind in (_RESET, _DISCONNECT):
            return not self._configured  # endpoints in use: start over
        elif kind in (_SUSPEND, _RESUME) and self._configured:
            self._tell(DISABLED if kind == _SUSPEND else ENABLED)
        return True

    def _tell(self, kind, data=b""):
        self._link.send(bytes((kind,)) + data)

    def _transfer(self, call, endpoint, data):
        """Returns how many bytes went over the wire."""
        packet = bytearray(struct.pack("<HHI", endpoint, 0, len(data)) + data)
        done = self._ioctl(self._fd, call, packet)
        data[:] = packet[8:8 + done]
        return done

    def _descriptor(self, kind, index):
        if kind == 1:
            return self._identity.device
        if kind == 2:
            return self._identity.config
        if kind == 3 and index == 0:
            return b"\x04\x03\x09\x04"
        if kind == 3 and index <= len(self._identity.strings):
            text = self._identity.strings[index - 1].encode("utf-16-le")
            return bytes((len(text) + 2, 3)) + text
        return None

    def _setup(self, request_type, request, value, index, length):
        answer = None
        try:
            if request_type & 0x80 and length:
                if request_type == 0x80 and request == 6:
                    answer = self._descriptor(value >> 8, value & 0xFF)
                elif request_type == 0x80 and request == 8:
                    answer = bytes((self._configured,))
                elif request_type == 0x81 and request == 10:
                    answer = b"\0"
                elif request_type & 0x60 == 0x40:
                    answer = next((a for r, v, a in self._identity.vendor_answers
                                   if (r, v) == (request, value)), None)
                if answer is not None:
                    self._transfer(EP0_WRITE, 0, bytearray(answer[:length]))
                    return
            elif request_type == 0 and request == 9 and value <= 1:
                if value and not self._configured:
                    self._configure()
                self._transfer(EP0_READ, 0, bytearray())
                return
            elif (request_type == 1 and request == 11) or request_type & 0x60 == 0x40:
                self._transfer(EP0_READ, 0, bytearray(length))
                return
            self._ioctl(self._fd, EP0_STALL, 0)
        except OSError as e:  # the host gave up on this request
            log.info("request %02x %02x %04x: %s", request_type, request, value, e)

    def _configure(self):
        config, i, endpoints = self._identity.config, 0, {}
        while i < len(config):
            if config[i + 1] == 5:
                endpoints[config[i + 2] & 0x80] = self._ioctl(
                    self._fd, EP_ENABLE, bytearray(config[i:i + 7] + b"\0\0"))
            i += config[i]
        self._ioctl(self._fd, VBUS_DRAW, config[8])
        self._ioctl(self._fd, CONFIGURE, 0)
        self._configured = True
        self._spawn(self._writer, endpoints[0x80])
        self._spawn(self._reader, endpoints[0])
        self._tell(ENABLED)

    def _spawn(self, target, *args):
        threading.Thread(target=target, args=args, daemon=True).start()

    def _writer(self, endpoint):
        """One report at a time: the service sends the next one when it is through."""
        while True:
            data = self._link.recv(64)
            if not data:
                self._leave(0)
            try:
                self._transfer(EP_WRITE, endpoint, bytearray(data))
            except OSError as e:
                log.debug("input: %s", e)
            self._tell(WRITTEN)

    def _reader(self, endpoint):
        while True:
            data = bytearray(32)
            try:
                self._transfer(EP_READ, endpoint, data)
            except OSError as e:
                log.debug("output: %s", e)
                threading.Event().wait(0.05)
                continue
            self._tell(OUTPUT, bytes(data))


def _port():
    """The port's names, as the module wants them."""
    port = usb.controllers()[0]
    with open(f"/sys/class/udc/{port}/uevent") as f:
        names = dict(line.strip().split("=", 1) for line in f if "=" in line)
    return names["USB_UDC_NAME"], port


class RawUsbTransport(usb.UsbTransport):
    """The service's side."""

    def __init__(self, controller, identity):
        super().__init__(controller, identity)
        self._process = self._link = None
        self._room = threading.Semaphore(0)

    def start(self):
        if not usb.controllers():
            subprocess.run(["modprobe", "dwc3-pci"], check=False)
            if not usb.controllers():
                raise Problem("usb_unsupported")
        usb.remove_gadget()
        subprocess.run(["modprobe", "raw_gadget"], check=True)
        self._spawn(self._serve)

    def stop(self):
        self._stop.set()
        self._enabled.clear()
        self._end()
        for thread in self._threads:
            thread.join(3)

    def _end(self):
        process = self._process
        if process and process.poll() is None:
            process.send_signal(signal.SIGKILL)

    def _serve(self):
        while not self._stop.is_set():
            link, other = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with link, other:
                self._link = link
                self._process = subprocess.Popen(
                    [sys.executable, "-m", "sdcontroller.rawusb"], stdin=other,
                    cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                other.close()
                if self._stop.is_set():
                    self._end()
                self.message = message("usb_cable")
                while data := self._receive(link):
                    self._handle(data[0], data[1:])
                code = self._process.wait()
            self._event(usb._DISABLE, b"")
            if not self._stop.is_set():
                log.info("USB port released (%s), starting over", code)
                self._stop.wait(1)

    @staticmethod
    def _receive(link):
        try:
            return link.recv(256)
        except OSError:
            return b""

    def _handle(self, kind, data):
        if kind == ENABLED:
            self._room = threading.Semaphore(1)
            self._event(usb._ENABLE, b"")
        elif kind == DISABLED:
            self._event(usb._SUSPEND, b"")
        elif kind == WRITTEN:
            self._room.release()
        elif kind == OUTPUT and len(data) > 1:
            self._controller.output(data[0], data[1:])

    def _writer(self):
        room = self._room
        while self._enabled.is_set():
            if not room.acquire(timeout=0.2):
                continue
            report = None
            while not report and self._enabled.is_set():
                report = self._controller.next_report(0.2)
            if report:
                try:
                    self._link.send(bytes((report[0],)) + report[1])
                except OSError:
                    return

    def _reader(self):
        """The process passes on what the host sends."""


def main():
    from .gamepads import XBOX_USB
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    link = socket.socket(fileno=0)
    fd = os.open("/dev/raw-gadget", os.O_RDWR | os.O_CLOEXEC)
    try:
        Device(fd, link, XBOX_USB).run(*_port())
    except OSError as e:
        log.error("raw gadget: %s", e)
        os._exit(1)
    os._exit(0)


if __name__ == "__main__":
    main()
