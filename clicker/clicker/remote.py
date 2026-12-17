"""IR remote input from a receiver wired to the Pi's GPIO.

With the gpio-ir device-tree overlay, the kernel decodes the remote's signal
and reports each button as a scancode on an input device. This reads those
scancodes straight from /dev/input (no extra packages), turns known ones into
player actions, and ignores the rest. Linux only.
"""

import logging
import os
import struct
import threading
from pathlib import Path
from queue import Queue
from typing import Callable, Dict, Iterator, Optional, Tuple

log = logging.getLogger(__name__)

# struct input_event: struct timeval, __u16 type, __u16 code, __s32 value.
# Native sizes, so this is right on both 64- and 32-bit kernels.
EVENT = struct.Struct("llHHi")
EV_MSC = 0x04
MSC_SCAN = 0x04
RETRY_SECONDS = 5.0


def find_device(name: str, sys_root: str = "/sys/class/input",
                dev_root: str = "/dev/input") -> Optional[str]:
    """Path of the first input device whose name contains `name`."""
    try:
        entries = sorted(Path(sys_root).glob("event*"),
                         key=lambda p: int(p.name[5:]) if p.name[5:].isdigit() else 0)
    except OSError:
        return None
    for entry in entries:
        try:
            dev_name = (entry / "device" / "name").read_text().strip()
        except OSError:
            continue
        if name in dev_name:
            return os.path.join(dev_root, entry.name)
    return None


def read_scancodes(fd: int) -> Iterator[Tuple[float, int]]:
    """Yield (timestamp, scancode) for each scancode the device reports.
    Ends when the device goes away."""
    buf = b""
    while True:
        chunk = os.read(fd, EVENT.size * 64)
        if not chunk:
            return
        buf += chunk
        while len(buf) >= EVENT.size:
            sec, usec, etype, code, value = EVENT.unpack_from(buf)
            buf = buf[EVENT.size:]
            if etype == EV_MSC and code == MSC_SCAN:
                # Scancodes are unsigned; value is a signed 32-bit int.
                yield sec + usec / 1e6, value & 0xFFFFFFFF


class RepeatFilter:
    """A held button sends its code over and over. Treat a run of the same
    code, each within `gap` seconds of the last, as one press."""

    def __init__(self, gap: float):
        self.gap = gap
        self.last_code: Optional[int] = None
        self.last_time = 0.0

    def is_new_press(self, code: int, when: float) -> bool:
        repeat = code == self.last_code and 0 <= when - self.last_time < self.gap
        self.last_code = code
        self.last_time = when
        return not repeat


class IrRemote:
    """Reads the receiver in a background thread and posts actions to the
    player's event queue, as if they were key presses."""

    def __init__(self, device_name: str, code_map: Dict[int, str], events: Queue,
                 repeat_gap: float, key_message: str,
                 find: Callable[[str], Optional[str]] = find_device):
        self.device_name = device_name
        self.code_map = code_map
        self.events = events
        self.key_message = key_message
        self.filter = RepeatFilter(repeat_gap)
        self.find = find
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="ir-remote", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def handle(self, when: float, code: int) -> None:
        if not self.filter.is_new_press(code, when):
            return
        action = self.code_map.get(code)
        if action is None:
            log.debug("IR code 0x%x: not mapped, ignored", code)
            return
        log.debug("IR code 0x%x: %s", code, action)
        self.events.put({"event": "client-message", "args": [self.key_message, action]})

    def _run(self) -> None:
        warned = False
        while not self._stop.is_set():
            path = self.find(self.device_name)
            if path is None:
                if not warned:
                    log.warning("No IR receiver named %r found; will keep looking",
                                self.device_name)
                    warned = True
                self._stop.wait(RETRY_SECONDS)
                continue
            warned = False
            try:
                fd = os.open(path, os.O_RDONLY)
            except OSError as e:
                log.warning("Cannot open IR receiver %s: %s", path, e)
                self._stop.wait(RETRY_SECONDS)
                continue
            log.info("Listening for the remote on %s", path)
            try:
                for when, code in read_scancodes(fd):
                    self.handle(when, code)
            except OSError as e:
                log.warning("IR receiver %s went away: %s", path, e)
            finally:
                os.close(fd)
            self._stop.wait(1.0)
