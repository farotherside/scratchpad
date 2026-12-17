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
from typing import List, Optional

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


class ChannelSet:
    """All channels under a root folder. Rescanned on demand so channels can
    be added or removed while running."""

    def __init__(self, root: Path, state_dir: Optional[Path] = None):
        self.root = root
        self.state_dir = state_dir

    def _state_path(self, number: int, path: Path) -> Path:
        if self.state_dir is not None:
            return self.state_dir / ("channel-%d.json" % number)
        return path / STATE_FILENAME

    def scan(self) -> List[Channel]:
        try:
            entries = list(os.scandir(self.root))
        except OSError as e:
            log.error("Cannot read channels folder %s: %s", self.root, e)
            return []
        found = []
        for e in entries:
            if e.name.isdigit() and int(e.name) >= 1 and e.is_dir():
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
