import tempfile
import unittest
from pathlib import Path
from queue import Queue

from clicker.channels import ChannelSet, Position
from clicker.config import Config
from clicker.player import Player


class FakeMpv:
    """Records commands and plays back the events real mpv would send."""

    def __init__(self):
        self.commands = []
        self.next_entry = 1
        self.time_pos = None
        self.volume = None

    def command(self, *args):
        self.commands.append(args)
        if args[0] == "set_property" and args[1] == "volume":
            self.volume = args[2]

    def set(self, name, value):
        self.command("set_property", name, value)

    def get(self, name, default=None):
        return self.time_pos if name == "time-pos" else default

    def loads(self):
        """(path, start) for every loadfile, in order."""
        out, start = [], None
        for c in self.commands:
            if c[:2] == ("set_property", "start"):
                start = float(c[2])
            elif c[0] == "loadfile" and not c[1].startswith("av://"):
                out.append((Path(c[1]).parent.name + "/" + Path(c[1]).name, start))
        return out

    def texts(self):
        return [c[1] for c in self.commands if c[0] == "show-text"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class PlayerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for ch, names in {"1": ["a1.mp4", "a2.mp4"], "2": ["b1.mp4"], "5": ["c1.mp4"]}.items():
            (self.root / ch).mkdir()
            for n in names:
                (self.root / ch / n).write_bytes(b"")
        self.cfg = Config(channels_dir=str(self.root))
        self.mpv = FakeMpv()
        self.clock = Clock()
        self.p = self.make_player()

    def tearDown(self):
        self.tmp.cleanup()

    def make_player(self):
        p = Player(self.cfg, ChannelSet(self.root), self.mpv, Queue(), clock=self.clock)
        return p

    def play_started(self, seconds=None):
        """Simulate mpv starting the file we just asked for."""
        entry = self.mpv.next_entry
        self.mpv.next_entry += 1
        self.p.handle_event({"event": "start-file", "playlist_entry_id": entry})
        self.p.handle_event({"event": "file-loaded"})
        if seconds is not None:
            self.watch(seconds)
        return entry

    def watch(self, seconds):
        self.mpv.time_pos = seconds
        self.p.handle_event({"event": "property-change", "id": 1, "name": "time-pos", "data": seconds})

    def press(self, action):
        self.p.handle_event({"event": "client-message", "args": ["clicker-key", action]})

    def settle(self):
        self.clock.t += self.cfg.settle_seconds + 0.01
        self.p.tick()

    def saved(self, ch):
        c = next(c for c in ChannelSet(self.root).scan() if c.number == ch)
        return c.load_position(c.files())

    # ---------------------------------------------------------------------------

    def test_starts_on_first_channel(self):
        self.p.start()
        self.assertEqual(self.mpv.loads(), [("1/a1.mp4", 0.0)])
        self.assertIn("1", self.mpv.texts())

    def test_flip_away_and_back_resumes(self):
        self.p.start()
        self.play_started(120.0)
        self.press("channel_up")
        self.settle()
        self.assertEqual(self.saved(1), Position("a1.mp4", 120.0))
        self.play_started(30.0)
        self.press("channel_down")
        self.settle()
        self.assertEqual(self.saved(2), Position("b1.mp4", 30.0))
        # Back on channel 1, a few seconds before where we left it.
        self.assertEqual(self.mpv.loads()[-1], ("1/a1.mp4", 117.0))

    def test_rapid_presses_switch_once(self):
        self.p.start()
        self.play_started(10.0)
        for _ in range(2):
            self.press("channel_up")
            self.clock.t += 0.2
            self.p.tick()
        self.settle()
        # Skipped over channel 2 straight to 5 (channels can have gaps).
        self.assertEqual([l[0] for l in self.mpv.loads()], ["1/a1.mp4", "5/c1.mp4"])

    def test_channel_wraps_around(self):
        self.p.start()
        self.play_started(1.0)
        self.press("channel_down")
        self.settle()
        self.assertEqual(self.mpv.loads()[-1][0], "5/c1.mp4")

    def test_end_of_file_advances_and_loops(self):
        self.p.start()
        e = self.play_started(500.0)
        self.p.handle_event({"event": "end-file", "reason": "eof", "playlist_entry_id": e})
        self.assertEqual(self.mpv.loads()[-1], ("1/a2.mp4", 0.0))
        self.assertEqual(self.saved(1), Position("a2.mp4", 0.0))
        e = self.play_started(500.0)
        self.p.handle_event({"event": "end-file", "reason": "eof", "playlist_entry_id": e})
        self.assertEqual(self.mpv.loads()[-1], ("1/a1.mp4", 0.0))

    def test_stale_end_file_is_ignored(self):
        self.p.start()
        old = self.play_started(50.0)
        self.press("channel_up")
        self.settle()
        # The old file's end arrives after we've already switched.
        self.p.handle_event({"event": "end-file", "reason": "stop", "playlist_entry_id": old})
        self.p.handle_event({"event": "end-file", "reason": "eof", "playlist_entry_id": old})
        self.assertEqual(len(self.mpv.loads()), 2)

    def test_unplayable_files_lead_to_standby(self):
        self.p.start()
        for _ in range(2):
            entry = self.mpv.next_entry
            self.mpv.next_entry += 1
            self.p.handle_event({"event": "start-file", "playlist_entry_id": entry})
            self.p.handle_event({"event": "end-file", "reason": "error", "playlist_entry_id": entry})
        self.assertTrue(self.p.standby)
        self.assertIn("1\nPlease stand by", self.mpv.texts())

    def test_empty_channel_stands_by_then_recovers(self):
        (self.root / "3").mkdir()
        self.p.start()
        self.play_started(5.0)
        self.press("channel_up")
        self.press("channel_up")
        self.settle()
        self.assertTrue(self.p.standby)
        (self.root / "3" / "new.mp4").write_bytes(b"")
        self.clock.t += 31
        self.p.tick()
        self.assertFalse(self.p.standby)
        self.assertEqual(self.mpv.loads()[-1], ("3/new.mp4", 0.0))

    def test_flipping_past_unloaded_channel_keeps_its_position(self):
        self.p.start()
        self.play_started(200.0)
        self.press("channel_up")
        self.settle()
        self.play_started(80.0)
        self.press("channel_down")
        self.settle()
        # Leave channel 1 again before its file has loaded.
        self.press("channel_up")
        self.settle()
        self.assertEqual(self.saved(1), Position("a1.mp4", 200.0))

    def test_volume_is_clamped_and_remembered(self):
        self.p.start()
        for _ in range(20):
            self.press("volume_up")
        self.assertEqual(self.p.volume, self.cfg.volume_max)
        self.p.shutdown()
        p2 = Player(self.cfg, ChannelSet(self.root), FakeMpv(), Queue(), clock=self.clock)
        self.assertEqual(p2.volume, self.cfg.volume_max)

    def test_restart_resumes_last_channel(self):
        self.p.start()
        self.play_started(1.0)
        self.press("channel_up")
        self.settle()
        self.play_started(42.0)
        self.p.shutdown()
        mpv2 = FakeMpv()
        p2 = Player(self.cfg, ChannelSet(self.root), mpv2, Queue(), clock=self.clock)
        p2.start()
        self.assertEqual(mpv2.loads(), [("2/b1.mp4", 39.0)])

    def test_power_off_then_any_key_turns_on(self):
        self.p.start()
        self.play_started(60.0)
        self.press("power")
        self.assertFalse(self.p.power)
        self.assertEqual(self.saved(1), Position("a1.mp4", 60.0))
        self.press("channel_up")  # any button wakes it, without changing channel
        self.assertTrue(self.p.power)
        self.assertEqual(self.mpv.loads()[-1], ("1/a1.mp4", 57.0))


class FakeTv:
    def __init__(self, cec_works):
        self.cec_works = cec_works
        self.pokes = 0
        self.switches = 0

    def poke(self):
        self.pokes += 1

    def switch_input(self):
        self.switches += 1


class TvPowerTests(PlayerTests):
    """The TV is switched on and off with its own remote; the player follows.
    Inherits every PlayerTests case, so they also run with TV tracking on."""

    def make_player(self):
        self.tv = FakeTv(cec_works=True)
        self.cfg.tv_power = "auto"
        return Player(self.cfg, ChannelSet(self.root), self.mpv, Queue(),
                      clock=self.clock, tv=self.tv)

    def tv_state(self, state):
        self.p.handle_event({"event": "clicker-tv", "state": state})

    def pauses(self):
        return [c[2] for c in self.mpv.commands if c[:2] == ("set_property", "pause")]

    def test_tv_off_pauses_and_saves_then_on_resumes(self):
        self.p.start()
        self.play_started(95.0)
        self.tv_state("on")              # routine report: nothing to do
        self.assertEqual(self.pauses(), [])
        self.tv_state("standby")
        self.assertEqual(self.pauses(), [True])
        self.assertEqual(self.saved(1), Position("a1.mp4", 95.0))
        self.tv_state("standby")         # still off: no repeat
        self.tv_state("on")
        self.assertEqual(self.pauses(), [True, False])
        self.assertEqual(self.tv.switches, 1)

    def test_tv_power_button_asks_the_tv_when_cec_works(self):
        self.p.start()
        self.press("tv_power")
        self.assertEqual(self.tv.pokes, 1)
        self.assertEqual(self.pauses(), [])

    def test_without_cec_the_power_button_toggles(self):
        self.tv.cec_works = False
        self.p.start()
        self.play_started(10.0)
        self.press("tv_power")
        self.press("tv_power")
        self.assertEqual(self.pauses(), [True, False])
        self.assertEqual(self.tv.switches, 0)

    def test_channel_press_while_paused_resumes_and_switches(self):
        self.p.start()
        self.play_started(10.0)
        self.tv_state("standby")
        self.press("channel_up")
        self.settle()
        self.assertEqual(self.pauses(), [True, False])
        self.assertEqual(self.mpv.loads()[-1][0], "2/b1.mp4")

    def test_mode_off_ignores_the_tv(self):
        self.cfg.tv_power = "off"
        self.tv.cec_works = False
        self.p.start()
        self.press("tv_power")
        self.assertEqual((self.pauses(), self.tv.pokes), ([], 0))


if __name__ == "__main__":
    unittest.main()
