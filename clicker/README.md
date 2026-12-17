# clicker

*(Working name — likely to change.)*

A dead-simple television for someone living with dementia: a small Linux box,
a familiar remote with about five buttons, and a set of numbered "channels"
that behave like the TV she grew up with. Press a button, something good is on.

## Try it on a Mac

Needs Python 3.9+, mpv and ffmpeg (`brew install mpv ffmpeg`). No Python
packages are required.

```bash
tools/make-test-channels.sh            # numbered test clips in ./channels
python3 -m clicker --windowed          # or drop --windowed for fullscreen
```

| Key | Remote button |
|---|---|
| ↑ / Page Up | Channel up |
| ↓ / Page Down | Channel down |
| → / `+` | Volume up |
| ← / `-` | Volume down |
| `p` | Power (any key turns it back on) |
| Ctrl+Q | Quit (development only) |

Settings live in a JSON file passed with `--config`; see
[config.example.json](config.example.json) and `clicker/config.py` for every
option and its default.

Tests: `python3 -m unittest discover -s tests -t .` (the integration test runs
real mpv headless and is skipped if mpv isn't installed).

## Set up the Raspberry Pi

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In its
   settings, set the hostname (e.g. `clicker`), a user, your SSH public key,
   Wi-Fi, and the time zone.
2. Plug the TV into the HDMI port **next to the power socket** (HDMI0) and boot.
3. From this repo on the Mac:

   ```bash
   tools/deploy.sh pi@clicker.local --reboot
   ```

   This copies the code over and runs [tools/setup-pi.sh](tools/setup-pi.sh),
   which installs mpv/ffmpeg, creates a `clicker` service user, installs the
   player to `/opt/clicker`, and starts it on the console at boot.
4. Copy channels over (`-rt` without `-p` lets the files take the Pi's
   normal permissions, so the player can read them):

   ```bash
   rsync -rtv --progress channels/ pi@clicker.local:/srv/clicker/channels/
   ```

Re-run `tools/deploy.sh` after any code change; it's safe to repeat and only
asks for a reboot when boot settings change.

| On the Pi | |
|---|---|
| `/srv/clicker/channels/` | Channel folders (writable by your login user) |
| `/srv/clicker/state/` | Saved positions, last channel, volume |
| `/etc/clicker/config.json` | Settings; written once, never overwritten |
| `/opt/clicker/` | The installed player |
| `journalctl -u clicker -f` | Live log |
| `sudo systemctl restart clicker` | Restart after changing settings |

What the setup script changes for reliability:

- **Forces the HDMI mode** (`video=HDMI-A-1:1920x1080@60D` in `cmdline.txt`)
  so the player still has a screen if the TV was off at boot. Original saved
  as `cmdline.txt.clicker-orig`.
- Hides the boot text, cursor and rainbow splash; the console never blanks.
- Restarts the player 3 s after any crash, forever.
- Turns off Wi-Fi power saving, caps the journal at 50 MB, and installs
  security updates nightly at 3:30 (never reboots on its own).
- `--overlay` makes the system read-only to survive pulled plugs. It only works
  once `/srv/clicker` is on its own drive or partition (a USB SSD mounted
  there via `/etc/fstab`), otherwise channels and state would be lost on reboot.

On the Pi, state is kept in `/srv/clicker/state` rather than inside each
channel folder, so the player never needs write access to the media.

## Code layout

| File | What it does |
|---|---|
| `clicker/channels.py` | Finds channels, lists their files, loads/saves state atomically |
| `clicker/player.py` | Channel switching, resume, end-of-file advance, standby, volume, power |
| `clicker/mpv.py` | Starts mpv and talks to it over its JSON IPC socket |
| `clicker/config.py` | Settings and defaults |
| `tools/make-test-channels.sh` | Generates labelled test clips |

## Goals

- **Nothing to learn.** Channel Up / Down, Volume Up / Down, Power. No menus,
  no apps, no sign-ins, no error dialogs, ever.
- **Stateful channels.** Each channel remembers where it was. Flip away and
  back, and the show picks up where it left off.
- **Hands-off for her, remote-manageable for us.** Content updates, fixes and
  monitoring happen over the network without a visit.
- **Dignified.** Nothing on screen labels the device or its purpose; the
  overlay shows only channel numbers / names.

## Design

### Channels

```
channels/                 # configurable path
  1/
    channel.json          # optional: name, type, options
    episode01.mkv
    episode02.mkv
    .state.json           # {file, position} — written by the player
  2/
    ...
```

- Each numbered subdirectory is a channel. Files play in sorted order and loop.
- **Pause-and-resume model:** a channel freezes when you leave it and resumes
  from the saved position when you return.
- State is written atomically (temp file + rename) every ~10 s and on every
  channel change. Missing or corrupt state → start the channel from the top.
  If the saved file was deleted, the channel continues with the next one.
- Returning to a channel backs up 3 s so the thread is easy to pick up again.
- Set `state_dir` to keep all state outside the channel folders (useful if
  channels point into a media library that should never be written to).
- Last channel and volume are remembered across restarts (`.clicker.json`).
- Channel numbers can have gaps; Up/Down skip to the next one that exists and wrap.
- The directory is rescanned on each switch so new files appear without a restart.
- Any button wakes the TV from "off" — there's no wrong button to press.
- On switch, show a large channel number/name overlay for 2–3 s.
- Empty or broken channel → calm "please stand by" card, never a black screen.

### News channel

- Nightly cron job (~9 pm, retry in the morning) downloads the latest local
  6 o'clock newscast with `yt-dlp` into a staging folder, normalizes it, then
  moves it into the channel folder.
- Old newscasts are deleted only after a new one arrives — the channel is
  never empty.
- When a new newscast arrives, that channel's state resets to the start.
- Weekly `yt-dlp` self-update; notify (email / ntfy) after repeated failures.
- Candidate sources: CTV Atlantic, Global New Brunswick, CBC New Brunswick —
  each must be verified to work with `yt-dlp` before relying on it.
- Over-the-air (antenna + HDHomeRun) was considered and set aside: reception
  at the install location (a valley, far from the transmitters) is uncertain.

### Playback

- **mpv**, controlled from Python over its JSON IPC socket. Draws directly to
  the display (`--vo=gpu --gpu-context=drm --hwdec=auto`) — no desktop.
- Loudness evened out (`dynaudnorm`) and a hard volume ceiling.
- Key presses debounced so mashing Channel Up doesn't race through channels.

### Content prep (optional, offline)

An ffmpeg/ffprobe script that converts source files into prepared copies:
uniform codec/resolution the box decodes easily, two-pass `loudnorm`, and
durations recorded. Originals are never modified.

### Remote & TV control

- **FLIRC USB** IR receiver: shows up as a keyboard, learns any remote
  (e.g. a big-button senior remote). The app just reads keypresses.
- **HDMI-CEC** (`cec-client`) turns the TV on/off from the Power button; the
  box itself stays on.

## Hardware

| Part | Notes |
|---|---|
| Raspberry Pi 5, 2 GB | Pi 4 2 GB also fine, especially with prepped H.264 |
| Official 27 W USB-C PSU | Under-voltage is the #1 cause of "random" instability |
| Active Cooler or fan case | Prevents thermal throttling / stutter |
| USB SSD or NVMe (128–256 GB) | Holds OS + channels; avoid relying on an SD card |
| Micro-HDMI → HDMI cable | |
| FLIRC USB + simple remote | |
| RTC battery (optional) | Correct clock even if internet is down at boot |

## System setup (planned)

- Raspberry Pi OS Lite, no desktop.
- systemd service: boot straight into the player, restart on crash.
- Read-only root (overlayfs) with a separate writable data partition for
  channels and state, to survive being unplugged.
- Tailscale + SSH for remote access; Syncthing or rsync for content.

## Roadmap

1. ~~Core player: channels, state, key handling — runnable on macOS with arrow
   keys standing in for the remote.~~ Done.
2. News downloader (after confirming which sources work).
3. Pi provisioning: service, read-only root, remote access, CEC.
