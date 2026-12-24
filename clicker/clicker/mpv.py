"""A minimal client for mpv's JSON IPC protocol.

mpv runs as a child process. Commands are sent over a Unix socket and block
for their reply. Everything mpv reports on its own (end of file, key bindings,
property changes) is pushed onto an events queue for the player loop.
"""

import json
import logging
import os
import socket
import subprocess
import threading
import time
from queue import Queue
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

# Put on the events queue when the connection to mpv is lost.
DISCONNECTED = {"event": "clicker-disconnected"}


class MpvError(Exception):
    pass


class Mpv:
    def __init__(self, mpv_path: str, args: List[str], socket_path: str, events: Queue,
                 terminal_input: bool = False):
        self.mpv_path = mpv_path
        self.args = args
        # True: mpv shares our stdin, so it reads keys from the console. That's
        # how a USB IR receiver's key presses reach it on a desktop-less Pi.
        self.terminal_input = terminal_input
        self.socket_path = socket_path
        self.events = events
        self.proc: Optional[subprocess.Popen] = None
        self.sock: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._pending: Dict[int, list] = {}  # request_id -> [threading.Event, reply]
        self._pending_lock = threading.Lock()
        self._next_id = 1

    def start(self, timeout: float = 10.0) -> None:
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        cmd = [self.mpv_path, "--idle=yes",
               "--input-ipc-server=" + self.socket_path] + self.args
        log.debug("Starting: %s", " ".join(cmd))
        stdout = None
        if self.terminal_input and os.isatty(0):
            # mpv only reads keys from the terminal when its output goes to
            # one too. Under systemd ours goes to the journal, so hand mpv the
            # console (our stdin) for output as well. Its error messages reach
            # the journal over the socket instead (see request_log_messages).
            stdout = 0
        self.proc = subprocess.Popen(
            cmd, stdin=None if self.terminal_input else subprocess.DEVNULL, stdout=stdout)

        deadline = time.monotonic() + timeout
        while True:
            if self.proc.poll() is not None:
                raise MpvError("mpv exited during startup (code %s)" % self.proc.returncode)
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(self.socket_path)
                self.sock = s
                break
            except OSError:
                s.close()
                if time.monotonic() > deadline:
                    self.stop()
                    raise MpvError("timed out connecting to mpv at %s" % self.socket_path)
                time.sleep(0.05)
        threading.Thread(target=self._reader, name="mpv-reader", daemon=True).start()

    def _reader(self) -> None:
        buf = b""
        try:
            while True:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        self._dispatch(line)
        except OSError:
            pass
        finally:
            with self._pending_lock:
                for slot in self._pending.values():
                    slot[1] = {"error": "disconnected"}
                    slot[0].set()
            self.events.put(DISCONNECTED)

    def _dispatch(self, line: bytes) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            log.warning("Bad message from mpv: %r", line[:200])
            return
        if "event" in msg:
            self.events.put(msg)
            return
        rid = msg.get("request_id")
        with self._pending_lock:
            slot = self._pending.get(rid)
        if slot is not None:
            slot[1] = msg
            slot[0].set()

    def command(self, *args: Any, timeout: float = 5.0) -> Any:
        """Run an mpv command and return its data. Raises MpvError on failure."""
        if self.sock is None:
            raise MpvError("not connected")
        with self._pending_lock:
            rid = self._next_id
            self._next_id += 1
            slot = [threading.Event(), None]
            self._pending[rid] = slot
        payload = json.dumps({"command": list(args), "request_id": rid}).encode() + b"\n"
        try:
            with self._send_lock:
                self.sock.sendall(payload)
            if not slot[0].wait(timeout):
                raise MpvError("timeout waiting for reply to %r" % (args,))
        except OSError as e:
            raise MpvError("send failed: %s" % e)
        finally:
            with self._pending_lock:
                self._pending.pop(rid, None)
        reply = slot[1]
        if reply.get("error") != "success":
            raise MpvError("%r failed: %s" % (args, reply.get("error")))
        return reply.get("data")

    def get(self, name: str, default: Any = None) -> Any:
        try:
            return self.command("get_property", name)
        except MpvError:
            return default

    def set(self, name: str, value: Any) -> None:
        self.command("set_property", name, value)

    def stop(self) -> None:
        if self.sock is not None:
            try:
                with self._send_lock:
                    self.sock.sendall(b'{"command": ["quit"]}\n')
            except OSError:
                pass
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        try:
            os.unlink(self.socket_path)
        except OSError:
            pass
