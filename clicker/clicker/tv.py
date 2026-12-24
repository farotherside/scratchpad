"""Follow the TV's power state over HDMI-CEC, using cec-ctl (v4l-utils).

The TV is switched on and off with its own remote, so the Pi has to find out
for itself. A background thread asks the TV for its power status every few
seconds (and a few times in quick succession after its power button is seen),
and posts {"event": "clicker-tv", "state": "on" | "standby"} to the player.
"""

import logging
import re
import subprocess
import threading
import time
from queue import Queue
from typing import Callable, List, Optional

log = logging.getLogger(__name__)

TV_EVENT = "clicker-tv"
# CEC power status codes: on, standby, standby->on, on->standby.
POWER_STATES = {0: "on", 1: "standby", 2: "on", 3: "standby"}
POWER_RE = re.compile(r"pwr-state:[^\n]*\(0x0*([0-3])\)")
PHYS_RE = re.compile(r"Physical Address\s*:\s*([0-9a-f]\.[0-9a-f]\.[0-9a-f]\.[0-9a-f])", re.I)
# After the TV's power button: TVs take a few seconds to change state.
POKE_DELAYS = (2.0, 6.0, 12.0)
TV, BROADCAST = 0, 15
# How long to wait for the TV's answer. cec-ctl's default is 1 s, but a TV
# that is just waking up can take nearly 2 s to answer.
REPLY_TIMEOUT_MS = 3000


def parse_power_status(text: str) -> Optional[str]:
    m = POWER_RE.search(text)
    return POWER_STATES[int(m.group(1))] if m else None


def parse_physical_address(text: str) -> Optional[str]:
    m = PHYS_RE.search(text)
    if not m or m.group(1).lower() == "f.f.f.f":
        return None
    return m.group(1)


def run_cec_ctl(args: List[str], timeout: float = 5.0) -> str:
    """Run cec-ctl and return its output ('' if it failed)."""
    try:
        r = subprocess.run(["cec-ctl"] + args, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout,
                           universal_newlines=True)
        return r.stdout or ""
    except (OSError, subprocess.SubprocessError) as e:
        log.debug("cec-ctl %s failed: %s", " ".join(args), e)
        return ""


class TvMonitor:
    def __init__(self, device: str, events: Queue, poll_seconds: float,
                 run: Callable[[List[str]], str] = run_cec_ctl,
                 clock: Callable[[], float] = time.monotonic):
        self.device = device
        self.events = events
        self.poll_seconds = poll_seconds
        self.run = run
        self.clock = clock
        # True once the TV has answered a power-status request.
        self.cec_works = False
        self._due: List[float] = []
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="tv-monitor", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        """The TV's power button was pressed: check again soon, a few times."""
        now = self.clock()
        with self._lock:
            self._due.extend(now + d for d in POKE_DELAYS)
        self._wake.set()

    def query(self) -> Optional[str]:
        state = parse_power_status(self.run(
            ["-d", self.device, "--timeout", str(REPLY_TIMEOUT_MS),
             "--to", str(TV), "--give-device-power-status"]))
        if state is not None and not self.cec_works:
            log.info("TV answers over HDMI-CEC; following its power state")
            self.cec_works = True
        return state

    def poll_once(self) -> None:
        state = self.query()
        if state is not None:
            self.events.put({"event": TV_EVENT, "state": state})

    def switch_input(self) -> None:
        """Ask the TV to show our HDMI input. Runs in the background."""
        threading.Thread(target=self._switch_input, name="tv-input", daemon=True).start()

    def _switch_input(self) -> None:
        phys = parse_physical_address(self.run(["-d", self.device]))
        self.run(["-d", self.device, "--to", str(TV), "--image-view-on"])
        if phys:
            self.run(["-d", self.device, "--to", str(BROADCAST),
                      "--active-source", "phys-addr=" + phys])

    def _loop(self) -> None:
        next_poll = self.clock()
        while not self._stop.is_set():
            now = self.clock()
            with self._lock:
                due = [t for t in self._due if t <= now]
                self._due = [t for t in self._due if t > now]
                upcoming = min(self._due + [next_poll])
            if due or now >= next_poll:
                self.poll_once()
                if now >= next_poll:
                    next_poll = now + self.poll_seconds
                continue
            self._wake.wait(max(0.0, upcoming - now))
            self._wake.clear()
