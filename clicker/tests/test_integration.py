"""End-to-end test against a real mpv (no window, no sound).

Skipped when mpv or ffmpeg isn't installed. Takes about 15 seconds.
"""

import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from queue import Queue

from clicker.channels import ChannelSet, Position
from clicker.config import Config
from clicker.mpv import Mpv
from clicker.player import Player, build_input_conf, build_mpv_args


def make_clip(path: Path, seconds: int, keyframe_every: int = 10):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10:duration=%d" % seconds,
        "-f", "lavfi", "-i", "sine=duration=%d" % seconds,
        # A keyframe a second, like real programmes (resume seeks to one).
        "-c:v", "libx264", "-g", str(keyframe_every), "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
    ], check=True)


def wait_for(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


@unittest.skipUnless(shutil.which("mpv") and shutil.which("ffmpeg"), "needs mpv and ffmpeg")
class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="clicker-it-")
        root = Path(self.tmp) / "channels"
        make_clip(root / "1" / "a1.mp4", 4)
        make_clip(root / "1" / "a2.mp4", 30)
        make_clip(root / "2" / "b1.mp4", 30)
        (root / "3").mkdir()
        self.root = root

        self.cfg = Config(channels_dir=str(root), fullscreen=False, settle_seconds=0.3,
                          save_interval_seconds=1.0, resume_rewind_seconds=0.0,
                          mpv_args=["--vo=null", "--ao=null", "--force-window=no"])
        conf = os.path.join(self.tmp, "input.conf")
        with open(conf, "w") as f:
            f.write(build_input_conf(self.cfg))
        self.events = Queue()
        self.mpv = Mpv("mpv", [], os.path.join(self.tmp, "s"), self.events)
        self.player = Player(self.cfg, ChannelSet(root), self.mpv, self.events)
        self.mpv.args = build_mpv_args(self.cfg, conf, self.player.volume)
        self.mpv.start()
        self.thread = threading.Thread(target=self.player.run, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.mpv.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def key(self, name):
        # Goes through mpv's input bindings, exactly like a remote button.
        self.mpv.command("keypress", name)

    def time_pos(self):
        return self.mpv.get("time-pos") or 0.0

    def test_flip_resume_advance_standby_quit(self):
        p = self.player
        self.assertTrue(wait_for(lambda: p.loaded and self.time_pos() > 2.0))

        self.key("UP")
        self.assertTrue(wait_for(lambda: p.current.number == 2 and p.loaded))
        left_at = ChannelSet(self.root).scan()[0].load_position(["a1.mp4", "a2.mp4"]).seconds
        self.assertGreater(left_at, 2.0)

        self.key("DOWN")
        self.assertTrue(wait_for(lambda: p.current.number == 1 and p.restarted))
        # It resumes from the keyframe before, at most a second back here.
        time.sleep(0.3)
        self.assertGreaterEqual(self.time_pos(), left_at - 1.1, "channel 1 did not resume")

        # a1 is 4 s long: it should roll on into a2 by itself.
        self.assertTrue(wait_for(lambda: p.position.file == "a2.mp4" and p.loaded, 6))

        self.key("UP")
        self.key("UP")
        self.assertTrue(wait_for(lambda: p.standby and p.current.number == 3))

        self.key("Ctrl+q")
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(p.quit_requested)


    def test_resume_in_a_file_with_one_keyframe(self):
        # A quick seek would land at 0:00; the player must notice and seek exactly.
        p = self.player
        make_clip(self.root / "4" / "d1.mp4", 40, keyframe_every=10000)
        ch4 = next(c for c in ChannelSet(self.root).scan() if c.number == 4)
        ch4.save_position(Position("d1.mp4", 25.0))
        self.assertTrue(wait_for(lambda: p.loaded))
        self.key("DOWN")                         # 1 -> 4 (wraps)
        self.assertTrue(wait_for(lambda: p.current.number == 4 and p.loaded))
        # mpv first echoes the requested 25 s; give it time to really play.
        time.sleep(1.5)
        self.assertGreaterEqual(self.time_pos(), 25.0, "resumed too early")
        self.assertLess(self.time_pos(), 28.0)


if __name__ == "__main__":
    unittest.main()
