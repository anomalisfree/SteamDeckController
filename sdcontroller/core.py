"""The emulated controller: joins the Deck's controls to whichever transport
currently has a host attached.

Emulated is what every kind of controller has in common; Controller is the
Steam Controller. The Switch's one is in switch.py, those for Xbox and PlayStation
are in gamepads.py.
"""

import logging
import threading
import time
from collections import deque
from dataclasses import replace

from . import protocol as p
from .i18n import describe
from .lizard import Lizard
from .protocol import Buttons as B
from .stream import Streams

log = logging.getLogger(__name__)

_BATTERY_INTERVAL = 5.0
_RUMBLE_INTERVAL = 0.05  # the Deck's firmware chokes on faster rumble updates
_RUMBLE_TIMEOUT = 0.25   # hosts repeat rumble every 40-50 ms while it lasts
_RELEASE_COMBO = B.STEAM | B.QAM
_RELEASE_HOLD = 3.0
_MOVED = 3000  # a tenth of the way; less is a stick or trigger at rest
_FINDING = 6.0
_TOUCHES = B.LPAD_TOUCH | B.RPAD_TOUCH
_MAX_QUEUE = 64


class Emulated:
    """Takes the Deck's controls while a host is attached. A kind of controller adds
    process() and tick() for the pad thread, and for the transports next_report(),
    output(), feature_write() and feature_get()."""

    finding = False

    def __init__(self, pad, battery, on_release=None, on_activity=None, show=None,
                 clock=time.monotonic):
        self._pad = pad
        self._battery = battery
        self._on_release = on_release or (lambda: None)
        self._on_activity = on_activity or (lambda: None)
        self._show = show or (lambda state: None)
        self._clock = clock
        self.active_at = clock()
        self._ready = threading.Condition()
        self._lifecycle = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self._seen = set()
        self.error = None
        self._reset()

    def _reset(self):
        self._state = None
        self._latched = 0
        self._queue = deque()
        self._battery_due = 0.0
        self._combo_since = None
        self._last_buttons = 0
        self._last_analog = (0,) * 10

    # --- lifecycle

    @property
    def attached(self):
        return self._thread is not None

    def attach(self):
        """A host is listening: take over the Deck's controls."""
        with self._lifecycle:
            if self._thread:
                return
            self._reset()
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="pad", daemon=True)
            self._thread.start()

    def detach(self):
        with self._lifecycle:
            thread, self._thread = self._thread, None
            if not thread:
                return
            self._stop.set()
            thread.join()

    def _run(self):
        while not self._stop.is_set():
            try:
                self._pad.open()
                self.error = None
                while not self._stop.is_set():
                    state = self._pad.read()
                    if state is not None:
                        self.process(state)
                    self.tick()
            except OSError as e:
                # Suspending the Deck re-enumerates its controller: try again.
                self.error = describe(e)
                log.warning("Deck controller: %s", e)
                self._stop.wait(1)
            finally:
                self._pad.close()

    # --- Deck -> host

    def _watch(self, state):
        """What a person does with the controls, for every kind of controller."""
        now = self._clock()
        if state.buttons & _RELEASE_COMBO == _RELEASE_COMBO:
            if self._combo_since is None:
                self._combo_since = now
            elif now - self._combo_since >= _RELEASE_HOLD:
                self._combo_since = None
                self._on_release()
        else:
            self._combo_since = None
        if state.buttons != self._last_buttons or self._moved(state):
            self._last_buttons = state.buttons
            self.active_at = now
            self._on_activity()

    def _moved(self, state):
        analog = (state.lx, state.ly, state.rx, state.ry, state.ltrigger, state.rtrigger,
                  state.lpad_x, state.lpad_y, state.rpad_x, state.rpad_y)
        for new, old in zip(analog, self._last_analog):
            if not -_MOVED < new - old < _MOVED:
                self._last_analog = analog
                return True
        return False

    def _enqueue(self, reports):
        self._queue.extend(reports)
        while len(self._queue) > _MAX_QUEUE:
            self._queue.popleft()

    def _command(self, command):
        try:
            self._pad.command(command)
        except OSError as e:
            log.debug("haptic command failed: %s", e)

    # --- host -> Deck

    def _note(self, kind, detail, body):
        """Log each kind of request once, to see what a new host asks for."""
        if (kind, bytes(detail)) not in self._seen:
            self._seen.add((kind, bytes(detail)))
            log.info("request %02x: %s", kind, bytes(body[:24]).hex(" "))

    def output(self, report_id, body):
        raise NotImplementedError

    def feature_write(self, body):
        pass

    def feature_get(self, report_id, bluetooth=False):
        """A feature report with its ID, or None if there is no such report."""


