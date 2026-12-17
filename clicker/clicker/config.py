"""Settings, loaded from an optional JSON file over built-in defaults."""

import json
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Dict, List, Optional

# mpv key names -> actions. A FLIRC receiver is programmed to send these keys.
DEFAULT_KEYS: Dict[str, List[str]] = {
    "channel_up": ["UP", "PGUP"],
    "channel_down": ["DOWN", "PGDWN"],
    "volume_up": ["RIGHT", "+", "="],
    "volume_down": ["LEFT", "-"],
    "power": ["p", "POWER"],
    "quit": ["Ctrl+q"],  # for development; leave it off the real remote
}

ACTIONS = set(DEFAULT_KEYS)


@dataclass
class Config:
    channels_dir: str = "channels"
    # Where per-channel state goes. Unset: a .state.json inside each channel
    # folder. Set it to keep state out of the media folders entirely.
    state_dir: Optional[str] = None

    mpv_path: str = "mpv"
    mpv_args: List[str] = field(default_factory=list)
    fullscreen: bool = True
    normalize_audio: bool = True
    # Let mpv read keys from the console it was started on. Needed on the Pi,
    # where there's no window to take keyboard focus.
    terminal_input: bool = False

    # Channel presses are gathered for this long before actually switching,
    # so mashing the button doesn't thrash through channels.
    settle_seconds: float = 0.6
    save_interval_seconds: float = 10.0
    # Back up a little when returning to a channel, to pick the thread up again.
    resume_rewind_seconds: float = 3.0
    overlay_seconds: float = 3.0
    standby_text: str = "Please stand by"

    volume_default: int = 60
    volume_min: int = 5
    volume_max: int = 90
    volume_step: int = 5

    osd_font_size: int = 90
    osd_color: str = "#4CFF4C"

    keys: Dict[str, List[str]] = field(default_factory=lambda: dict(DEFAULT_KEYS))

    # Commands run on power off / on, e.g. to put the TV to sleep over HDMI-CEC.
    on_power_off: List[str] = field(default_factory=list)
    on_power_on: List[str] = field(default_factory=list)

    @property
    def channels_path(self) -> Path:
        return Path(self.channels_dir).expanduser()

    @property
    def state_path(self) -> Optional[Path]:
        return Path(self.state_dir).expanduser() if self.state_dir else None


def load_config(path: Optional[str]) -> Config:
    cfg = Config()
    if not path:
        return cfg
    with open(path) as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("%s: expected a JSON object" % path)
    known = {f.name for f in fields(Config)}
    unknown = set(data) - known
    if unknown:
        raise ValueError("%s: unknown settings: %s" % (path, ", ".join(sorted(unknown))))
    for key, value in data.items():
        if key == "keys":
            bad = set(value) - ACTIONS
            if bad:
                raise ValueError("%s: unknown key actions: %s" % (path, ", ".join(sorted(bad))))
            merged = dict(DEFAULT_KEYS)
            merged.update(value)
            value = merged
        setattr(cfg, key, value)
    if not (0 <= cfg.volume_min <= cfg.volume_default <= cfg.volume_max <= 100):
        raise ValueError("%s: need 0 <= volume_min <= volume_default <= volume_max <= 100" % path)
    return cfg
