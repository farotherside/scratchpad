"""Channel discovery and per-channel playback state.

A channel is a numbered subdirectory of the channels folder. Its video files
play in natural sort order and loop. Where playback stands is stored as a
small JSON file, written atomically so a pulled plug can't corrupt it.
"""

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm", ".mpg", ".mpeg",
    ".ts", ".m2ts", ".wmv", ".flv", ".ogv",
}

STATE_FILENAME = ".state.json"
CHANNEL_INFO_FILENAME = "channel.json"


def natural_key(name: str):
    """Sort key so 'episode2' comes before 'episode10'."""
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", name)]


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
    def __init__(self, number: int, path: Path, state_path: Path):
        self.number = number
        self.path = path
        self.state_path = state_path
        info = read_json(path / CHANNEL_INFO_FILENAME) or {}
        name = info.get("name")
        self.name = name if isinstance(name, str) and name.strip() else None

    def __repr__(self):
        return "Channel(%d, %r)" % (self.number, str(self.path))

    @property
    def label(self) -> str:
        """Text for the on-screen overlay, e.g. '3' or '3  Westerns'."""
        return "%d  %s" % (self.number, self.name) if self.name else str(self.number)

    def files(self) -> List[str]:
        """Playable files in this channel, in play order. Rescanned every call."""
        try:
            entries = list(os.scandir(self.path))
        except OSError as e:
            log.warning("Cannot read channel %d at %s: %s", self.number, self.path, e)
            return []
        names = [
            e.name for e in entries
            if not e.name.startswith(".")
            and os.path.splitext(e.name)[1].lower() in VIDEO_EXTENSIONS
            and e.is_file()  # follows symlinks
        ]
        return sorted(names, key=natural_key)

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
            key = natural_key(saved)
            for name in files:
                if natural_key(name) > key:
                    return Position(name, 0.0)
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
            key = natural_key(current)
            for name in files:
                if natural_key(name) > key:
                    return name
        return files[0]


def is_channel_dir(entry: os.DirEntry) -> bool:
    try:
        return entry.name.isdigit() and int(entry.name) >= 1 and entry.is_dir()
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

    def __init__(self, root: Path, state_dir: Optional[Path] = None):
        self.root = root
        self.state_dir = state_dir
        self.folder_state_dir = state_dir / folder_key(root) if state_dir is not None else None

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

    def scan(self) -> List[Channel]:
        try:
            entries = list(os.scandir(self.root))
        except OSError as e:
            log.error("Cannot read channels folder %s: %s", self.root, e)
            return []
        found = []
        for e in entries:
            if is_channel_dir(e):
                number = int(e.name)
                path = Path(e.path)
                found.append(Channel(number, path, self._state_path(number, path)))
        found.sort(key=lambda c: c.number)
        # "01" and "1" would both be channel 1; keep the first.
        unique, seen = [], set()
        for c in found:
            if c.number not in seen:
                seen.add(c.number)
                unique.append(c)
        return unique

    @property
    def global_state_path(self) -> Path:
        base = self.state_dir if self.state_dir is not None else self.root
        return base / ".clicker.json"
