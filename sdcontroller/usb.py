"""Wired transport: the Deck's USB-C port as a Steam Controller (FunctionFS)."""

import errno
import glob
import logging
import os
import select
import struct
import subprocess
import threading

from . import protocol as p
from .i18n import Problem, message

log = logging.getLogger(__name__)

GADGET = "/sys/kernel/config/usb_gadget/sdcontroller"
FUNCTION = "sdcontroller"
MOUNT = "/run/sdcontroller/ffs"

_BIND, _UNBIND, _ENABLE, _DISABLE, _SETUP, _SUSPEND, _RESUME = range(7)
_GET_DESCRIPTOR, _SET_REPORT, _GET_REPORT = 0x06, 0x09, 0x01
_GET_IDLE, _GET_PROTOCOL, _SET_IDLE, _SET_PROTOCOL = 0x02, 0x03, 0x0A, 0x0B
_FEATURE = 3


def hid_descriptor():
    return struct.pack("<BBHBBBH", 9, 0x21, 0x0111, 0, 1, 0x22, len(p.USB_REPORT_DESCRIPTOR))


def function_descriptors():
    """FunctionFS descriptor blob: one HID interface polled every millisecond."""
    def speed(interval):
        return (struct.pack("<9B", 9, 4, 0, 0, 2, 3, 0, 0, 0) + hid_descriptor()
                + struct.pack("<BBBBHB", 7, 5, 0x81, 3, 64, interval)
                + struct.pack("<BBBBHB", 7, 5, 0x01, 3, 64, interval))

    body = struct.pack("<II", 4, 4) + speed(1) + speed(4)  # full speed, high speed
    return struct.pack("<III", 3, 12 + len(body), 1 | 2) + body


FUNCTION_STRINGS = struct.pack("<IIII", 2, 16, 0, 0)


def _write(path, value):
    with open(path, "w") as f:
        f.write(value)


def _ignore(call, *args):
    try:
        call(*args)
    except OSError:
        pass


def controllers():
    try:
        return sorted(os.listdir("/sys/class/udc"))
    except OSError:
        return []


