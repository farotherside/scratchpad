#!/usr/bin/env bash
# Turn a fresh Raspberry Pi OS Lite (64-bit) install into a clicker TV box.
#
# Run on the Pi, as root, from a copy of this repository:
#   sudo tools/setup-pi.sh [--resolution 1920x1080@60] [--hdmi HDMI-A-1]
#                          [--ir-gpio 17 | --no-ir] [--overlay] [--reboot]
#
# Safe to run again: every step checks before changing anything, and a re-run
# is how updated code gets installed (tools/deploy.sh does exactly that).
#
#   --resolution  Mode forced on the HDMI port, so the box still has a screen
#                 to draw on if the TV was off when it booted. Default 1920x1080@60.
#   --hdmi        Port to force. HDMI-A-1 is the port next to the power socket.
#   --ir-gpio     GPIO (BCM number) the IR receiver's signal pin is wired to.
#                 Default 17, which is physical pin 11.
#   --no-ir       No GPIO IR receiver (e.g. using a USB one instead).
#   --overlay     Make the system files read-only (changes are kept in RAM and
#                 lost on reboot). Requires /srv/clicker to be its own drive or
#                 partition, so channels and state still get saved.
#   --reboot      Reboot at the end if boot settings changed.
set -euo pipefail

RESOLUTION="1920x1080@60"
HDMI_PORT="HDMI-A-1"
IR_GPIO=17
OVERLAY=0
REBOOT=0
while [ $# -gt 0 ]; do
  case "$1" in
    --resolution) RESOLUTION="$2"; shift 2 ;;
    --hdmi) HDMI_PORT="$2"; shift 2 ;;
    --ir-gpio) IR_GPIO="$2"; shift 2 ;;
    --no-ir) IR_GPIO=""; shift ;;
    --overlay) OVERLAY=1; shift ;;
    --reboot) REBOOT=1; shift ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

REPO="$(cd "$(dirname "$0")/.." && pwd)"
APP_USER=clicker
APP_DIR=/opt/clicker
DATA_DIR=/srv/clicker
CONF_DIR=/etc/clicker
UNIT=/etc/systemd/system/clicker.service
REBOOT_NEEDED=0

