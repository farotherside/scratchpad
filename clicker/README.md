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
| Enter | Show the channel number |
| `c` | Settings menu (see below) |
| Ctrl+Q | Quit (development only; off on the Pi) |

The same keys work on the Pi with a USB keyboard plugged in.

### Settings menu

Press `c` to open the menu over a paused picture. ↑ ↓ choose, ← → change a
value, Enter picks, Esc goes back, and `c` again closes it. From the menu you
can:

- **Choose the channels folders.** It lists the folders in use (ticked) and
  every other folder it finds that holds numbered channel folders, under
  `/run/media` (USB drives on the Pi), `/media`, `/mnt` and `/srv`, or you can
  browse to one. Pick another folder to **add its channels** to the ones
  already playing, or to **play only from it**; pick a ticked folder to stop
  playing from it. Each main folder keeps its own places, so swapping between
  a USB drive and the SD card doesn't lose either.
- **Look for new channels** after copying some in.
- **Start this channel, or every channel, over** from its first episode.
- **Turn volume levelling** on or off.
- **See this box's network address**, name, free space and version.
- **Restart the player.**

Changes are saved in `settings.json` in the state folder (on the Pi,
`/srv/clicker/state/settings.json`) and win over the config file. If none of
the chosen folders is there at startup, say a USB drive that's been unplugged,
the player falls back to the config file's folder. A missing folder among
others is just skipped until it's back.

The menu is meant for whoever looks after the box. The IR remote can't open
it unless one of its buttons is mapped to `menu` in `ir_codes`.

Settings live in a JSON file passed with `--config`; see
[config.example.json](config.example.json) and `clicker/config.py` for every
option and its default.

