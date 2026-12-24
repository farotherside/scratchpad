#!/usr/bin/env bash
# Copy this repository to the Pi and run the setup script there. Use it for the
# first install and for every update after that.
#
#   tools/deploy.sh USER@HOST [setup-pi.sh options...]
#   e.g. tools/deploy.sh pi@clicker.local --reboot
#
# Only the code goes over; test channels and git history stay here.
set -euo pipefail

[ $# -ge 1 ] || { sed -n '2,8p' "$0"; exit 2; }
host="$1"; shift
repo="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> Copying code to $host:clicker-src"
# COPYFILE_DISABLE and --no-xattrs stop macOS tar from adding ._ files and
# extended attributes that make GNU tar on the Pi print warnings.
COPYFILE_DISABLE=1 tar --no-xattrs -C "$repo" -czf - \
    --exclude .git --exclude channels --exclude __pycache__ --exclude .DS_Store . \
  | ssh "$host" 'rm -rf clicker-src && mkdir clicker-src && tar -C clicker-src -xzf -'

echo "==> Running setup on $host (sudo may ask for your password)"
# Options are passed through as separate quoted words.
opts=""
if [ $# -gt 0 ]; then opts="$(printf ' %q' "$@")"; fi
ssh -t "$host" "sudo bash clicker-src/tools/setup-pi.sh$opts"
