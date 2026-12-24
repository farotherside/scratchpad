"""Entry point: python3 -m clicker [--config FILE] [--channels DIR] [--windowed]"""

import argparse
import logging
import os
import shutil
import signal
import sys
import tempfile
from queue import Queue

from .channels import ChannelSet
from .config import apply_settings, load_config, settings_path
from .mpv import Mpv, MpvError
from .player import KEY_MESSAGE, Player, build_input_conf, build_mpv_args
from .remote import IrRemote
from .static import make_static
from .tv import TvMonitor


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="clicker", description="A simple channel-flipping TV.")
    ap.add_argument("--config", help="JSON settings file")
    ap.add_argument("--channels", help="channels folder (overrides the config file)")
    ap.add_argument("--windowed", action="store_true", help="run in a window, not fullscreen")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("clicker")

    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as e:
        log.error("Bad config: %s", e)
        return 2
    default_channels_dir = cfg.channels_dir
    settings = settings_path(cfg)
    applied = apply_settings(cfg, settings)
    if applied:
        log.info("Settings from the menu (%s): %s", settings,
                 ", ".join("%s=%r" % kv for kv in sorted(applied.items())))
    if (not any(p.is_dir() for p in cfg.channels_paths)
            and cfg.channels_dir != default_channels_dir):
        # e.g. the USB drive it was set to isn't plugged in, and no other
        # channels folder is there either.
        log.warning("Channels folders %s aren't there; using %s",
                    ", ".join(str(p) for p in cfg.channels_paths), default_channels_dir)
        cfg.channels_dir = default_channels_dir
        cfg.extra_channels_dirs = []
    if args.channels:
        cfg.channels_dir = args.channels
        cfg.extra_channels_dirs = []
    if args.windowed:
        cfg.fullscreen = False
    if shutil.which(cfg.mpv_path) is None:
        log.error("mpv not found (%s). Install it, or set mpv_path in the config.", cfg.mpv_path)
        return 2

    channels = ChannelSet(cfg.channels_paths, cfg.state_path)
    try:
        channels.adopt_legacy_state()
    except OSError as e:
        log.warning("Could not move old state files: %s", e)
    for i, root in enumerate(channels.roots):
        log.info("Channels folder%s: %s", "" if i == 0 else " (also)", root)

    workdir = tempfile.mkdtemp(prefix="clicker-")
    input_conf = os.path.join(workdir, "input.conf")
    with open(input_conf, "w") as f:
        f.write(build_input_conf(cfg))

    static_path = None
    if cfg.channel_static:
        candidate = os.path.join(workdir, "static.mkv")
        if make_static(candidate, cfg.ffmpeg_path, cfg.static_sound):
            static_path = candidate

    events: Queue = Queue()
    mpv = Mpv(cfg.mpv_path, [], os.path.join(workdir, "mpv.sock"), events,
              terminal_input=cfg.terminal_input)

    tv = None
    if cfg.tv_power in ("auto", "cec"):
        if shutil.which("cec-ctl"):
            tv = TvMonitor(cfg.cec_device, events, cfg.cec_poll_seconds)
        else:
            log.warning("cec-ctl not found: can't ask the TV whether it's on")

    remote = None
    if cfg.ir_codes:
        if sys.platform.startswith("linux"):
            remote = IrRemote(cfg.ir_device_name, cfg.ir_code_map(), events,
                              cfg.ir_repeat_gap_seconds, KEY_MESSAGE)
        else:
            log.warning("ir_codes are set, but IR receivers are only read on Linux")

    player = Player(cfg, channels, mpv, events, tv=tv, settings_path=settings,
                    default_channels_dir=default_channels_dir, static_path=static_path)
    mpv.args = build_mpv_args(cfg, input_conf, player.volume)

    def request_quit(*_):
        events.put({"event": "client-message", "args": [KEY_MESSAGE, "quit"]})
    signal.signal(signal.SIGTERM, request_quit)
    signal.signal(signal.SIGINT, request_quit)

    try:
        mpv.start()
        if remote is not None:
            remote.start()
        if tv is not None:
            tv.start()
        player.run()
    except MpvError as e:
        log.error("%s", e)
        return 1
    finally:
        for helper in (remote, tv):
            if helper is not None:
                helper.stop()
        mpv.stop()
        shutil.rmtree(workdir, ignore_errors=True)
    # A non-zero exit when mpv died on its own lets systemd restart us.
    return 0 if player.quit_requested else 1


if __name__ == "__main__":
    sys.exit(main())
