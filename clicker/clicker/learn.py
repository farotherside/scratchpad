"""Print the code of each remote button you press, to put in the config.

    python3 -m clicker.learn [--device gpio_ir_recv]

Press each button a few times; holding a button prints it once. Ctrl+C to stop.
Can run while the player is running.
"""

import argparse
import json
import os
import sys

from .config import Config
from .remote import RepeatFilter, find_device, read_scancodes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="clicker.learn",
                                 description="Show the IR code of each remote button pressed.")
    ap.add_argument("--device", default=Config.ir_device_name,
                    help="input device name to look for (default: %(default)s)")
    args = ap.parse_args(argv)

    if not sys.platform.startswith("linux"):
        print("The IR receiver is only readable on Linux (the Pi).", file=sys.stderr)
        return 2
    path = find_device(args.device)
    if path is None:
        print("No input device named %r. Is the gpio-ir overlay in config.txt, and "
              "has the Pi been rebooted since?" % args.device, file=sys.stderr)
        return 1
    try:
        fd = os.open(path, os.O_RDONLY)
    except PermissionError:
        print("No permission to read %s: run with sudo, or add yourself to the "
              "'input' group." % path, file=sys.stderr)
        return 1

    print("Listening on %s. Press remote buttons; Ctrl+C when done.\n" % path)
    print("If nothing appears, the remote's protocol may be switched off:\n"
          "  sudo ir-keytable -c -p all\n")
    seen = []
    repeat = RepeatFilter(Config.ir_repeat_gap_seconds)
    try:
        for when, code in read_scancodes(fd):
            if not repeat.is_new_press(code, when):
                continue
            hexcode = "0x%x" % code
            new = hexcode not in seen
            if new:
                seen.append(hexcode)
            print("  %-12s%s" % (hexcode, "  (new)" if new else ""))
    except KeyboardInterrupt:
        pass
    finally:
        os.close(fd)

    if seen:
        print("\nCodes seen, in order: %s" % ", ".join(seen))
        print("Put the ones you want in /etc/clicker/config.json, for example:\n")
        example = {"ir_codes": {"channel_up": [seen[0]],
                                "channel_down": [seen[1] if len(seen) > 1 else "0x..."],
                                "tv_power": ["0x..."]}}
        print(json.dumps(example, indent=2))
        print("\nthen: sudo systemctl restart clicker")
    return 0


if __name__ == "__main__":
    sys.exit(main())
