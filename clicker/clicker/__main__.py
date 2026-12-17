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
from .config import load_config
from .mpv import Mpv, MpvError
from .player import KEY_MESSAGE, Player, build_input_conf, build_mpv_args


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
    if args.channels:
        cfg.channels_dir = args.channels
    if args.windowed:
        cfg.fullscreen = False
    if shutil.which(cfg.mpv_path) is None:
        log.error("mpv not found (%s). Install it, or set mpv_path in the config.", cfg.mpv_path)
        return 2

    channels = ChannelSet(cfg.channels_path, cfg.state_path)
    log.info("Channels folder: %s", channels.root.resolve())

    workdir = tempfile.mkdtemp(prefix="clicker-")
    input_conf = os.path.join(workdir, "input.conf")
    with open(input_conf, "w") as f:
        f.write(build_input_conf(cfg))

    events: Queue = Queue()
    mpv = Mpv(cfg.mpv_path, [], os.path.join(workdir, "mpv.sock"), events,
              terminal_input=cfg.terminal_input)
    player = Player(cfg, channels, mpv, events)
    mpv.args = build_mpv_args(cfg, input_conf, player.volume)

    def request_quit(*_):
        events.put({"event": "client-message", "args": [KEY_MESSAGE, "quit"]})
    signal.signal(signal.SIGTERM, request_quit)
    signal.signal(signal.SIGINT, request_quit)

    try:
        mpv.start()
        player.run()
    except MpvError as e:
        log.error("%s", e)
        return 1
    finally:
        mpv.stop()
        shutil.rmtree(workdir, ignore_errors=True)
    # A non-zero exit when mpv died on its own lets systemd restart us.
    return 0 if player.quit_requested else 1


if __name__ == "__main__":
    sys.exit(main())