say() { printf '\n==> %s\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root (sudo $0)"
[ -f "$REPO/clicker/player.py" ] || die "can't find the clicker code next to this script"
[ "$(uname -m)" = "aarch64" ] || die "expected 64-bit Raspberry Pi OS (aarch64), found $(uname -m)"
grep -q "Raspberry Pi" /proc/device-tree/model 2>/dev/null || die "this doesn't look like a Raspberry Pi"
if [ -d /boot/firmware ]; then BOOT=/boot/firmware; else BOOT=/boot; fi
[ -f "$BOOT/cmdline.txt" ] || die "can't find $BOOT/cmdline.txt"
if [ "$OVERLAY" -eq 1 ] && ! mountpoint -q "$DATA_DIR"; then
  die "--overlay needs $DATA_DIR on its own drive or partition (see README)"
fi
ADMIN_USER="${SUDO_USER:-}"

# --- packages -----------------------------------------------------------------
say "Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q --no-install-recommends \
  mpv ffmpeg python3 v4l-utils ir-keytable fonts-dejavu-core unattended-upgrades

# --- service user and folders ----------------------------------------------------
say "Creating the $APP_USER user and folders"
if ! id "$APP_USER" >/dev/null 2>&1; then
  useradd --system --user-group --create-home --home-dir /var/lib/clicker \
          --shell /usr/sbin/nologin "$APP_USER"
fi
for g in video render input audio; do
  if getent group "$g" >/dev/null; then usermod -aG "$g" "$APP_USER"; fi
done
# The admin account can add channels; the player writes only to state/.
if [ -n "$ADMIN_USER" ] && [ "$ADMIN_USER" != root ]; then
  usermod -aG "$APP_USER" "$ADMIN_USER"
fi
install -d -o "$APP_USER" -g "$APP_USER" -m 2775 "$DATA_DIR" "$DATA_DIR/channels"
install -d -o "$APP_USER" -g "$APP_USER" -m 0755 "$DATA_DIR/state"

# --- application code ------------------------------------------------------------
say "Installing the player to $APP_DIR"
install -d -m 0755 "$APP_DIR"
rm -rf "$APP_DIR/clicker.new"
cp -R "$REPO/clicker" "$APP_DIR/clicker.new"
find "$APP_DIR/clicker.new" -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$APP_DIR/clicker"
mv "$APP_DIR/clicker.new" "$APP_DIR/clicker"
chmod -R a+rX "$APP_DIR"

# --- configuration (never overwritten once it exists) ----------------------------
install -d -m 0755 "$CONF_DIR"
if [ ! -f "$CONF_DIR/config.json" ]; then
  say "Writing $CONF_DIR/config.json"
  cat > "$CONF_DIR/config.json" <<EOF
{
  "channels_dir": "$DATA_DIR/channels",
  "state_dir": "$DATA_DIR/state",
  "terminal_input": true,
  "mpv_args": ["--vo=gpu", "--gpu-context=drm"],
  "keys": {"quit": []},
  "volume_default": 100,
  "volume_min": 100,
  "volume_max": 100,
  "tv_power": "auto",
  "ir_codes": {
    "channel_up": [],
    "channel_down": [],
    "tv_power": []
  }
}
EOF
else
  say "Keeping existing $CONF_DIR/config.json"
fi

# --- systemd service ---------------------------------------------------------------
say "Installing the clicker service on tty1"
cat > "$UNIT" <<EOF
[Unit]
Description=clicker TV
After=systemd-user-sessions.service local-fs.target
Conflicts=getty@tty1.service
StartLimitIntervalSec=0

[Service]
User=$APP_USER
Group=$APP_USER
SupplementaryGroups=video render input audio
WorkingDirectory=$APP_DIR
Environment=PYTHONPATH=$APP_DIR PYTHONUNBUFFERED=1
# Announce the box to the TV over HDMI-CEC; harmless if CEC isn't available.
ExecStartPre=-/usr/bin/cec-ctl -d /dev/cec0 --playback --osd-name clicker
# Decode every IR remote protocol, with no keymap: the player maps raw codes
# itself. Runs as root (+), and is harmless without a receiver (-).
ExecStartPre=-+/usr/bin/ir-keytable -c -p all
ExecStart=/usr/bin/python3 -m clicker --config $CONF_DIR/config.json
# mpv draws on the console and reads the remote's key presses from it.
StandardInput=tty-force
StandardOutput=journal
StandardError=journal
TTYPath=/dev/tty1
TTYReset=yes
TTYVHangup=yes
TTYVTDisallocate=yes
PrivateTmp=yes
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl disable getty@tty1.service >/dev/null 2>&1 || true
systemctl enable clicker.service

# --- boot settings ----------------------------------------------------------------
say "Boot settings in $BOOT"
CMDLINE="$BOOT/cmdline.txt"
[ -f "$CMDLINE.clicker-orig" ] || cp "$CMDLINE" "$CMDLINE.clicker-orig"
before="$(cat "$CMDLINE")"
line="$(head -n1 "$CMDLINE")"
# Force the HDMI mode (D = enabled even when no TV is detected), hide the boot
# text and cursor, and never blank the console.
video="video=${HDMI_PORT}:${RESOLUTION}D"
case " $line " in
  *" $video "*) ;;
  *) line="$(printf '%s' "$line" | sed -E "s/(^| )video=${HDMI_PORT}:[^ ]*//g")" ;;
esac
for p in "$video" consoleblank=0 \
         vt.global_cursor_default=0 logo.nologo quiet loglevel=3; do
  case " $line " in *" $p "*) ;; *) line="$line $p" ;; esac
done
printf '%s\n' "$line" > "$CMDLINE"
[ "$before" = "$(cat "$CMDLINE")" ] || REBOOT_NEEDED=1

