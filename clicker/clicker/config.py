"""Settings, loaded from an optional JSON file over built-in defaults."""

import json
import logging
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Dict, List, Optional

from .channels import read_json, write_json_atomic

log = logging.getLogger(__name__)

# mpv key names -> actions, for a keyboard (testing) or a USB IR receiver
# that pretends to be one.
DEFAULT_KEYS: Dict[str, List[str]] = {
    "channel_up": ["UP", "PGUP"],
    "channel_down": ["DOWN", "PGDWN"],
    "volume_up": ["RIGHT", "+", "="],
    "volume_down": ["LEFT", "-"],
    "power": ["p", "POWER"],
    # The settings menu. Inside it, up/down choose, left/right change a
    # value, Enter picks and Esc goes back.
    "menu": ["c", "C", "MENU"],
    "select": ["ENTER", "KP_ENTER"],
    "back": ["ESC", "BS"],
    "quit": ["Ctrl+q"],  # for development; leave it off the real remote
}

ACTIONS = set(DEFAULT_KEYS)
# Actions a remote's IR codes can trigger. "tv_power" is the TV's own power
# button, seen by our receiver too: it tells the player the TV may have
# switched on or off.
IR_ACTIONS = (ACTIONS - {"quit"}) | {"tv_power"}
TV_POWER_MODES = ("off", "auto", "cec", "ir")

# EBU R128 loudness normalisation: every programme comes out at about the same
# loudness, with peaks held below clipping. It looks ahead a few seconds, so
# even the first moment after a channel change is at the right level.
DEFAULT_AUDIO_FILTER = "loudnorm=I=-20:TP=-2:LRA=7,aresample=48000"


@dataclass
class Config:
    channels_dir: str = "channels"
    # More channels folders, played together with channels_dir: the same
    # channel number in several folders is one channel. Folders that aren't
    # there (a USB drive that's unplugged) are skipped.
    extra_channels_dirs: List[str] = field(default_factory=list)
    # Where the settings menu looks for other channels folders. On the Pi,
    # USB drives are mounted under /run/media/system.
    media_search_dirs: List[str] = field(
        default_factory=lambda: ["/run/media", "/media", "/mnt", "/srv"])
    # Where per-channel state goes. Unset: a .state.json inside each channel
    # folder. Set it to keep state out of the media folders entirely.
    state_dir: Optional[str] = None

    mpv_path: str = "mpv"
    mpv_args: List[str] = field(default_factory=list)
    fullscreen: bool = True
    normalize_audio: bool = True
    audio_filter: str = DEFAULT_AUDIO_FILTER
    # Let mpv read keys from the console it was started on. Needed on the Pi,
    # where there's no window to take keyboard focus.
    terminal_input: bool = False

    # An eighth of a second of static (and a "tsschk!") on each channel change,
    # played the instant the button is pressed while the channel opens behind
    # it. Needs ffmpeg to make the clip at startup.
    channel_static: bool = True
    static_sound: bool = True
    ffmpeg_path: str = "ffmpeg"
    # Without static: channel presses are gathered for this long before
    # actually switching, so mashing the button doesn't thrash through channels.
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

    # IR receiver on GPIO (Linux only). The kernel decodes the remote and
    # reports a scancode per button; map scancodes to actions here. Codes not
    # listed are ignored, so the TV's own volume and mute buttons do nothing.
    # Find codes with: python3 -m clicker.learn
    ir_device_name: str = "gpio_ir_recv"
    ir_codes: Dict[str, List[str]] = field(default_factory=dict)
    # A held button repeats its code; repeats closer together than this count
    # as one press.
    ir_repeat_gap_seconds: float = 0.35

    # Follow the TV's own power state, pausing while it's off:
    #   off  - don't (Mac testing, or no way to tell)
    #   cec  - ask the TV over HDMI-CEC
    #   ir   - toggle on the TV's power code (see ir_codes "tv_power")
    #   auto - CEC once the TV has answered, the IR toggle until then
    tv_power: str = "off"
    cec_device: str = "/dev/cec0"
    # Each check is one short CEC message, so check often: the TV going off or
    # on is noticed within a few seconds.
    cec_poll_seconds: float = 3.0
    # When the TV comes on, ask it to switch to our HDMI input.
    cec_switch_input: bool = True

    # Commands run on power off / on, e.g. to put the TV to sleep over HDMI-CEC.
    on_power_off: List[str] = field(default_factory=list)
    on_power_on: List[str] = field(default_factory=list)

    @property
    def channels_path(self) -> Path:
        return Path(self.channels_dir).expanduser()

    @property
    def channels_paths(self) -> List[Path]:
        """channels_dir first, then the extra folders, without repeats."""
        out: List[Path] = []
        for d in [self.channels_dir] + list(self.extra_channels_dirs):
            p = Path(d).expanduser()
            if p not in out:
                out.append(p)
        return out

    @property
    def state_path(self) -> Optional[Path]:
        return Path(self.state_dir).expanduser() if self.state_dir else None

    def ir_code_map(self) -> Dict[int, str]:
        """Scancode -> action."""
        out = {}
        for action, codes in self.ir_codes.items():
            for code in codes:
                out[parse_code(code)] = action
        return out


