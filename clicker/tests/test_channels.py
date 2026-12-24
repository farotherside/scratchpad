import json
import tempfile
import unittest
from pathlib import Path

from clicker.channels import (ChannelSet, Position, count_channels, find_channel_folders,
                              list_subdirs, natural_key, parse_channel_dir)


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
        files = list(state.glob("*/channel-1.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text())["position"], 5)

    def test_each_folder_keeps_its_own_state(self):
        touch(self.root / "usb" / "1" / "a.mp4")
        touch(self.root / "sd" / "1" / "a.mp4")
        state = self.root / "state"
        ChannelSet(self.root / "usb", state).scan()[0].save_position(Position("a.mp4", 50))
        sd = ChannelSet(self.root / "sd", state).scan()[0]
        self.assertEqual(sd.load_position(["a.mp4"]).seconds, 0.0)

    def test_old_state_files_are_adopted_once(self):
        touch(self.root / "media" / "1" / "a.mp4")
        state = self.root / "state"
        state.mkdir()
        (state / "channel-1.json").write_text('{"file": "a.mp4", "position": 7}')
        cs = ChannelSet(self.root / "media", state)
        cs.adopt_legacy_state()
        self.assertFalse((state / "channel-1.json").exists())
        self.assertEqual(cs.scan()[0].load_position(["a.mp4"]).seconds, 7.0)
        cs.adopt_legacy_state()  # nothing left to do; mustn't fail

    def test_find_channel_folders(self):
        touch(self.root / "drive" / "shows" / "1" / "a.mp4")
        touch(self.root / "drive" / "shows" / "2" / "b.mp4")
        touch(self.root / "drive" / "photos" / "x.jpg")
        (self.root / "drive" / ".hidden" / "1").mkdir(parents=True)
        found = find_channel_folders([self.root])
        self.assertEqual(found, [(self.root / "drive" / "shows", 2)])
        self.assertEqual(count_channels(self.root / "drive"), 0)
        self.assertEqual([p.name for p in list_subdirs(self.root / "drive")], ["photos", "shows"])



class ShowLayoutTests(unittest.TestCase):
    """The layout on the USB stick:
    Channel 8 - MASH/M.A.S.H/Season 10/S10E01 - That's Show Biz.mkv"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_channel_folder_names(self):
        self.assertEqual(parse_channel_dir("Channel 8 - MASH"), (8, "MASH"))
        self.assertEqual(parse_channel_dir("Channel 2 - Hudson & Rex"), (2, "Hudson & Rex"))
        self.assertEqual(parse_channel_dir("channel 12"), (12, None))
        self.assertEqual(parse_channel_dir("3"), (3, None))
        for not_a_channel in ("Season 1", "2024 photos", "Channel 0 - Off", ".Trashes", "10x"):
            self.assertIsNone(parse_channel_dir(not_a_channel), not_a_channel)

    def test_named_folders_are_channels_with_their_names(self):
        touch(self.root / "Channel 8 - MASH" / "M.A.S.H" / "Season 1" / "S01E01 - Pilot.mkv")
        touch(self.root / "Channel 10 - Superstore" / "Superstore" / "Season 1" / "S01E01 - Pilot.mp4")
        touch(self.root / ".Spotlight-V100" / "Store-V2" / "x")
        chans = ChannelSet(self.root).scan()
        self.assertEqual([c.label for c in chans], ["8  MASH", "10  Superstore"])
        self.assertEqual(count_channels(self.root), 2)

    def test_channel_json_name_wins(self):
        touch(self.root / "Channel 8 - MASH" / "a.mkv")
        (self.root / "Channel 8 - MASH" / "channel.json").write_text('{"name": "M*A*S*H"}')
        self.assertEqual(ChannelSet(self.root).scan()[0].label, "8  M*A*S*H")

    def test_episodes_found_in_show_and_season_folders_in_order(self):
        show = self.root / "Channel 8 - MASH" / "M.A.S.H"
        for season, ep in ((1, 1), (1, 2), (2, 1), (10, 1), (9, 24)):
            touch(show / ("Season %d" % season) / ("S%02dE%02d - x.mkv" % (season, ep)))
        touch(show / "Season 1" / "._S01E01 - x.mkv")      # macOS litter
        touch(show / "Season 1" / ".DS_Store")
        touch(show / "Season 1" / "notes.txt")
        files = ChannelSet(self.root).scan()[0].files()
        self.assertEqual(files, [
            "M.A.S.H/Season 1/S01E01 - x.mkv",
            "M.A.S.H/Season 1/S01E02 - x.mkv",
            "M.A.S.H/Season 2/S02E01 - x.mkv",
            "M.A.S.H/Season 9/S09E24 - x.mkv",
            "M.A.S.H/Season 10/S10E01 - x.mkv",
        ])

    def test_season_folder_beats_a_wrong_code_in_the_name(self):
        # On the stick, the Season 2 finale is named S03E22.
        show = self.root / "Channel 10 - Superstore" / "Superstore"
        touch(show / "Season 2" / "S02E21 - Cheyenne's Wedding.mp4")
        touch(show / "Season 2" / "S03E22 - Tornado.mp4")
        touch(show / "Season 3" / "S03E01 - Grand Re-Opening.mp4")
        touch(show / "Season 3" / "S03E22 - Town Hall.mp4")
        names = [f.split("/")[-1] for f in ChannelSet(self.root).scan()[0].files()]
        self.assertEqual(names, ["S02E21 - Cheyenne's Wedding.mp4", "S03E22 - Tornado.mp4",
                                 "S03E01 - Grand Re-Opening.mp4", "S03E22 - Town Hall.mp4"])

    def test_stray_copy_in_another_season_folder_is_skipped(self):
        # On the stick, S05E12 is in Season 1 as well as Season 5.
        show = self.root / "Channel 10 - Superstore" / "Superstore"
        touch(show / "Season 1" / "S01E01 - Pilot.mp4")
        touch(show / "Season 1" / "S05E12 - Myrtle.mp4")
        touch(show / "Season 5" / "S05E11 - Lady Boss.mp4")
        touch(show / "Season 5" / "S05E12 - Myrtle.mp4")
        files = ChannelSet(self.root).scan()[0].files()
        self.assertEqual(files, ["Superstore/Season 1/S01E01 - Pilot.mp4",
                                 "Superstore/Season 5/S05E11 - Lady Boss.mp4",
                                 "Superstore/Season 5/S05E12 - Myrtle.mp4"])

    def test_double_episodes_sort_by_their_first_number(self):
        season = self.root / "Channel 5 - ALF" / "ALF" / "Season 1"
        for name in ("S01E15 - a.mp4", "S01E16-E17 - Try to Remember.mp4", "S01E18 - b.mp4"):
            touch(season / name)
        names = [f.split("/")[-1] for f in ChannelSet(self.root).scan()[0].files()]
        self.assertEqual(names[1], "S01E16-E17 - Try to Remember.mp4")

    def test_resume_and_advance_across_season_folders(self):
        show = self.root / "Channel 9 - Ghosts" / "Ghosts (UK)"
        touch(show / "Season 1" / "S01E06 - x.mkv")
        touch(show / "Season 2" / "S02E01 - y.mkv")
        state = self.root.parent / (self.root.name + "-state")
        c = ChannelSet(self.root, state).scan()[0]
        files = c.files()
        self.assertEqual(c.next_file(files[0], files), "Ghosts (UK)/Season 2/S02E01 - y.mkv")
        self.assertEqual(c.next_file(files[1], files), files[0])   # loops
        c.save_position(Position(files[1], 300))
        self.assertEqual(c.load_position(files), Position(files[1], 300.0))

    def test_deleted_episode_continues_with_the_next(self):
        show = self.root / "Channel 9 - Ghosts" / "Ghosts (UK)"
        touch(show / "Season 1" / "S01E01 - a.mkv")
        touch(show / "Season 2" / "S02E01 - c.mkv")
        c = ChannelSet(self.root).scan()[0]
        # S01E06 was watched and then deleted from the drive.
        self.assertEqual(c.next_file("Ghosts (UK)/Season 1/S01E06 - b.mkv", c.files()),
                         "Ghosts (UK)/Season 2/S02E01 - c.mkv")

    def test_find_channel_folders_finds_the_stick(self):
        touch(self.root / "mnt" / "MEDIA" / "Channel 2 - Hudson & Rex" / "H" / "Season 1" / "S01E01.mkv")
        touch(self.root / "mnt" / "MEDIA" / "Channel 3 - Camp Snoopy" / "C" / "Season 1" / "S01E01.mkv")
        self.assertEqual(find_channel_folders([self.root / "mnt"]), [(self.root / "mnt" / "MEDIA", 2)])


if __name__ == "__main__":
    unittest.main()


class SeveralFoldersTests(unittest.TestCase):
    """More than one channels folder: the same number in several is one
    channel, e.g. a show that continues on a second USB drive."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.a, self.b = self.root / "stick-a", self.root / "stick-b"
        touch(self.a / "Channel 8 - MASH" / "MASH" / "Season 1" / "S01E01 - Pilot.mkv")
        touch(self.a / "Channel 8 - MASH" / "MASH" / "Season 2" / "S02E01 - Again.mkv")
        touch(self.b / "8" / "MASH" / "Season 3" / "S03E01 - More.mkv")
        touch(self.a / "2" / "news.mp4")
        touch(self.b / "Channel 4 - Films" / "film.mp4")
        self.state = self.root / "state"

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_number_plays_both_folders_in_order(self):
        chans = ChannelSet([self.a, self.b], self.state).scan()
        self.assertEqual([c.number for c in chans], [2, 4, 8])
        mash = chans[2]
        self.assertEqual(mash.name, "MASH")
        files = mash.files()
        self.assertEqual(files, ["MASH/Season 1/S01E01 - Pilot.mkv",
                                 "MASH/Season 2/S02E01 - Again.mkv",
                                 "MASH/Season 3/S03E01 - More.mkv"])
        self.assertEqual(mash.full_path(files[0]), self.a / "Channel 8 - MASH" / files[0])
        self.assertEqual(mash.full_path(files[2]), self.b / "8" / files[2])
        self.assertEqual(mash.next_file(files[1], files), files[2])

    def test_name_comes_from_whichever_folder_has_one(self):
        chans = ChannelSet([self.b, self.a]).scan()
        self.assertEqual(next(c for c in chans if c.number == 8).name, "MASH")
        self.assertEqual(next(c for c in chans if c.number == 4).name, "Films")

    def test_the_same_file_in_both_is_played_once(self):
        touch(self.b / "2" / "news.mp4")
        c = next(c for c in ChannelSet([self.a, self.b]).scan() if c.number == 2)
        self.assertEqual(c.files(), ["news.mp4"])
        self.assertEqual(c.full_path("news.mp4"), self.a / "2" / "news.mp4")

    def test_a_missing_folder_is_skipped_and_reported_once(self):
        cs = ChannelSet([self.a, self.root / "unplugged"], self.state)
        with self.assertLogs("clicker.channels", "WARNING") as logs:
            self.assertEqual([c.number for c in cs.scan()], [2, 8])
            cs.scan()
        self.assertEqual(len(logs.output), 1)

    def test_adding_a_folder_keeps_every_place(self):
        mash = next(c for c in ChannelSet([self.a], self.state).scan() if c.number == 8)
        mash.save_position(Position("MASH/Season 2/S02E01 - Again.mkv", 300))
        mash = next(c for c in ChannelSet([self.a, self.b], self.state).scan() if c.number == 8)
        self.assertEqual(mash.load_position(mash.files()),
                         Position("MASH/Season 2/S02E01 - Again.mkv", 300))
