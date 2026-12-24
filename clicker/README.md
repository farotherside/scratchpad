# clicker

*(Working name — likely to change.)*

A dead-simple television for someone living with dementia: a small Linux box,
a familiar remote with about five buttons, and a set of numbered "channels"
that behave like the TV she grew up with. Press a button, something good is on.

Each channel is a folder of videos. Flip away from a channel and it waits;
flip back and the show picks up where it left off. There are no menus, apps,
sign-ins or error messages on screen. It's just channels, and a short burst of
static between them.

It runs on a Raspberry Pi 5 plugged into the TV's HDMI port, with an IR
receiver for the remote. It can also run on a Mac for development, with the
keyboard standing in for the remote.

**Status:** in daily use on a Raspberry Pi 5 (2 GB) with an LG TV. Channels
come from a USB stick, and a programmable remote drives it.

## Contents

- [Goals](#goals)
- [Try it on a Mac](#try-it-on-a-mac)
- [Keys](#keys)
- [Channels](#channels)
- [Settings menu](#settings-menu)
- [Set up the Raspberry Pi](#set-up-the-raspberry-pi)
- [The remote](#the-remote)
- [Following the TV's power](#following-the-tvs-power)
- [Sound](#sound)
- [Configuration reference](#configuration-reference)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [How it works](#how-it-works)
- [Known issues](#known-issues)
- [Roadmap](#roadmap)
- [License](#license)

## Goals

- **Nothing to learn.** Power, Volume Up / Down and Mute are handled by the
  TV. Channel Up / Down are handled by the Pi. No menus, no apps, no
  sign-ins, and no error dialogs, ever.
- **Stateful channels.** Each channel remembers where it was. Flip away and
  back, and the show picks up where it left off.
- **Hands-off for her, manageable for whoever looks after it.** Content
  updates, fixes and monitoring happen over the network or with a USB stick,
  without touching her remote.
- **Dignified.** Nothing on screen labels the device or its purpose. The
  overlay shows only channel numbers and names.

## Try it on a Mac

Needs Python 3.9+, mpv and ffmpeg (`brew install mpv ffmpeg`). No Python
packages are required.

```bash
tools/make-test-channels.sh            # numbered test clips in ./channels
python3 -m clicker --windowed          # or drop --windowed for fullscreen
```

Command-line options:

| Option | |
|---|---|
| `--config FILE` | JSON settings file (see [Configuration reference](#configuration-reference)) |
| `--channels DIR` | Channels folder, overriding the config file and the menu |
| `--windowed` | Run in a window instead of fullscreen |
| `-v`, `--verbose` | Debug logging |

`tools/make-test-channels.sh [DIR] [CHANNELS] [CLIPS_PER_CHANNEL] [SECONDS]`
makes silent clips with the channel number and a running clock burned in. That
makes it easy to see that each channel resumes where it left off.

## Keys

| Key | Remote button |
|---|---|
| ↑ / Page Up | Channel up |
| ↓ / Page Down | Channel down |
| → / `+` | Volume up (no effect on the Pi, where volume is the TV's job) |
| ← / `-` | Volume down (likewise) |
| `p` | Power: blank the screen and pause. Any key turns it back on |
| Enter | Show the channel number and name |
| `c` | Settings menu (see [Settings menu](#settings-menu)) |
| Ctrl+Q | Quit (development only; turned off on the Pi) |

The same keys work on the Pi with a USB keyboard plugged in. To change them,
see `keys` in the [Configuration reference](#configuration-reference).

## Channels

A channels folder holds one folder per channel:

```
channels/
  1/
    episode01.mkv
    episode02.mkv
  Channel 2 - Westerns/
    channel.json                      # optional: {"name": "Cowboys"}
    film.mp4
  Channel 8 - MASH/
    M.A.S.H/
      Season 1/
        S01E01 - Pilot.mkv
        S01E02 - To Market, to Market.mkv
      Season 2/
        S02E01 - Divided We Stand.mkv
```

- **A channel is any folder named with a number:** `3`, `03`, `Channel 3`, or
  `Channel 3 - Westerns`. The part after the dash is the name shown on screen
  ("3  Westerns"). A `name` in an optional `channel.json` wins over it.
  Numbers can have gaps; Up/Down skip to the next one that exists, and wrap.
- **Files play in order and loop.** Plain files play in natural sort order
  (`2` before `10`). A channel can also hold shows in folders, like
  `Show/Season 2/S02E05 - Title.mkv`, up to four levels deep. Then episodes
  play show by show, in season and episode order. The season comes from the
  `Season N` folder, and the episode from the `SxxEyy` code in the name.
- **Stray copies are skipped.** If the same file name appears twice in one
  show, the copy in the season folder its code names is kept.
- **Ignored:** hidden files (`.DS_Store`, `._…`), and anything that isn't a
  video. Video means `.mkv .mp4 .m4v .mov .avi .webm .mpg .mpeg .ts .m2ts
  .wmv .flv .ogv`.
- **New files appear without a restart.** A channel is re-read each time it's
  tuned to, and at the end of each episode.

### Several channels folders

The library can span more than one folder, say two USB sticks, or a stick and
the SD card. Add folders from the [Settings menu](#settings-menu) or with
`extra_channels_dirs` in the config file.

- **The same number in two folders is one channel**, with both folders'
  episodes in the usual order. So a show can continue on a second stick.
- **Different numbers simply add channels.**
- **The same file in both folders** (same path inside the channel) plays once,
  from the first folder.
- **A folder that isn't there**, such as an unplugged stick, is skipped until
  it's back. Only if *none* of the folders is there does the player fall back
  to the config file's `channels_dir`.

### Where each channel was (state)

- **A channel freezes when you leave it**, and resumes from where it was when
  you come back, backed up 3 s so the thread is easy to pick up.
- **Saved places** are written every 10 s and on every channel change.
  Writes are atomic (temp file + rename), so a pulled plug can't leave a
  half-written file. Missing or corrupt state starts the channel from the top.
  If the saved file was deleted, the channel goes on with the one after it.
- **The last channel** is remembered across restarts, and so is the volume.
- **With `state_dir` set** (as on the Pi), nothing is ever written to the
  media folders:

  ```
  state_dir/
    settings.json                     # choices made in the settings menu
    .clicker.json                     # last channel, volume
    run-media-system-MEDIA/           # one folder per main channels folder
      channel-2.json                  # {"file": "...", "position": 1234.5}
      channel-8.json
  ```

  Each main channels folder keeps its own places. Switching between a USB
  stick and the SD card loses neither. With several folders, places are kept
  with the first (main) one.
- **Without `state_dir`**, each channel's place goes in a `.state.json` inside
  its folder, and `.clicker.json` goes in the channels folder.

### When something can't play

An empty channel, or one where every file fails, shows a calm "Please stand
by" card instead of a black screen, and is retried every 30 s. A single file
that won't play is skipped.

## Settings menu

Press `c` to open the menu over a paused picture. ↑ ↓ choose, ← → change a
value, Enter picks, Esc goes back, and `c` again closes it. From the menu you
can:

- **Choose the channels folders.** The folders in use are ticked, then come
  other folders that hold numbered channel folders. Those are found under
  `/run/media` (USB drives on the Pi), `/media`, `/mnt` and `/srv`, or you
  can browse to one.
  - **Pick an unticked folder** to **add its channels** to the ones already
    playing (playback carries on without a break), or to **play only from
    it**.
  - **Pick a ticked folder** to **stop playing from it**.
- **Look for new channels** after copying some in.
- **Start this channel, or every channel, over** from its first episode.
  Both ask for confirmation, with "No" first.
- **Turn volume levelling** on or off.
- **About this box:** network address, name, each folder's free space, the
  number of channels, and the version.
- **Restart the player.**

Changes are saved in `settings.json` in the state folder (on the Pi,
`/srv/clicker/state/settings.json`). They win over the config file. Only the
channels folders and volume levelling are saved this way.

The menu is meant for whoever looks after the box. The IR remote can't open
it unless one of its buttons is mapped to `menu` in `ir_codes`.

## Set up the Raspberry Pi

### Hardware

| Part | Notes |
|---|---|
| Raspberry Pi 5, 2 GB | A Pi 4 (2 GB) also works, especially with H.264 files |
| Official 27 W USB-C power supply | Under-voltage is the #1 cause of "random" instability |
| Active Cooler or a fan case | Prevents thermal throttling and stutter |
| microSD card (32 GB+) | For the system. Channels can go on it too, or on a USB drive |
| USB stick or SSD | Optional: the channels library, plugged in and read-only |
| Micro-HDMI → HDMI cable | Into the HDMI port **next to the power socket** (HDMI0) |
| 3-pin IR receiver (VS1838B, TSOP382xx, …) | On GPIO17, powered from 3.3 V |
| Programmable (learning) remote | TV codes for power/volume/mute, other codes for channels |
| RTC battery (optional) | Keeps the clock right if the internet is down at boot |

### IR receiver wiring

Wire a three-pin IR receiver module (VS1838B, TSOP382xx and similar) to the
Pi like this:

| Receiver pin | Pi physical pin |
|---|---|
| VCC | **Pin 1 (3.3 V)** |
| GND | Pin 9 (any ground) |
| OUT / signal | **Pin 11 (GPIO17)** |

**Power it from 3.3 V, not 5 V.** The signal pin idles at the supply voltage,
and the Pi's GPIO pins are not 5 V tolerant. These receivers run fine on 3.3 V.
Pin order differs between modules, so go by the labels on the board.

### Install

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In its
   settings, set:
   - the hostname (e.g. `clicker`);
   - a user, and your SSH public key;
   - Wi-Fi;
   - the time zone.
2. Wire the IR receiver, plug the TV into HDMI0, and boot.
3. From a copy of this repository on your computer:

   ```bash
   tools/deploy.sh pi@clicker.local --reboot
   ```

   This copies the code to `~/clicker-src` on the Pi over SSH, then runs
   [tools/setup-pi.sh](tools/setup-pi.sh) there with `sudo`. Any options
   after the host are passed to the setup script. If your SSH key needs
   options, put them in `~/.ssh/config` under the host's name.
4. Add channels: see [Adding channels](#adding-channels).
5. Teach the Pi the remote: see [The remote](#the-remote).

Re-run `tools/deploy.sh` after any code change. It's safe to repeat, keeps
the existing config, and only asks for a reboot when boot settings change.

### Setup script options

```
sudo tools/setup-pi.sh [--resolution 1920x1080@60] [--hdmi HDMI-A-1]
                       [--ir-gpio 17 | --no-ir] [--overlay] [--reboot]
```

| Option | |
|---|---|
| `--resolution WxH@R` | Mode forced on the HDMI port, so there's a screen to draw on even if the TV was off at boot. Default `1920x1080@60`. Use the TV's own preferred mode; for example, a 1366×768 panel wants `1360x768@60`. Pass it on every deploy, or it goes back to the default. |
| `--hdmi PORT` | Port to force. Default `HDMI-A-1`, the one next to the power socket. |
| `--ir-gpio N` | GPIO (BCM number) of the IR receiver's signal pin. Default 17 (physical pin 11). |
| `--no-ir` | No GPIO IR receiver (e.g. a USB one that acts as a keyboard). |
| `--overlay` | Make the system read-only, to survive pulled plugs. Only allowed once `/srv/clicker` is its own drive or partition, otherwise channels and state would be lost on reboot. |
| `--reboot` | Reboot at the end if boot settings changed. |

### What the setup script does

The setup script:
- **Installs packages:** `mpv`, `ffmpeg`, `python3`, `v4l-utils` (for
  `cec-ctl`), `ir-keytable`, `fonts-dejavu-core` and `unattended-upgrades`.
- **Creates a `clicker` system user** and installs the player to
  `/opt/clicker`.
- **Writes `/etc/clicker/config.json` once.** It's never overwritten after
  that, so your remote codes and other changes survive later deploys.
- **Installs `clicker.service`**, which runs the player on the console
  (`tty1`) at boot, with no login, in place of the login prompt. It restarts
  the player 3 s after any crash, forever. Before starting, it announces the
  box to the TV over HDMI-CEC (as "clicker") and turns on every IR protocol.
- **Changes boot settings:**
  - forces the HDMI mode;
  - hides the boot text, cursor and rainbow splash;
  - never blanks the console;
  - adds `dtoverlay=gpio-ir,gpio_pin=17,rc-map-name=rc-empty` to
    `config.txt`.

  The original `cmdline.txt` is saved as `cmdline.txt.clicker-orig`.
- **Mounts USB drives automatically, read-only**, at
  `/run/media/system/<LABEL>`, both when plugged in and at boot. This uses a
  udev rule in `/etc/udev/rules.d/90-clicker-usb.rules`. The player can never
  change the library.
- **Keeps the box tidy:**
  - turns off Wi-Fi power saving;
  - caps the journal at 50 MB;
  - installs security updates nightly around 3:30 (it never reboots on its
    own).

### Files on the Pi

| Path | |
|---|---|
| `/srv/clicker/channels/` | Default channels folder (writable by your login user) |
| `/srv/clicker/state/` | Saved places, last channel, menu settings |
| `/run/media/system/<LABEL>/` | USB drives, read-only |
| `/etc/clicker/config.json` | Settings; written once, never overwritten |
| `/opt/clicker/` | The installed player |
| `journalctl -u clicker -f` | Live log |
| `sudo systemctl restart clicker` | Restart after changing the config |

### Adding channels

There are two ways to add channels:
- **On a USB drive.** Lay out the channels on a USB stick on another computer,
  and plug it into the Pi. Then press `c` on a USB keyboard and choose it under
  **Channels folder**. To change what's on the stick, unplug it and edit it on
  the other computer: it's mounted read-only on the Pi. When you plug it back
  in, choose **Look for new channels** (or just wait: each channel is re-read
  when it's tuned to).
- **Over the network**, into `/srv/clicker/channels`. Use `-rt` without `-p`,
  so the files take the Pi's normal permissions and the player can read them:

  ```bash
  rsync -rtv --progress channels/ pi@clicker.local:/srv/clicker/channels/
  ```

## The remote

The idea is that one programmable remote does everything:
- It sends the **TV's own** codes for power, volume and mute, cloned from the
  TV's remote, so the TV handles those itself.
- It sends **other** codes for Channel Up and Down, which only the Pi acts on.

**Channel buttons must not use codes the TV responds to**, or the TV will
change its own channel or input too. Clone them from a spare remote for a
different device, like an old DVD or VCR remote, and check that the TV ignores
them.

### Find the codes

On the Pi, run the learn tool and press each button a few times (Ctrl+C to
stop). It can run while the player is running:

```bash
cd /opt/clicker && sudo python3 -m clicker.learn
```

For more detail, including the protocol the kernel decoded, use
`sudo ir-keytable -s rc0 -t`.

### Map them

Put the codes in `/etc/clicker/config.json`, then run
`sudo systemctl restart clicker`:

```json
"ir_codes": {
  "channel_up":   ["0x5a4a0e"],
  "channel_down": ["0x5a4a14"],
  "tv_power":     []
}
```

- **Any of these actions can be mapped:** `channel_up`, `channel_down`,
  `volume_up`, `volume_down`, `power`, `menu`, `select`, `back`, and
  `tv_power`. `tv_power` is the TV's own power code, if the Pi's receiver can
  see it. It's only needed when the TV can't report its power over CEC.
- **Codes not listed are ignored**, so the TV's volume and mute buttons do
  nothing on the Pi. One code can't be mapped to two actions.
- **A held button counts as one press.** Repeats closer together than
  `ir_repeat_gap_seconds` are treated as holding the button. The default is
  0.35 s. Some remotes resend every 0.1 s while a button is held, and people
  press quickly, a quarter-second apart; for those, 0.2 s works better.

## Following the TV's power

Because the TV is switched off with its own power button, the Pi has to notice
by itself. Otherwise it would play all night to a dark screen, and every
channel would move on by hours. With `"tv_power": "auto"` (the Pi default):

- **The Pi asks the TV over HDMI-CEC whether it's on**, every 3 s. It waits up
  to 3 s for the answer, because a TV that's just waking up answers slowly.
  - **TV off:** the player saves its place and pauses.
  - **TV on:** it resumes, and asks the TV to switch to the Pi's input.

  Tested with an LG TV, it pauses about 5 s after the TV goes off. It plays
  again about 8 s after the TV's power button is pressed, before the TV has
  finished starting up.
- **If the TV never answers over CEC** (turned off in its menus, where it's
  often called Anynet+, Bravia Sync or SimpLink), the TV's power code
  **toggles** pause instead. That needs `tv_power` in `ir_codes`.
- **Either way, any channel press resumes playback**, so nothing can get
  stuck.

The TV keeps the HDMI connection up in standby, so CEC is the only reliable
way to tell it's off. `tv_power` can also be `cec` (CEC only), `ir` (the
power-code toggle only), or `off`.

## Sound

Every programme is normalised to the same loudness (EBU R128 `loudnorm`,
−20 LUFS, peaks held under −2 dBTP), so nothing comes on suddenly loud or too
quiet. It looks a few seconds ahead, so even the first moment after a channel
change is at the right level. On the Pi the player's own volume is fixed at
100%; volume is the TV's job. Change the target with `audio_filter`, or turn
levelling off from the menu.

The static between channels skips volume levelling. It's made a little below
the programmes' level instead, so it's noticeable without being a jolt.

## Configuration reference

Settings are read from the JSON file given with `--config`. On the Pi, that's
`/etc/clicker/config.json`. Anything left out takes the default below, and an
unknown name is an error, so typos don't go unnoticed.
[config.example.json](config.example.json) shows a typical Pi config.

| Setting | Default | |
|---|---|---|
| `channels_dir` | `"channels"` | The main channels folder |
| `extra_channels_dirs` | `[]` | More channels folders, played together with it |
| `media_search_dirs` | `["/run/media", "/media", "/mnt", "/srv"]` | Where the menu looks for channels folders |
| `state_dir` | none | Where places are saved. Unset: inside each channel folder |
| `mpv_path` | `"mpv"` | |
| `mpv_args` | `[]` | Extra mpv options. Pi: `["--vo=gpu", "--gpu-context=drm"]` |
| `fullscreen` | `true` | |
| `terminal_input` | `false` | Read keys from the console. Needed on the Pi, where there's no window |
| `normalize_audio` | `true` | Volume levelling (also in the menu) |
| `audio_filter` | `"loudnorm=I=-20:TP=-2:LRA=7,aresample=48000"` | mpv audio filter used for levelling |
| `channel_static` | `true` | Static between channels. Off: presses are gathered for `settle_seconds` instead |
| `static_sound` | `true` | The "tsschk!" with the static |
| `ffmpeg_path` | `"ffmpeg"` | Used to make the static clip at startup |
| `settle_seconds` | `0.6` | Without static: how long to gather presses before switching |
| `save_interval_seconds` | `10.0` | How often places are saved while playing |
| `resume_rewind_seconds` | `3.0` | How far to back up when returning to a channel |
| `overlay_seconds` | `3.0` | How long the channel number stays on screen |
| `standby_text` | `"Please stand by"` | Shown when a channel has nothing playable |
| `volume_default`, `volume_min`, `volume_max`, `volume_step` | `60`, `5`, `90`, `5` | Player volume (0–100). The Pi fixes all three at 100 |
| `osd_font_size`, `osd_color` | `90`, `"#4CFF4C"` | Channel number overlay and menu |
| `keys` | see [Keys](#keys) | Keyboard bindings, as mpv key names: `{"channel_up": ["UP", "PGUP"], …}`. Actions: `channel_up`, `channel_down`, `volume_up`, `volume_down`, `power`, `menu`, `select`, `back`, `quit`. Only the actions given are replaced |
| `ir_device_name` | `"gpio_ir_recv"` | Input device the IR receiver shows up as |
| `ir_codes` | `{}` | Remote codes per action (see [The remote](#the-remote)) |
| `ir_repeat_gap_seconds` | `0.35` | Repeats closer than this are one held press |
| `tv_power` | `"off"` | `auto`, `cec`, `ir` or `off` (see [Following the TV's power](#following-the-tvs-power)). The Pi uses `auto` |
| `cec_device` | `"/dev/cec0"` | |
| `cec_poll_seconds` | `3.0` | How often to ask the TV whether it's on |
| `cec_switch_input` | `true` | Ask the TV to show the Pi's input when it comes on |
| `on_power_off`, `on_power_on` | `[]` | Commands run when the `power` key turns the player off or on |

## Troubleshooting

All of these run on the Pi, over SSH.

| Problem | Try |
|---|---|
| What is it doing? | `journalctl -u clicker -f` shows each channel change, pause and resume, and any errors |
| Blank screen | `systemctl status clicker`. Check the TV is on the HDMI input the Pi is plugged into (HDMI0, next to the power socket) |
| Picture is the wrong size | Re-deploy with `--resolution` set to the TV's preferred mode, which `cat /sys/class/drm/card*-HDMI-A-1/modes` lists first |
| Remote does nothing | `sudo ir-keytable -s rc0 -t`, then press a button (`sudo ir-keytable` lists the receivers; look for `gpio_ir_recv`). No output: check the wiring, and point the remote at the receiver. Codes shown: check they're in `ir_codes` |
| Doesn't pause when the TV is off | `cec-ctl -d /dev/cec0 --to 0 --give-device-power-status` should print `pwr-state`. If not, turn on CEC in the TV's menus |
| USB stick not found | `findmnt /run/media/system/*`. It should be mounted read-only |
| A channel is skipped | Its folder name needs a number (`3` or `Channel 3 - Name`), and it needs video files |
| Keyboard does nothing | Keys only reach the player on the console. Make sure nothing else is running on `tty1` |
| Start fresh | `sudo systemctl restart clicker` |

## Development

```bash
python3 -m unittest discover -s tests -t .
```

The tests need no packages. The integration tests run real mpv headless, and
are skipped if mpv isn't installed. They pass on macOS and on the Pi.

| File | What it does |
|---|---|
| `clicker/__main__.py` | Startup: loads the config and menu settings, wires everything together |
| `clicker/channels.py` | Finds channels and their files, play order, loads and saves places atomically |
| `clicker/player.py` | Channel switching, resume, end-of-file advance, standby, volume, power, menu actions |
| `clicker/menu.py` | The settings menu: screens, drawn as an mpv overlay |
| `clicker/mpv.py` | Starts mpv and talks to it over its JSON IPC socket |
| `clicker/static.py` | Makes the static-and-"tsschk!" clip with ffmpeg |
| `clicker/remote.py` | Reads IR button codes from the GPIO receiver |
| `clicker/tv.py` | Asks the TV whether it's on, over HDMI-CEC |
| `clicker/learn.py` | Prints remote button codes, for the config |
| `clicker/config.py` | Settings, defaults and menu-saved settings |
| `tools/setup-pi.sh` | Turns a fresh Raspberry Pi OS Lite into a clicker box |
| `tools/deploy.sh` | Copies the code to a Pi and runs the setup script |
| `tools/make-test-channels.sh` | Generates labelled test clips |

## How it works

### Playback

- **mpv is the player,** controlled from Python over its JSON IPC socket. On
  the Pi it draws directly to the display (`--vo=gpu --gpu-context=drm`),
  with no desktop, and decodes in hardware where it can (HEVC on a Pi 5).
- **mpv owns the console**, so it can read the keyboard. Its own messages
  are turned off on screen, and its errors reach the journal over the IPC
  socket instead.

### Channel changes

- **Static first.** The moment the button is pressed, an eighth of a second of
  static with a "tsschk!" plays, while mpv opens the next channel behind it.
  This works because the static goes first in mpv's playlist, with
  `--prefetch-playlist`. On a Pi 5:
  - the static appears about 0.1 s after the press;
  - the new channel appears 0.25–0.4 s after it, or about 0.6 s for heavy
    10-bit HEVC.

  The clip is made with ffmpeg at startup.
- **Fast resume.** It seeks to the keyframe before the saved spot
  (`--hr-seek=no`), which is fine since it backs up 3 s anyway. If that lands
  more than 10 s short, as in files with very few keyframes, it seeks exactly
  instead.
- **Static isn't watching.** The player tracks which playlist entry is
  really playing, so the static never counts as watching a channel.

### Following the TV and the remote

- **The TV:** `cec-ctl` sends one power-status request every few seconds. See
  [Following the TV's power](#following-the-tvs-power).
- **The remote:** the kernel's `gpio-ir` driver decodes the signal. The player
  reads raw codes from `/dev/input`, with no keymap and no extra packages. A
  USB receiver that acts as a keyboard (e.g. FLIRC) also works, through the
  `keys` bindings.

## Known issues

- **Some 50 fps channels drop frames.** One 1080p 50 fps HEVC channel drops
  about 10 frames a second on a Pi 5 driving a 60 Hz TV. Not investigated
  yet.
- **Removing the main folder changes whose places are used.** If you remove
  the first channels folder in the menu, the next one becomes the main folder,
  and its own saved places are used. Adding the first folder back brings the
  old places back.

## Roadmap

1. ~~Core player: channels, state, key handling.~~ Done.
2. ~~Pi setup: service, CEC, GPIO IR remote, USB drives, settings menu.~~
   Done, and in use.
3. **Remote access**, so the box can be looked after without a visit:
   Tailscale + SSH, and Syncthing or rsync for content.
4. **News channel.** A nightly job (around 9 pm, retried in the morning) would
   download the latest local 6 o'clock newscast with `yt-dlp` into a staging
   folder, then move it into the channel folder.
   - Old newscasts are deleted only after a new one arrives, so the channel
     is never empty, and that channel starts over at the new one.
   - `yt-dlp` updates itself weekly, and a notification (email or ntfy) goes
     out after repeated failures.
   - Sources: local broadcasters that post their newscasts online. Each must
     be checked to work with `yt-dlp` first.
   - Over-the-air (an antenna and an HDHomeRun tuner) is an alternative where
     reception is good.
5. **Content prep (idea).** An offline ffmpeg script that makes prepared
   copies the box decodes easily: one codec and resolution, two-pass
   `loudnorm`, and durations recorded. Originals would never be modified.
6. **Read-only system.** `--overlay` exists, but needs the channels and state
   on their own drive or partition first.

## License

[MIT](LICENSE).
