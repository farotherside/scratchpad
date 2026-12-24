import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from clicker.channels import Position
from clicker.config import Config
from clicker.player import build_mpv_args
from clicker.static import SECONDS, make_static

from .test_player import FakeMpv, PlayerTests

STATIC = "/tmp/static.mkv"


class PlaylistMpv(FakeMpv):
    """Like real mpv, answers loadfile with the new playlist entry's id."""

    def __init__(self):
        super().__init__()
        self.last_id = 0
        self.ids = {}                     # basename -> latest entry id

    def command(self, *args):
        super().command(*args)
        if args[0] == "loadfile":
            self.last_id += 1
            self.ids[Path(args[1]).name] = self.last_id
            return {"playlist_entry_id": self.last_id}
        return None

    def queued(self):
        """(file, start) for each loadfile with per-file options, in order."""
        out = []
        for c in self.commands:
            if c[0] == "loadfile" and len(c) >= 5:
                start = float(c[4].split("start=")[1].split(",")[0])
                out.append((Path(c[1]).parent.name + "/" + Path(c[1]).name, c[2], start))
        return out


class StaticTests(PlayerTests):
    def setUp(self):
        super().setUp()
        self.mpv = PlaylistMpv()
        self.p = self.make_player()
        self.p.static_path = STATIC
        self.p.start()
        self.play_file("a1.mp4", seconds=120.0)

    def play_file(self, name, seconds=None):
        """Simulate mpv starting the latest entry for this file."""
        entry = self.mpv.ids[name]
        self.p.handle_event({"event": "start-file", "playlist_entry_id": entry})
        self.p.handle_event({"event": "file-loaded"})
        if seconds is not None:
            self.watch(seconds)
        return entry

    def play_static(self):
        entry = self.mpv.ids["static.mkv"]
        self.p.handle_event({"event": "start-file", "playlist_entry_id": entry})
        self.p.handle_event({"event": "file-loaded"})
        self.watch(0.1)
        self.p.handle_event({"event": "end-file", "reason": "eof", "playlist_entry_id": entry})

    # ---------------------------------------------------------------------------

    def test_press_switches_at_once_behind_static(self):
        self.press("channel_up")
        self.assertIsNone(self.p.pending_channel)     # no settling wait
        self.assertEqual(self.mpv.queued()[-2:], [("tmp/static.mkv", "replace", 0.0),
                                                  ("2/b1.mp4", "append", 0.0)])
        self.assertIn("2", self.mpv.texts())
        # The static skips volume levelling.
        static_load = [c for c in self.mpv.commands if c[0] == "loadfile" and c[1] == STATIC][-1]
        self.assertIn("af=", static_load[4])

    def test_leaving_saves_and_coming_back_resumes(self):
        self.press("channel_up")
        self.assertEqual(self.saved(1), Position("a1.mp4", 120.0))
        self.play_static()
        self.play_file("b1.mp4", seconds=30.0)
        self.press("channel_down")
        self.assertEqual(self.saved(2), Position("b1.mp4", 30.0))
        self.assertEqual(self.mpv.queued()[-1], ("1/a1.mp4", "append", 117.0))

    def test_static_playing_doesnt_count_as_watching(self):
        self.press("channel_up")
        self.play_static()
        self.assertFalse(self.p.loaded)
        self.assertEqual(self.p.position, Position("b1.mp4", 0.0))
        # Leaving before channel 2 ever appeared keeps its saved place as it was.
        self.press("channel_up")
        self.assertEqual(self.saved(2), Position("b1.mp4", 0.0))

    def test_static_ending_doesnt_skip_an_episode(self):
        self.press("channel_up")
        self.play_static()
        self.assertEqual([q[0] for q in self.mpv.queued()][-1], "2/b1.mp4")
        self.assertEqual(len(self.mpv.queued()), 2)

    def test_mashing_never_saves_the_channels_passed_over(self):
        for _ in range(3):
            self.press("channel_up")       # 2, 5, 1: none of them got going
        self.assertEqual(self.mpv.queued()[-1], ("1/a1.mp4", "append", 117.0))
        self.assertEqual(self.saved(1), Position("a1.mp4", 120.0))

    def test_only_one_channel_resumes_where_it_was(self):
        for ch in ("2", "5"):
            shutil.rmtree(self.root / ch)
        self.press("channel_up")
        self.assertEqual(self.mpv.queued()[-1], ("1/a1.mp4", "append", 117.0))

    def come_back_to_channel_1(self):
        self.press("channel_up")
        self.play_static()
        self.play_file("b1.mp4", seconds=30.0)
        self.press("channel_down")          # resume 1 at 117 s
        self.play_static()

    def resume_lands_at(self, seconds):
        """mpv first echoes the requested start, then reports the truth."""
        self.play_file("a1.mp4", seconds=117.0)
        self.p.handle_event({"event": "playback-restart"})
        self.watch(seconds)

    def seeks(self):
        return [c for c in self.mpv.commands if c[0] == "seek"]

    def test_resume_landing_a_little_early_is_left_alone(self):
        self.come_back_to_channel_1()
        self.resume_lands_at(110.0)
        self.assertFalse(self.seeks())

    def test_requested_start_echo_isnt_mistaken_for_the_landing(self):
        self.come_back_to_channel_1()
        self.play_file("a1.mp4", seconds=117.0)   # before playback-restart
        self.assertFalse(self.seeks())
        self.assertEqual(self.p.resume_target, 117.0)

    def test_resume_landing_far_too_early_seeks_exactly(self):
        self.come_back_to_channel_1()
        self.resume_lands_at(0.1)                # one keyframe, at the start
        self.assertIn(("seek", "117.00", "absolute+exact"), self.mpv.commands)
        self.assertEqual(self.p.position.seconds, 117.0)
        self.p.handle_event({"event": "playback-restart"})
        self.watch(117.5)
        self.watch(3.0)                         # later updates aren't second-guessed
        self.assertEqual(len(self.seeks()), 1)

    def test_end_of_episode_has_no_static(self):
        entry = self.mpv.ids["a1.mp4"]
        before = len(self.mpv.queued())
        self.p.handle_event({"event": "end-file", "reason": "eof", "playlist_entry_id": entry})
        self.assertEqual(len(self.mpv.queued()), before)
        self.assertEqual(self.mpv.loads()[-1][0], "1/a2.mp4")


for _name in dir(PlayerTests):
    if _name.startswith("test_"):
        setattr(StaticTests, _name, None)


class MpvArgsTests(unittest.TestCase):
    def test_quick_seeks_and_prefetch(self):
        args = build_mpv_args(Config(), "x", 50)
        self.assertIn("--hr-seek=no", args)
        self.assertIn("--prefetch-playlist=yes", args)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class MakeStaticTests(unittest.TestCase):
    def test_makes_a_quarter_second_clip_with_sound(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "static.mkv")
            self.assertTrue(make_static(out))
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                 "-of", "default=nw=1", out], capture_output=True, text=True).stdout
            self.assertIn("codec_type=video", probe)
            self.assertIn("codec_type=audio", probe)
            duration = float(probe.split("duration=")[1].split()[0])
            self.assertAlmostEqual(duration, SECONDS, delta=0.05)

    def test_missing_ffmpeg_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertLogs("clicker.static", "WARNING"):
                self.assertFalse(make_static(os.path.join(d, "s.mkv"), ffmpeg="/nonexistent"))


if __name__ == "__main__":
    unittest.main()