CONFIG_TXT="$BOOT/config.txt"
[ -f "$CONFIG_TXT.clicker-orig" ] || cp "$CONFIG_TXT" "$CONFIG_TXT.clicker-orig"
# Make LINE the only line in config.txt matching PATTERN. [all] ends any
# model-specific section, so the line applies whatever the Pi.
set_config_line() {
  local pattern="$1" wanted="$2"
  if grep -qxF "$wanted" "$CONFIG_TXT"; then return; fi
  sed -i "/$pattern/d" "$CONFIG_TXT"
  printf '\n[all]\n%s\n' "$wanted" >> "$CONFIG_TXT"
  REBOOT_NEEDED=1
}
set_config_line '^disable_splash=' 'disable_splash=1'
if [ -n "$IR_GPIO" ]; then
  # IR receiver on GPIO. rc-empty: no keymap, so the TV remote's buttons can't
  # turn into stray key presses; the player reads raw codes instead.
  set_config_line '^dtoverlay=gpio-ir' "dtoverlay=gpio-ir,gpio_pin=${IR_GPIO},rc-map-name=rc-empty"
elif grep -q '^dtoverlay=gpio-ir' "$CONFIG_TXT"; then
  sed -i '/^dtoverlay=gpio-ir/d' "$CONFIG_TXT"
  REBOOT_NEEDED=1
fi

# --- USB drives ---------------------------------------------------------------------
# Mount USB drives read-only as they're plugged in, under /run/media/system/
# named after the drive's label, so the settings menu (C on a keyboard) can
# offer them as channels folders. Read-only, because the player never writes
# to media (its state lives in $DATA_DIR/state), and because a read-only drive
# survives being pulled out without being unmounted.
say "USB drives mount read-only under /run/media/system"
cat > /etc/udev/rules.d/90-clicker-usb.rules <<'EOF'
ACTION=="add", SUBSYSTEMS=="usb", SUBSYSTEM=="block", ENV{ID_FS_USAGE}=="filesystem", RUN{program}+="/usr/bin/systemd-mount --no-block --automount=yes --collect --options=ro,nosuid,nodev,noexec $devnode"
EOF
udevadm control --reload-rules || true

# --- reliability ------------------------------------------------------------------
say "Wi-Fi power saving off, log size capped, security updates on"
if [ -d /etc/NetworkManager/conf.d ]; then
  printf '[connection]\nwifi.powersave = 2\n' > /etc/NetworkManager/conf.d/clicker-wifi-powersave.conf
fi
install -d /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=50M\n' > /etc/systemd/journald.conf.d/clicker.conf
# Debian's unattended-upgrades installs security fixes only and never reboots.
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
install -d /etc/systemd/system/apt-daily-upgrade.timer.d
printf '[Timer]\nOnCalendar=\nOnCalendar=*-*-* 03:30\nRandomizedDelaySec=30m\n' \
  > /etc/systemd/system/apt-daily-upgrade.timer.d/clicker.conf
systemctl daemon-reload

# --- read-only system (optional) ----------------------------------------------------
if [ "$OVERLAY" -eq 1 ]; then
  say "Enabling the read-only overlay"
  raspi-config nonint do_overlayfs 0
  REBOOT_NEEDED=1
fi

# --- done -------------------------------------------------------------------------
if [ "$REBOOT_NEEDED" -eq 1 ]; then
  say "Done. Boot settings changed, so a reboot is needed."
  if [ "$REBOOT" -eq 1 ]; then reboot; fi
  echo "Reboot with: sudo reboot"
else
  say "Done. Restarting the player."
  systemctl restart clicker.service
fi
cat <<EOF

Channels go in $DATA_DIR/channels/1, 2, 3 ... (state is kept in $DATA_DIR/state).
Logs:    journalctl -u clicker -f
Config:  $CONF_DIR/config.json  (then: sudo systemctl restart clicker)
Remote:  find button codes with
         cd $APP_DIR && sudo python3 -m clicker.learn
         and put them under "ir_codes" in the config.
EOF