class Controller(Emulated):
    """The Steam Controller of 2026."""

    def __init__(self, unit_serial, board_serial, pad, battery, on_release=None,
                 on_activity=None, grip_touch="sticks", show=None, clock=time.monotonic):
        self.channel = p.CommandChannel(unit_serial, board_serial, clock)
        self.grip_touch = grip_touch
        self._streams = Streams(self._command, self._stream_status)
        self.finding_until = 0.0  # the host asks where this controller is
        super().__init__(pad, battery, on_release, on_activity, show, clock)

    def _reset(self):
        super()._reset()
        self.channel.reset()
        self._lizard = Lizard()
        self._lizard_on = True
        self._sequence = 0
        self._rumble = p.Rumble(0, 0)
        self._rumble_sent = (0, 0)
        self._rumble_sent_at = 0.0
        self._rumble_until = 0.0
        self._tunes = {}  # trackpad -> [(when, command)] still to be played
        self._streams.reset()

    # --- Deck -> host

    def process(self, state):
        self._watch(state)
        imu = self.channel.imu_mode
        self._pad.set_imu_mode(imu)
        self._pad.set_settings(self.channel.passed)
        lizard_on = self.channel.lizard
        state = replace(
            state,
            buttons=state.buttons | self._grips(state.buttons),
            accel=state.accel if imu & p.IMU_ACCEL else (0, 0, 0),
            gyro=state.gyro if imu & p.IMU_GYRO else (0, 0, 0),
            quat=state.quat if imu & p.IMU_QUATERNION else (0, 0, 0, 0),
            timestamp_us=state.timestamp_us if imu else 0,
        )
        with self._ready:
            if lizard_on:
                self._enqueue(self._lizard.update(state))
            elif self._lizard_on:
                self._enqueue(self._lizard.release())
            self._lizard_on = lizard_on
            self._state = state
            # Keep a press until it is sent, so a tap shorter than one polling
            # interval still arrives. A lifted finger has no position to keep.
            self._latched |= state.buttons & ~_TOUCHES
            self._ready.notify()
        self._show(state)

    @property
    def finding(self):
        return self._clock() < self.finding_until

    def _grips(self, buttons):
        """The Deck has no grip sensors, so derive them from the thumbs."""
        if self.grip_touch == "always":
            return B.LGRIP_TOUCH | B.RGRIP_TOUCH
        grips = 0
        if self.grip_touch == "sticks":
            if buttons & (B.LSTICK_TOUCH | B.LPAD_TOUCH):
                grips |= B.LGRIP_TOUCH
            if buttons & (B.RSTICK_TOUCH | B.RPAD_TOUCH):
                grips |= B.RGRIP_TOUCH
        return grips

    def tick(self):
        """Timers: battery reports, tunes and rumble upkeep."""
        now = self._clock()
        if now >= self._battery_due:
            self._battery_due = now + _BATTERY_INTERVAL
            with self._ready:
                self._enqueue([(p.REPORT_BATTERY, p.encode_battery(*self._battery()))])
                self._ready.notify()
        for tune in tuple(self._tunes.values()):
            while tune and now >= tune[0][0]:
                self._pad.command(tune.popleft()[1])
        self._streams.tick(now)
        rumble = self._rumble if now < self._rumble_until else p.Rumble(0, 0)
        wanted = (rumble.left, rumble.right)
        if ((wanted != self._rumble_sent or any(wanted))
                and now - self._rumble_sent_at >= _RUMBLE_INTERVAL):
            self._rumble_sent, self._rumble_sent_at = wanted, now
            self._pad.command(p.deck_rumble(*wanted, rumble.gains))

    def next_report(self, timeout, bluetooth=False):
        """The next (report ID, body) for the host, or None."""
        with self._ready:
            if not self._queue and self._state is None:
                self._ready.wait(timeout)
            if self._queue:
                return self._queue.popleft()
            if self._state is None:
                return None
            state = replace(self._state, buttons=self._state.buttons | self._latched)
            self._state, self._latched = None, 0
            sequence = self._sequence
            self._sequence = (sequence + 1) & 0xFF
        return (p.REPORT_STATE_BLE if bluetooth else p.REPORT_STATE,
                p.encode_state(state, sequence, quaternion=not bluetooth))

    # --- host -> Deck

    def output(self, report_id, body):
        self._note(report_id, body[1:2] if report_id == p.OUT_SCRIPT else b"", body)
        if p.OUT_STREAM_CONFIG <= report_id <= p.OUT_STREAM_PART:
            self._streams.output(report_id, body, self._clock())
        else:
            self._apply(p.decode_output(report_id, body))

    def feature_write(self, body):
        if len(body) > 3:
            command = body[1:] if body[0] == p.FEATURE_CONTROLLER else body
            self._note(command[0], command[2:3] if command[0] == p.CMD_PLAY_AUDIO else b"", command)
        self._apply(self.channel.write(body))

    def feature_read(self):
        return self.channel.read()

    def feature_get(self, report_id, bluetooth=False):
        if report_id in (p.FEATURE_CONTROLLER, p.FEATURE_DONGLE):
            return bytes((report_id,)) + self.feature_read()
        return None

    def _apply(self, effect):
        if isinstance(effect, p.Rumble):
            self._rumble = effect
            self._rumble_until = self._clock() + _RUMBLE_TIMEOUT
        elif isinstance(effect, p.DeckHaptic):
            self._command(effect.command)
        elif isinstance(effect, p.Tune):
            now = self._clock()
            if effect.finding:
                self.finding_until = now + _FINDING
            tune = deque((now + start / 1000, command)
                         for start, command in p.tune_commands(effect))
            # Another tune goes on only if it is on the other side
            others = {pad: self._tunes.get(pad) for pad in (0, 1) if effect.pad == 1 - pad}
            self._tunes = {pad: left for pad, left in others.items() if left}
            self._tunes[effect.pad] = tune
        elif isinstance(effect, p.TurnOff):
            log.info("turned off by the host")
            self._on_release()

    def _stream_status(self, actuator, flags):
        with self._ready:
            self._enqueue([(p.REPORT_HAPTIC_STATUS, bytes((actuator, flags, 0, 0, 0)))])
            self._ready.notify()
