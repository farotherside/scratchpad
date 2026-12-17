import json
import os
import tempfile
import unittest
from pathlib import Path
from queue import Queue

from clicker.config import load_config
from clicker.remote import EV_MSC, EVENT, MSC_SCAN, IrRemote, RepeatFilter, find_device, read_scancodes

EV_KEY, EV_SYN = 0x01, 0x00


def event(t, etype, code, value):
    return EVENT.pack(int(t), int(round((t % 1) * 1e6)), etype, code, value)


def scan(t, code):
    # What the kernel sends for one IR frame: a scancode, a key, a sync.
    return event(t, EV_MSC, MSC_SCAN, code) + event(t, EV_KEY, 103, 1) + event(t, EV_SYN, 0, 0)


class FindDeviceTests(unittest.TestCase):
    def test_finds_by_name(self):
        with tempfile.TemporaryDirectory() as d:
            for n, name in [(0, "Logitech USB Keyboard"), (3, "gpio_ir_recv"), (1, "vc4-hdmi-0")]:
                p = Path(d) / ("event%d" % n) / "device"
                p.mkdir(parents=True)
                (p / "name").write_text(name + "\n")
            self.assertEqual(find_device("gpio_ir_recv", d, "/dev/input"), "/dev/input/event3")
            self.assertIsNone(find_device("flirc", d, "/dev/input"))


class ReadScancodesTests(unittest.TestCase):
    def test_reads_only_scancodes_across_partial_reads(self):
        r, w = os.pipe()
        data = scan(100.25, 0x40) + scan(100.36, 0x40) + event(101, EV_MSC, MSC_SCAN, -2)
        # Write in awkward pieces, as reads may split events.
        for i in range(0, len(data), 7):
            os.write(w, data[i:i + 7])
        os.close(w)
        got = list(read_scancodes(r))
        os.close(r)
        self.assertEqual([c for _, c in got], [0x40, 0x40, 0xFFFFFFFE])
        self.assertAlmostEqual(got[0][0], 100.25, places=3)


class RepeatFilterTests(unittest.TestCase):
    def test_held_button_is_one_press(self):
        f = RepeatFilter(0.35)
        presses = [f.is_new_press(0x40, t) for t in (0.0, 0.11, 0.22, 0.33, 0.44)]
        self.assertEqual(presses, [True, False, False, False, False])

    def test_separate_presses_and_other_buttons(self):
        f = RepeatFilter(0.35)
        self.assertTrue(f.is_new_press(0x40, 0.0))
        self.assertTrue(f.is_new_press(0x40, 0.5))   # let go, pressed again
        self.assertTrue(f.is_new_press(0x41, 0.6))   # different button
        self.assertTrue(f.is_new_press(0x40, 0.7))


class IrRemoteTests(unittest.TestCase):
    def test_maps_known_codes_and_ignores_others(self):
        q = Queue()
        remote = IrRemote("gpio_ir_recv", {0x40: "channel_up", 0x10: "tv_power"}, q, 0.35, "k")
        remote.handle(0.0, 0x40)
        remote.handle(0.1, 0x40)         # repeat of the held button
        remote.handle(1.0, 0x55)         # the TV's volume button: not ours
        remote.handle(2.0, 0x10)
        got = []
        while not q.empty():
            got.append(q.get()["args"])
        self.assertEqual(got, [["k", "channel_up"], ["k", "tv_power"]])


class IrConfigTests(unittest.TestCase):
    def load(self, data):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(data, f)
        try:
            return load_config(f.name)
        finally:
            os.unlink(f.name)

    def test_codes_in_hex_strings_or_numbers(self):
        cfg = self.load({"ir_codes": {"channel_up": ["0x40", 65], "tv_power": ["0x10"]}})
        self.assertEqual(cfg.ir_code_map(), {0x40: "channel_up", 65: "channel_up", 0x10: "tv_power"})

    def test_rejects_unknown_action_bad_code_and_clash(self):
        for bad in ({"ir_codes": {"mute": ["0x1"]}},
                    {"ir_codes": {"channel_up": ["zz"]}},
                    {"ir_codes": {"channel_up": ["0x1"], "channel_down": ["1"]}},
                    {"tv_power": "sometimes"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.load(bad)


if __name__ == "__main__":
    unittest.main()
