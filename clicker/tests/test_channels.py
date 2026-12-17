import json
import tempfile
import unittest
from pathlib import Path

from clicker.channels import ChannelSet, Position, natural_key


def touch(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_natural_sort(self):
        names = ["ep10.mkv", "ep2.mkv", "Ep1.mkv"]
        self.assertEqual(sorted(names, key=natural_key), ["Ep1.mkv", "ep2.mkv", "ep10.mkv"])

    def test_scan_finds_numbered_dirs_only(self):
        for d in ["1", "2", "10", "notes", "0"]:
            (self.root / d).mkdir()
        touch(self.root / "3")  # a file, not a dir
        nums = [c.number for c in ChannelSet(self.root).scan()]
        self.assertEqual(nums, [1, 2, 10])

    def test_files_filters_and_sorts(self):
        ch = self.root / "1"
        for n in ["b10.mp4", "b2.mkv", ".hidden.mp4", "notes.txt", ".state.json"]:
            touch(ch / n)
        c = ChannelSet(self.root).scan()[0]
        self.assertEqual(c.files(), ["b2.mkv", "b10.mp4"])

    def test_channel_name(self):
        (self.root / "4").mkdir()
        (self.root / "4" / "channel.json").write_text('{"name": "Westerns"}')
        c = ChannelSet(self.root).scan()[0]
        self.assertEqual(c.label, "4  Westerns")

    def test_position_roundtrip(self):
        touch(self.root / "1" / "a.mp4")
        touch(self.root / "1" / "b.mp4")
        c = ChannelSet(self.root).scan()[0]
        files = c.files()
        self.assertEqual(c.load_position(files), Position("a.mp4", 0.0))
        c.save_position(Position("b.mp4", 123.456))
        self.assertEqual(c.load_position(files), Position("b.mp4", 123.46))
        self.assertEqual(list((self.root / "1").glob("*.tmp")), [])

    def test_missing_file_continues_with_next(self):
        for n in ["e1.mp4", "e3.mp4"]:
            touch(self.root / "1" / n)
        c = ChannelSet(self.root).scan()[0]
        c.save_position(Position("e2.mp4", 50))
        self.assertEqual(c.load_position(c.files()), Position("e3.mp4", 0.0))
        c.save_position(Position("e9.mp4", 50))
        self.assertEqual(c.load_position(c.files()), Position("e1.mp4", 0.0))

    def test_corrupt_state_starts_from_top(self):
        touch(self.root / "1" / "a.mp4")
        (self.root / "1" / ".state.json").write_text("{not json")
        c = ChannelSet(self.root).scan()[0]
        self.assertEqual(c.load_position(c.files()), Position("a.mp4", 0.0))

    def test_next_file_wraps(self):
        for n in ["a.mp4", "b.mp4"]:
            touch(self.root / "1" / n)
        c = ChannelSet(self.root).scan()[0]
        files = c.files()
        self.assertEqual(c.next_file("a.mp4", files), "b.mp4")
        self.assertEqual(c.next_file("b.mp4", files), "a.mp4")

    def test_state_dir_keeps_media_folders_untouched(self):
        touch(self.root / "media" / "1" / "a.mp4")
        state = self.root / "state"
        c = ChannelSet(self.root / "media", state).scan()[0]
        c.save_position(Position("a.mp4", 5))
        self.assertFalse((self.root / "media" / "1" / ".state.json").exists())
        self.assertEqual(json.loads((state / "channel-1.json").read_text())["position"], 5)


if __name__ == "__main__":
    unittest.main()
