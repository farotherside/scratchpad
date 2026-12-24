"""Channel discovery and per-channel playback state.

A channel is a numbered subfolder of the channels folder, named either just
its number ("3") or "Channel 3 - Westerns" (the name is shown on screen).
Its video files can sit directly inside or in subfolders, such as
"Show/Season 2/S02E05 - Title.mkv". They play in order and loop: by season
and episode where the file name has an SxxEyy code, else in natural order. Where playback stands is stored as a
small JSON file, written atomically so a pulled plug can't corrupt it.
"""

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple, Union

log = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm", ".mpg", ".mpeg",
    ".ts", ".m2ts", ".wmv", ".flv", ".ogv",
}

STATE_FILENAME = ".state.json"
CHANNEL_INFO_FILENAME = "channel.json"
# How deep to look for episodes inside a channel (show/season/file is 3).
MAX_DEPTH = 4

CHANNEL_DIR_RE = re.compile(r"^(?:channel\s*)?(\d+)(?:\s*[-–—:.]\s*(.*?))?\s*$", re.IGNORECASE)
EPISODE_RE = re.compile(r"\bS(\d{1,3})\s*E(\d{1,4})", re.IGNORECASE)
SEASON_DIR_RE = re.compile(r"^season\s*(\d{1,3})$", re.IGNORECASE)


def natural_key(name: str):
    """Sort key so 'episode2' comes before 'episode10'."""
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", name)]


def parse_channel_dir(name: str) -> Optional[Tuple[int, Optional[str]]]:
    """'3' -> (3, None); 'Channel 8 - MASH' -> (8, 'MASH'); anything else -> None."""
    if name.startswith("."):
        return None
    m = CHANNEL_DIR_RE.match(name)
    if not m or int(m.group(1)) < 1:
        return None
    if not name[0].isdigit() and not name.lower().startswith("channel"):
        return None
    if name[0].isdigit() and m.group(2) is None and not name.strip().isdigit():
        return None
    label = (m.group(2) or "").strip() or None
    return int(m.group(1)), label


def _folder_season(parts: List[str]) -> Optional[int]:
    if len(parts) > 1:
        m = SEASON_DIR_RE.match(parts[-2].strip())
        if m:
            return int(m.group(1))
    return None


def play_key(rel_path: str):
    """Sort key for a file within a channel, given its path inside the channel.

    Files are grouped by their top folder (the show, if there's more than
    one), then go by season and episode: the season from a "Season N" folder
    if there is one, else from the file's SxxEyy code, and the episode from
    the code. (On the stick this was written for, a Season 2 finale is named
    S03E22; its folder was right.) Then natural order; files with no code
    sort after those with one."""
    parts = rel_path.split("/")
    group = natural_key(parts[0]) if len(parts) > 1 else []
    m = EPISODE_RE.search(parts[-1])
    if m:
        season = _folder_season(parts)
        episode = (0, season if season is not None else int(m.group(1)), int(m.group(2)))
    else:
        episode = (1, 0, 0)
    return (group, episode, natural_key(rel_path))


def drop_duplicates(files: List[str]) -> List[str]:
    """The same file name twice in one show is a stray copy: keep the one in
    the season folder its SxxEyy code names (else the first)."""
    def fits(rel: str) -> bool:
        parts = rel.split("/")
        m = EPISODE_RE.search(parts[-1])
        return bool(m) and _folder_season(parts) == int(m.group(1))

    chosen: Dict[Tuple[str, str], str] = {}
    for rel in files:
        parts = rel.split("/")
        key = (parts[0].lower() if len(parts) > 1 else "", parts[-1].lower())
        if key not in chosen or (fits(rel) and not fits(chosen[key])):
            chosen[key] = rel
    keep = set(chosen.values())
    return [f for f in files if f in keep]