Tests: `python3 -m unittest discover -s tests -t .` (the integration test runs
real mpv headless and is skipped if mpv isn't installed).

## Set up the Raspberry Pi

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In its
   settings, set the hostname (e.g. `clicker`), a user, your SSH public key,
   Wi-Fi, and the time zone.
2. Wire the IR receiver (see [IR receiver wiring](#ir-receiver-wiring)), plug
   the TV into the HDMI port **next to the power socket** (HDMI0), and boot.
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
5. Teach the Pi the remote (see [The remote](#the-remote)).

Re-run `tools/deploy.sh` after any code change; it's safe to repeat and only
asks for a reboot when boot settings change.

### IR receiver wiring

A three-pin IR receiver module (VS1838B, TSOP382xx and similar):

| Receiver pin | Pi physical pin |
|---|---|
| VCC | **Pin 1 (3.3 V)** |
| GND | Pin 9 (any ground) |
| OUT / signal | **Pin 11 (GPIO17)** |

**Power it from 3.3 V, not 5 V.** The signal pin idles at the supply voltage,
and the Pi's GPIO pins are not 5 V tolerant. These receivers run fine on 3.3 V.
Pin order differs between modules, so go by the labels on the board.

The setup script adds `dtoverlay=gpio-ir,gpio_pin=17,rc-map-name=rc-empty` to
`config.txt` (another pin: `--ir-gpio N`; none: `--no-ir`). The kernel then
decodes the remote and the player reads the raw button codes.

### The remote

The plan: a programmable remote sends the **TV's own** codes for power, volume
and mute (cloned from the old TV remote), so the TV handles those itself, and
sends **other** codes for channel up/down, which only the Pi acts on.

- **Channel buttons must not use codes the TV responds to**, or the TV will
  change its own channel or input too. Clone them from a spare remote for a
  different device (an old DVD or VCR remote), and check the TV ignores them.
- Find the codes: on the Pi, run the learn tool and press each button.

  ```bash
  cd /opt/clicker && sudo python3 -m clicker.learn
  ```

- Put them in `/etc/clicker/config.json`, then `sudo systemctl restart clicker`:

  ```json
  "ir_codes": {
    "channel_up":   ["0x1d10"],
    "channel_down": ["0x1d11"],
    "tv_power":     ["0x40"]
  }
  ```

  `tv_power` is the TV's power code (the Pi sees it too). Any code not listed,
  like the TV's volume and mute, is ignored. A held button counts as one press.

### Following the TV's power

Because the TV is switched off with its own power button, the Pi has to notice
by itself, or it would play all night to a dark screen and every channel would
move on by hours. With `"tv_power": "auto"` (the Pi default):

- The Pi asks the TV over **HDMI-CEC** whether it's on, every 3 s and a few
  times in quick succession after seeing the TV's power code, so it notices
  within a few seconds. TV off: pause and
  save. TV on: resume, and ask the TV to switch to the Pi's input.
- If the TV never answers over CEC (turned off in its menus, often called
  Anynet+, Bravia Sync or SimpLink), the TV's power code **toggles** pause
  instead.
- Either way, **any channel press resumes playback**, so nothing can get stuck.

### Sound

Every programme is normalised to the same loudness (EBU R128 `loudnorm`,
−20 LUFS, peaks held under −2 dBTP), so nothing comes on suddenly loud or too
quiet. It looks a few seconds ahead, so even the first moment after a channel
change is at the right level. On the Pi the player's own volume is fixed at
100%; volume is the TV's job. Change the target with `audio_filter`.

The static between channels skips volume levelling. It's made a little below
the programmes' level instead, so it's noticeable without being a jolt.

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
| `clicker/remote.py` | Reads IR button codes from the GPIO receiver |
| `clicker/tv.py` | Asks the TV whether it's on, over HDMI-CEC |
| `clicker/learn.py` | Prints remote button codes, for the config |
| `clicker/config.py` | Settings and defaults |
| `tools/make-test-channels.sh` | Generates labelled test clips |

## Goals

- **Nothing to learn.** Power, Volume Up / Down, Mute (handled by the TV) and
  Channel Up / Down (handled by the Pi). No menus, no apps, no sign-ins, no
  error dialogs, ever.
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

- Each numbered subdirectory is a channel: `3`, or `Channel 3 - Westerns`
  (shown as "3  Westerns"). Files play in sorted order and loop.
- A channel can hold shows in folders, `Show/Season 2/S02E05 - Title.mkv`.
  Episodes play show by show, in season and episode order. A stray second
  copy of an episode is skipped.
- **Several channels folders** (`extra_channels_dirs`, or from the menu) play
  together. The same number in two folders is one channel with both folders'
  episodes, so a show can continue on a second USB drive. Places are kept
  with the first (main) folder.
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
- Pauses while the TV is off and resumes when it's back on (see
  [Following the TV's power](#following-the-tvs-power)).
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
- Loudness normalised with `loudnorm` (see [Sound](#sound)).
- **Channel changes** play an eighth of a second of static with a "tsschk!" the
  moment the button is pressed, while mpv opens the next channel behind it
  (the static goes first in mpv's playlist, with `--prefetch-playlist`). On a
  Pi 5 the static appears about 0.1 s after the press and the new channel
  about 0.4 s after it. Before this change it took about 1.3 s: 0.6 s of
  waiting for more presses, and up to 0.7 s seeking to the exact frame.
  Resuming now seeks to the keyframe before the saved spot (`--hr-seek=no`),
  which is fine since it backs up 3 s anyway. The clip is made with ffmpeg at
  startup (`clicker/static.py`). `"channel_static": false` turns it off and
  brings back the wait; `"static_sound": false` keeps the picture but drops
  the sound.

### Content prep (optional, offline)

An ffmpeg/ffprobe script that converts source files into prepared copies:
uniform codec/resolution the box decodes easily, two-pass `loudnorm`, and
durations recorded. Originals are never modified.

### Remote & TV control

- **GPIO IR receiver** decoded by the kernel (`gpio-ir`); the player maps raw
  button codes to actions. A USB receiver that acts as a keyboard (e.g. FLIRC)
  also works, through the `keys` bindings.
- The TV's own power, volume and mute codes go straight to the TV.
- **HDMI-CEC** (`cec-ctl`) tells the Pi whether the TV is on; the box itself
  stays on.

## Hardware

| Part | Notes |
|---|---|
| Raspberry Pi 5, 2 GB | Pi 4 2 GB also fine, especially with prepped H.264 |
| Official 27 W USB-C PSU | Under-voltage is the #1 cause of "random" instability |
| Active Cooler or fan case | Prevents thermal throttling / stutter |
| USB SSD or NVMe (128–256 GB) | Holds OS + channels; avoid relying on an SD card |
| Micro-HDMI → HDMI cable | |
| 3-pin IR receiver (VS1838B / TSOP382xx) | On GPIO17, powered from 3.3 V |
| Programmable (learning) remote | TV codes for power/volume/mute, other codes for channels |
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
3. ~~Pi provisioning: service, read-only root, CEC, GPIO IR remote.~~ Written;
   not yet run on hardware. Remote access (Tailscale) still to do.
