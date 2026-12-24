import json
import unittest
from pathlib import Path

from clicker.config import Config, apply_settings
from clicker.menu import ass_color, ass_escape, shorten

from .test_player import PlayerTests


class MenuTests(PlayerTests):
    """The settings menu, driven by key presses like a real keyboard."""

    def setUp(self):
        super().setUp()
        self.p.settings_path = self.root.parent / (self.root.name + "-settings.json")
        self.p.start()
        self.play_started(seconds=40)

    def tearDown(self):
        try:
            self.p.settings_path.unlink()
        except FileNotFoundError:
            pass
        super().tearDown()

    def labels(self):
        return [i.label for i in self.p.menu.screen.items]

    def go_to(self, text):
        """Move the highlight to the first item containing text, and pick it."""
        labels = self.labels()
        target = next(i for i, l in enumerate(labels) if text in l)
        while self.p.menu.screen.index != target:
            self.press("channel_down")
        self.press("select")

    def overlays(self):
        return [c for c in self.mpv.commands if c[0] == "osd-overlay"]

    def paused(self):
        sets = [c[2] for c in self.mpv.commands if c[:2] == ("set_property", "pause")]
        return sets[-1] if sets else False

    # ---------------------------------------------------------------------------

    def test_c_opens_and_closes_the_menu_and_pauses_meanwhile(self):
        self.press("menu")
        self.assertIsNotNone(self.p.menu)
        self.assertTrue(self.paused())
        self.assertEqual(self.overlays()[-1][2], "ass-events")
        self.assertIn("Settings", self.overlays()[-1][3])
        self.press("menu")
        self.assertIsNone(self.p.menu)
        self.assertFalse(self.paused())
        self.assertEqual(self.overlays()[-1][2], "none")

    def test_arrows_move_the_highlight_and_esc_closes(self):
        self.press("menu")
        self.press("channel_down")
        self.press("channel_down")
        self.assertEqual(self.p.menu.screen.index, 2)
        self.press("channel_up")
        self.assertEqual(self.p.menu.screen.index, 1)
        self.press("channel_up")
        self.press("channel_up")   # wraps to the bottom
        self.assertEqual(self.p.menu.screen.index, len(self.labels()) - 1)
        self.press("back")
        self.assertIsNone(self.p.menu)

    def test_channel_keys_dont_change_channel_while_menu_is_open(self):
        self.press("menu")
        self.press("channel_up")
        self.settle()
        self.assertEqual(self.p.current.number, 1)
        self.assertEqual(len(self.mpv.loads()), 1)

    def test_power_closes_menu_and_turns_off(self):
        self.press("menu")
        self.press("power")
        self.assertIsNone(self.p.menu)
        self.assertFalse(self.p.power)

    def test_restart_this_channel_needs_confirming(self):
        self.press("menu")
        self.go_to("Start channel 1 over")
        self.assertEqual(self.labels()[0], "No, go back")
        self.press("select")                  # "No"
        self.assertEqual(self.p.menu.screen.title, "Settings")
        self.assertEqual(len(self.mpv.loads()), 1)
        self.go_to("Start channel 1 over")
        self.press("channel_down")
        self.press("select")                  # "Yes"
        self.assertEqual(self.mpv.loads()[-1], ("1/a1.mp4", 0.0))
        self.assertIn("starts over", self.p.menu.status)

    def test_restart_every_channel(self):
        self.press("channel_up")
        self.settle()
        self.play_started(seconds=20)         # channel 2 is part way through
        self.press("menu")
        self.go_to("every channel")
        self.press("channel_down")
        self.press("select")
        self.assertEqual(self.saved(1).seconds, 0.0)
        self.assertEqual(self.saved(2).seconds, 0.0)
        self.assertEqual(self.mpv.loads()[-1], ("2/b1.mp4", 0.0))

    def test_volume_levelling_toggles_live_and_is_saved(self):
        self.press("menu")
        labels = self.labels()
        target = next(i for i, l in enumerate(labels) if "Volume levelling" in l)
        while self.p.menu.screen.index != target:
            self.press("channel_down")
        self.press("volume_up")
        self.assertIn("Off", self.labels()[target])
        self.assertIn(("set_property", "af", ""), self.mpv.commands)
        saved = json.loads(self.p.settings_path.read_text())
        self.assertEqual(saved, {"normalize_audio": False})

    def test_choose_another_channels_folder(self):
        other = self.root / "elsewhere"
        for ch in ("3", "4"):
            (other / ch).mkdir(parents=True)
            (other / ch / "x.mp4").write_bytes(b"")
        self.p.change_channels_dir(other)
        self.assertIsNone(self.p.menu)
        self.assertEqual(self.mpv.loads()[-1], ("3/x.mp4", 0.0))
        saved = json.loads(self.p.settings_path.read_text())
        self.assertEqual(saved["channels_dir"], str(other))
        # The old folder's place was kept.
        self.assertEqual(self.saved(1).seconds, 40.0)

    def test_folder_browser_refuses_a_folder_without_channels(self):
        (self.root / "empty").mkdir()
        self.press("menu")
        self.go_to("Channels folder")
        self.go_to("Browse")
        self.assertEqual(self.p.menu.screen.title, str(self.root.resolve().parent))
        self.go_to(self.root.name + "/")
        self.go_to("empty/")
        self.go_to("Use this folder")
        self.assertIn("No numbered channel folders", self.p.menu.status)
        self.assertIsNotNone(self.p.menu)

    def test_folder_list_finds_the_current_folder(self):
        self.press("menu")
        self.go_to("Channels folder")
        self.assertTrue(any(l.startswith("✓ ") and "3 channels" in l for l in self.labels()))

    def test_about_screen_shows_the_address(self):
        self.press("menu")
        self.go_to("About")
        self.assertTrue(any(l.startswith("Network address") for l in self.labels()))

    def test_restart_the_player(self):
        self.press("menu")
        self.go_to("Restart the player")
        self.press("channel_down")
        self.press("select")
        self.assertFalse(self.p.running)
        self.assertFalse(self.p.quit_requested)   # exit non-zero, so systemd restarts it

    def test_enter_outside_the_menu_shows_the_channel(self):
        before = len(self.mpv.texts())
        self.press("select")
        self.assertEqual(self.mpv.texts()[before:], ["1"])