def write_json_atomic(path: Path, data: dict) -> None:
    """Write JSON so readers only ever see the old or the new file, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path) -> Optional[dict]:
    """Read a JSON object, returning None if missing or unreadable."""
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log.warning("Ignoring unreadable %s: %s", path, e)
        return None


@dataclass
class Position:
    """Where a channel is: which file, and how far into it (seconds)."""
    file: Optional[str]
    seconds: float = 0.0


class Channel:
    """A numbered channel. Usually one folder; with several channels folders,
    every folder with this number, played together as one channel."""

    def __init__(self, number: int, path: Path, state_path: Path,
                 folder_name: Optional[str] = None, more_paths: Sequence[Path] = ()):
        self.number = number
        self.path = path
        self.paths = [path] + list(more_paths)
        self.state_path = state_path
        # Where each file found by files() lives.
        self._where: Dict[str, Path] = {}
        info = read_json(path / CHANNEL_INFO_FILENAME) or {}
        name = info.get("name")
        # channel.json's name wins over the one in the folder name.
        self.name = name.strip() if isinstance(name, str) and name.strip() else folder_name

    def __repr__(self):
        return "Channel(%d, %r)" % (self.number, str(self.path))

    @property
    def label(self) -> str:
        """Text for the on-screen overlay, e.g. '3' or '3  Westerns'."""
        return "%d  %s" % (self.number, self.name) if self.name else str(self.number)

    def files(self) -> List[str]:
        """Playable files in this channel, in play order, as paths relative to
        the channel folder ("Show/Season 1/S01E01.mkv"). Rescanned every call.
        With several folders, the same relative path in two of them is one
        file (the first folder's copy)."""
        found: List[str] = []
        where: Dict[str, Path] = {}

        def walk(path: Path, prefix: str, depth: int) -> None:
            try:
                entries = list(os.scandir(path))
            except OSError as e:
                log.warning("Cannot read channel %d at %s: %s", self.number, path, e)
                return
            for e in entries:
                if e.name.startswith("."):      # .DS_Store, ._ files, .Trashes...
                    continue
                try:
                    if e.is_dir():               # follows symlinks
                        if depth < MAX_DEPTH:
                            walk(Path(e.path), prefix + e.name + "/", depth + 1)
                    elif os.path.splitext(e.name)[1].lower() in VIDEO_EXTENSIONS and e.is_file():
                        rel = prefix + e.name
                        if rel not in where:
                            where[rel] = root
                            found.append(rel)
                except OSError:
                    pass

        for root in self.paths:
            walk(root, "", 1)
        self._where = where
        return sorted(drop_duplicates(found), key=play_key)

    def full_path(self, rel: str) -> Path:
        """Where a file from files() is on disk."""
        root = self._where.get(rel)
        if root is None:
            root = next((p for p in self.paths if (p / rel).exists()), self.path)
        return root / rel

    def load_position(self, files: List[str]) -> Position:
        """Saved position, adjusted to the files that exist now."""
        if not files:
            return Position(None)
        state = read_json(self.state_path) or {}
        saved = state.get("file")
        seconds = state.get("position", 0)
        if not isinstance(seconds, (int, float)) or seconds < 0:
            seconds = 0.0
        if saved in files:
            return Position(saved, float(seconds))
        if isinstance(saved, str):
            # The saved file is gone: continue with whatever sorts after it.
            after = self._after(saved, files)
            if after is not None:
                return Position(after, 0.0)
        return Position(files[0], 0.0)

    def save_position(self, pos: Position) -> None:
        if pos.file is None:
            return
        try:
            write_json_atomic(self.state_path, {
                "file": pos.file,
                "position": round(max(pos.seconds, 0.0), 2),
            })
        except OSError as e:
            log.error("Could not save state for channel %d: %s", self.number, e)

    def next_file(self, current: Optional[str], files: List[str]) -> Optional[str]:
        """The file after `current`, wrapping to the first."""
        if not files:
            return None
        if current is not None:
            if current in files:
                i = files.index(current) + 1
                return files[i] if i < len(files) else files[0]
            after = self._after(current, files)
            if after is not None:
                return after
        return files[0]

    @staticmethod
    def _after(name: str, files: List[str]) -> Optional[str]:
        """The first file that plays after `name`, which may no longer exist."""
        key = play_key(name)
        return next((f for f in files if play_key(f) > key), None)


def is_channel_dir(entry: os.DirEntry) -> bool:
    try:
        return parse_channel_dir(entry.name) is not None and entry.is_dir()
    except OSError:
        return False


def count_channels(path: Path) -> int:
    """How many numbered channel folders `path` holds (0 if unreadable)."""
    try:
        return sum(1 for e in os.scandir(path) if is_channel_dir(e))
    except OSError:
        return 0


def list_subdirs(path: Path) -> List[Path]:
    """Visible subfolders, in natural order. Raises OSError if unreadable."""
    out = []
    for e in os.scandir(path):
        try:
            if not e.name.startswith(".") and e.is_dir():
                out.append(Path(e.path))
        except OSError:
            pass
    return sorted(out, key=lambda q: natural_key(q.name))


def find_channel_folders(roots: List[Path], depth: int = 3,
                         budget: int = 2000) -> List[Tuple[Path, int]]:
    """Folders under `roots` that hold numbered channel folders, with how
    many. Doesn't look inside a folder once it qualifies, and gives up after
    `budget` folders so a huge drive can't stall the menu."""
    found: Dict[Path, int] = {}
    left = [budget]

    def walk(path: Path, d: int) -> None:
        if left[0] <= 0 or path in found:
            return
        left[0] -= 1
        n = count_channels(path)
        if n:
            found[path] = n
            return
        if d > 0:
            try:
                subdirs = list_subdirs(path)
            except OSError:
                return
            for sub in subdirs:
                walk(sub, d - 1)

    for root in roots:
        walk(Path(root).expanduser(), depth)
    return sorted(found.items(), key=lambda kv: str(kv[0]))


def folder_key(root: Path) -> str:
    """A file-name-safe name for a channels folder, e.g. 'srv-clicker-channels'."""
    try:
        full = str(Path(root).expanduser().resolve())
    except OSError:
        full = str(root)
    return re.sub(r"[^A-Za-z0-9]+", "-", full).strip("-") or "root"


class ChannelSet:
    """All channels under a root folder. Rescanned on demand so channels can
    be added or removed while running.

    With a state_dir, each channels folder keeps its state in a subfolder of
    its own, so switching between folders (say, a USB stick and the SD card)
    doesn't mix up where each channel 3 was."""

    def __init__(self, roots: Union[Path, Sequence[Path]], state_dir: Optional[Path] = None):
        if isinstance(roots, (str, os.PathLike)):
            roots = [roots]
        self.roots = [Path(r) for r in roots] or [Path(".")]
        # The first folder is the main one: its state subfolder holds every
        # channel's place, so adding a folder keeps them.
        self.root = self.roots[0]
        self.state_dir = state_dir
        self.folder_state_dir = state_dir / folder_key(self.root) if state_dir is not None else None
        self._unreadable: Set[Path] = set()

    def _state_path(self, number: int, path: Path) -> Path:
        if self.folder_state_dir is not None:
            return self.folder_state_dir / ("channel-%d.json" % number)
        return path / STATE_FILENAME

    def adopt_legacy_state(self) -> None:
        """Older versions kept channel-N.json directly in state_dir. Move them
        into this folder's own state subfolder, once."""
        if self.folder_state_dir is None or self.folder_state_dir.exists():
            return
        old = sorted(self.state_dir.glob("channel-*.json"))
        if not old:
            return
        self.folder_state_dir.mkdir(parents=True, exist_ok=True)
        for f in old:
            os.replace(f, self.folder_state_dir / f.name)
        log.info("Moved %d channel state files into %s", len(old), self.folder_state_dir)

    def _channel_dirs(self, root: Path) -> Dict[int, Tuple[Path, Optional[str]]]:
        """number -> (folder, name) for one channels folder."""
        try:
            entries = list(os.scandir(root))
        except OSError as e:
            # A USB drive that isn't plugged in: say so once, not every scan.
            if root not in self._unreadable:
                self._unreadable.add(root)
                log.warning("Cannot read channels folder %s: %s", root, e)
            return {}
        self._unreadable.discard(root)
        found = []
        for e in entries:
            if is_channel_dir(e):
                number, name = parse_channel_dir(e.name)
                found.append((number, natural_key(e.name), Path(e.path), name))
        found.sort(key=lambda t: (t[0], t[1]))
        # "01" and "Channel 1 - News" in one folder would both be channel 1;
        # keep the first.
        out: Dict[int, Tuple[Path, Optional[str]]] = {}
        for number, _key, path, name in found:
            out.setdefault(number, (path, name))
        return out

    def scan(self) -> List[Channel]:
        # The same number in several channels folders is one channel that
        # plays them all, e.g. a show continued on a second USB drive.
        merged: Dict[int, List[Tuple[Path, Optional[str]]]] = {}
        for root in self.roots:
            for number, entry in self._channel_dirs(root).items():
                merged.setdefault(number, []).append(entry)
        out = []
        for number in sorted(merged):
            entries = merged[number]
            path = entries[0][0]
            name = next((n for _p, n in entries if n), None)
            out.append(Channel(number, path, self._state_path(number, path), name,
                               more_paths=[p for p, _n in entries[1:]]))
        return out

    @property
    def global_state_path(self) -> Path:
        base = self.state_dir if self.state_dir is not None else self.root
        return base / ".clicker.json"