# Settings changed from the TV's menu. They're saved separately from the
# config file (which the player can't write on the Pi) and win over it.
SETTINGS_TYPES = {"channels_dir": str, "extra_channels_dirs": list, "normalize_audio": bool}


def settings_path(cfg: Config) -> Path:
    if cfg.state_path is not None:
        return cfg.state_path / "settings.json"
    return Path("~/.config/clicker/settings.json").expanduser()


def apply_settings(cfg: Config, path: Path) -> Dict[str, object]:
    """Apply saved menu settings to cfg; returns those applied."""
    data = read_json(path) or {}
    applied = {}
    for key, typ in SETTINGS_TYPES.items():
        if key not in data:
            continue
        ok = isinstance(data[key], typ)
        if ok and typ is list:
            ok = all(isinstance(v, str) for v in data[key])
        if ok:
            setattr(cfg, key, data[key])
            applied[key] = data[key]
        else:
            log.warning("Ignoring bad %s in %s", key, path)
    return applied


def save_setting(path: Path, key: str, value) -> None:
    if key not in SETTINGS_TYPES:
        raise KeyError(key)
    data = read_json(path) or {}
    data[key] = value
    write_json_atomic(path, data)


def parse_code(code) -> int:
    """Accept 0x1a2b, "0x1a2b" or "6699"."""
    if isinstance(code, bool):
        raise ValueError("bad IR code %r" % (code,))
    if isinstance(code, int):
        return code
    return int(str(code).strip(), 0)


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
    if not (isinstance(cfg.extra_channels_dirs, list)
            and all(isinstance(d, str) for d in cfg.extra_channels_dirs)):
        raise ValueError("%s: extra_channels_dirs must be a list of folders" % path)
    if not (0 <= cfg.volume_min <= cfg.volume_default <= cfg.volume_max <= 100):
        raise ValueError("%s: need 0 <= volume_min <= volume_default <= volume_max <= 100" % path)
    bad = set(cfg.ir_codes) - IR_ACTIONS
    if bad:
        raise ValueError("%s: unknown ir_codes actions: %s" % (path, ", ".join(sorted(bad))))
    seen: Dict[int, str] = {}
    for action, codes in cfg.ir_codes.items():
        for code in codes:
            try:
                n = parse_code(code)
            except ValueError:
                raise ValueError("%s: bad IR code %r for %s" % (path, code, action))
            if n in seen and seen[n] != action:
                raise ValueError("%s: IR code %r is used for both %s and %s"
                                 % (path, code, seen[n], action))
            seen[n] = action
    if cfg.tv_power not in TV_POWER_MODES:
        raise ValueError("%s: tv_power must be one of %s" % (path, ", ".join(TV_POWER_MODES)))
    return cfg