# MenuTests borrows PlayerTests' helpers, not its tests.
for _name in dir(PlayerTests):
    if _name.startswith("test_"):
        setattr(MenuTests, _name, None)


class TerminalInputTests(unittest.TestCase):
    def test_mpv_stays_quiet_on_the_console_and_logs_via_the_socket(self):
        from clicker.player import build_mpv_args
        self.assertIn("--msg-level=all=no", build_mpv_args(Config(terminal_input=True), "x", 50))
        self.assertIn("--msg-level=all=error", build_mpv_args(Config(), "x", 50))

    def test_mpv_errors_are_logged(self):
        import tempfile
        from queue import Queue
        from clicker.channels import ChannelSet
        from clicker.player import Player
        from .test_player import FakeMpv
        with tempfile.TemporaryDirectory() as d:
            mpv = FakeMpv()
            p = Player(Config(terminal_input=True), ChannelSet(Path(d)), mpv, Queue())
            p.start()
            self.assertIn(("request_log_messages", "error"), mpv.commands)
            with self.assertLogs("clicker.player", "WARNING") as logs:
                p.handle_event({"event": "log-message", "prefix": "vo/gpu", "text": "boom\n"})
            self.assertIn("mpv: [vo/gpu] boom", logs.output[0])


class SettingsFileTests(unittest.TestCase):
    def test_bad_values_are_ignored(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "settings.json"
            path.write_text('{"channels_dir": "/x", "normalize_audio": "yes", "volume_max": 9}')
            cfg = Config()
            self.assertEqual(apply_settings(cfg, path), {"channels_dir": "/x"})
            self.assertTrue(cfg.normalize_audio)
            self.assertEqual(cfg.volume_max, 90)


class AssTests(unittest.TestCase):
    def test_escape(self):
        self.assertEqual(ass_escape("a{b}c\nd"), "a\\{b\\}c\\Nd")
        self.assertNotIn("\\N", ass_escape("C:\\New"))

    def test_color(self):
        self.assertEqual(ass_color("#4CFF4C"), "&H4CFF4C&")
        self.assertEqual(ass_color("#112233"), "&H332211&")

    def test_shorten_keeps_the_end(self):
        self.assertEqual(shorten("/media/usb-sda1/Shows", 10), "…da1/Shows")
        self.assertEqual(len(shorten("x" * 100, 10)), 10)


if __name__ == "__main__":
    unittest.main()