class UsbTransport:
    name = "usb"

    def __init__(self, controller, serial):
        self._controller = controller
        self._serial = serial
        self._stop = threading.Event()
        self._enabled = threading.Event()
        self._threads = []
        self._fds = []
        self.message = message("starting")

    @property
    def connected(self):
        return self._enabled.is_set()

    def start(self):
        if not controllers():
            subprocess.run(["modprobe", "dwc3-pci"], check=False)
            if not controllers():
                raise Problem("usb_unsupported")
        subprocess.run(["modprobe", "libcomposite"], check=True)
        remove_gadget()
        try:
            self._create()
        except BaseException:
            self.stop()
            raise
        self._spawn(self._events)
        self._spawn(self._bind)

    def _create(self):
        os.makedirs(GADGET + "/strings/0x409")
        os.makedirs(GADGET + "/configs/c.1/strings/0x409")
        for name, value in (
            ("idVendor", "0x%04x" % p.VENDOR_ID), ("idProduct", "0x%04x" % p.PRODUCT_ID_USB),
            ("bcdDevice", "0x0100"), ("bcdUSB", "0x0200"),
            ("strings/0x409/manufacturer", p.MANUFACTURER),
            ("strings/0x409/product", p.PRODUCT_NAME),
            ("strings/0x409/serialnumber", self._serial),
            ("configs/c.1/MaxPower", "500"), ("configs/c.1/bmAttributes", "0x80"),
        ):
            _write(os.path.join(GADGET, name), value)
        function = f"{GADGET}/functions/ffs.{FUNCTION}"
        os.makedirs(function)
        os.symlink(function, f"{GADGET}/configs/c.1/ffs.{FUNCTION}")
        os.makedirs(MOUNT, exist_ok=True)
        # mount turns a source that exists as a relative path into a full path,
        # and our own package directory has the same name: run it elsewhere.
        subprocess.run(["mount", "-t", "functionfs", FUNCTION, MOUNT], check=True, cwd="/")
        self._ep0 = self._open("ep0")
        os.write(self._ep0, function_descriptors())
        os.write(self._ep0, FUNCTION_STRINGS)
        # Non-blocking only affects waiting for a host; transfers still block.
        self._in = self._open("ep1", os.O_NONBLOCK)
        self._out = self._open("ep2", os.O_NONBLOCK)

    def _open(self, name, flags=0):
        fd = os.open(os.path.join(MOUNT, name), os.O_RDWR | os.O_CLOEXEC | flags)
        self._fds.append(fd)
        return fd

    def _spawn(self, target):
        thread = threading.Thread(target=target, name="usb" + target.__name__, daemon=True)
        thread.start()
        self._threads.append(thread)

    def stop(self):
        self._stop.set()
        self._enabled.clear()
        # Unbinding cancels transfers in flight, which releases the threads.
        _ignore(_write, GADGET + "/UDC", "\n")
        for thread in self._threads:
            thread.join(3)
        for fd in self._fds:
            _ignore(os.close, fd)
        self._fds = []
        remove_gadget()

    # --- threads

    def _bind(self):
        """Attach to the port; it only accepts that once it is in device mode."""
        while not self._stop.is_set():
            try:
                _write(GADGET + "/UDC", controllers()[0])
                self.message = message("usb_cable")
                return
            except IndexError:
                self.message = message("usb_unsupported")
            except OSError as e:
                if e.errno == errno.EBUSY:
                    self.message = message("usb_busy")
                else:
                    self.message = message("usb_cable")
                log.debug("UDC bind: %s", e)
            self._stop.wait(1)

    def _events(self):
        poll = select.poll()
        poll.register(self._ep0, select.POLLIN)
        while not self._stop.is_set():
            if not poll.poll(200):
                continue
            try:
                event = os.read(self._ep0, 12)
                if len(event) == 12:
                    self._event(event[8], event[:8])
            except OSError as e:
                if e.errno not in (errno.EIDRM, errno.EL2HLT, errno.EINTR, errno.EAGAIN):
                    log.error("USB control endpoint: %s", e)
                    self.message = message("usb_error", detail=str(e))
                    self._stop.wait(0.2)

    def _event(self, kind, setup):
        if kind == _SETUP:
            self._setup(*struct.unpack("<BBHHH", setup))
        elif kind in (_ENABLE, _RESUME):
            if kind == _RESUME and not self._configured:
                return
            self._configured = True
            if not self._enabled.is_set():
                self._enabled.set()
                self.message = message("usb_connected")
                self._controller.attach()
                self._threads = [t for t in self._threads if t.is_alive()]
                self._spawn(self._writer)
                self._spawn(self._reader)
        elif kind in (_DISABLE, _UNBIND, _SUSPEND):
            if kind != _SUSPEND:
                self._configured = False
            if self._enabled.is_set():
                self._enabled.clear()
                self.message = message("usb_waiting")
                # Detaching joins the pad thread, which never waits for USB.
                self._controller.detach()

    _configured = False

    def _setup(self, request_type, request, value, index, length):
        kind, report_id = value >> 8, value & 0xFF
        if request_type & 0x80:
            answer = None
            if request_type == 0x81 and request == _GET_DESCRIPTOR:
                answer = {0x22: p.USB_REPORT_DESCRIPTOR, 0x21: hid_descriptor()}.get(kind)
            elif request_type == 0xA1 and request == _GET_REPORT:
                if kind == _FEATURE and report_id in (p.FEATURE_CONTROLLER, p.FEATURE_DONGLE):
                    answer = bytes((report_id,)) + self._controller.feature_read()
            elif request_type == 0xA1 and request == _GET_IDLE:
                answer = b"\0"
            elif request_type == 0xA1 and request == _GET_PROTOCOL:
                answer = b"\1"
            if answer is None:
                self._stall(os.read, 0)
            else:
                os.write(self._ep0, answer[:length])
        elif request_type == 0x21 and request == _SET_REPORT:
            data = os.read(self._ep0, length)
            if len(data) > 1:
                if kind == _FEATURE:
                    self._controller.feature_write(data[1:])
                else:
                    self._controller.output(data[0], data[1:])
        elif request_type == 0x21 and request in (_SET_IDLE, _SET_PROTOCOL):
            os.read(self._ep0, 0)  # acknowledge
        else:
            self._stall(os.write, b"")

    def _stall(self, call, argument):
        """Using ep0 against the request's direction makes the kernel stall it."""
        try:
            call(self._ep0, argument)
        except OSError as e:
            if e.errno != errno.EL2HLT:
                raise

    def _writer(self):
        while self._enabled.is_set():
            report = self._controller.next_report(0.2)
            if report:
                try:
                    os.write(self._in, bytes((report[0],)) + report[1])
                except OSError as e:
                    if not self._enabled.wait(0) or not self._transient(e):
                        return

    def _reader(self):
        while self._enabled.is_set():
            try:
                data = os.read(self._out, 64)
            except OSError as e:
                if not self._enabled.wait(0) or not self._transient(e):
                    return
                continue
            if len(data) > 1:
                self._controller.output(data[0], data[1:])

    def _transient(self, error):
        if error.errno in (errno.EAGAIN, errno.EINTR, errno.ESHUTDOWN, errno.ECONNRESET):
            self._stop.wait(0.01)
            return True
        log.error("USB transfer: %s", error)
        return False


def remove_gadget():
    """Take down our gadget, including one left behind by a crash."""
    if os.path.ismount(MOUNT):
        _ignore(_write, GADGET + "/UDC", "\n")
        subprocess.run(["umount", "-l", MOUNT], check=False)
    if not os.path.isdir(GADGET):
        return
    _ignore(_write, GADGET + "/UDC", "\n")
    for link in glob.glob(GADGET + "/configs/c.1/ffs.*"):
        _ignore(os.unlink, link)
    for directory in ("configs/c.1/strings/0x409", "configs/c.1", f"functions/ffs.{FUNCTION}",
                      "strings/0x409", ""):
        _ignore(os.rmdir, os.path.join(GADGET, directory))
