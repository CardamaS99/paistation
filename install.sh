#!/bin/bash
# Install PAIStation from this folder (a git checkout) on Debian, Ubuntu or Raspberry Pi OS, on a PC (x86_64)
# or ARM64. On a Raspberry Pi 5 the .deb from the releases page does the same with less waiting.
#   ./install.sh [--autostart]     --autostart: open the console when this user logs in
set -euo pipefail
APP="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
if ! command -v apt-get > /dev/null; then
  echo "This installer uses apt (Debian, Ubuntu, Raspberry Pi OS). For other distributions, see the README." >&2
  exit 1
fi

# apt_available <package>: the distribution has a version of it to install
apt_available() {
  LC_ALL=C apt-cache policy "$1" 2>/dev/null | grep -E 'Candidate: [^(]' > /dev/null  # not -q: apt-cache would die of SIGPIPE (pipefail)
}

echo "1/4 System packages"
sudo apt-get update -q
pkgs=(python3 python3-qrcode python3-py7zr python3-pil curl)
# Nice to have, installed where the distribution has them: Bluetooth (bluez) and the window tools the
# pause menu uses (wlrctl, for labwc, sway or Wayfire; wmctrl, for X11). Ubuntu 22.04 has no wlrctl.
for p in bluez wlrctl wmctrl; do
  if apt_available "$p"; then pkgs+=("$p"); else echo "  ($p is not in this distribution: skipped)"; fi
done
has_browser=
for b in chromium chromium-browser google-chrome-stable google-chrome; do
  command -v "$b" > /dev/null && has_browser=1
done
if [ -z "$has_browser" ]; then
  # Debian and Raspberry Pi OS call it chromium; Ubuntu's chromium-browser installs the snap
  if apt_available chromium; then browser=chromium; else browser=chromium-browser; fi
fi
sudo apt-get install -y --no-install-recommends "${pkgs[@]}"
if [ -n "${browser:-}" ] && ! sudo apt-get install -y "$browser"; then
  echo "Chromium could not be installed: install it (or Google Chrome) before opening the console." >&2
fi

echo "2/4 Permissions (Wi-Fi, SSH, virtual gamepads)"
sudo bash "$APP/setup/permissions.sh" "$USER"

echo "3/4 The paistation command"
mkdir -p "$HOME/.local/bin"
ln -sfn "$APP/paistation" "$HOME/.local/bin/paistation"

echo "4/4 Folders, menu entry and emulators"
"$APP/paistation" install
if [ "${1:-}" = --autostart ]; then
  "$APP/paistation" autostart on
fi
echo "Log out and back in once (for the 'input' group)."
