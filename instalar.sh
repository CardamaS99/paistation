#!/bin/bash
# Install PAIStation from this folder (a git checkout) on Debian, Ubuntu or Raspberry Pi OS, on a PC (x86_64)
# or ARM64. On a Raspberry Pi 5 the .deb from the releases page does the same with less waiting.
#   ./instalar.sh [--autoarranque]     --autoarranque: open the console when this user logs in
set -euo pipefail
APP="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
if ! command -v apt-get > /dev/null; then
  echo "Este instalador usa apt (Debian, Ubuntu, Raspberry Pi OS). En otras distribuciones, mira el README." >&2
  exit 1
fi

echo "1/4 Paquetes del sistema"
sudo apt-get update -q
pkgs=(python3 python3-qrcode python3-py7zr python3-pil curl)
has_browser=
for b in chromium chromium-browser google-chrome-stable google-chrome; do
  command -v "$b" > /dev/null && has_browser=1
done
if [ -z "$has_browser" ]; then
  # Debian and Raspberry Pi OS call it chromium; Ubuntu's chromium-browser installs the snap
  if apt-cache policy chromium | grep -Eq 'Candidate: [^(]'; then browser=chromium; else browser=chromium-browser; fi
fi
sudo apt-get install -y --no-install-recommends "${pkgs[@]}"
if [ -n "${browser:-}" ] && ! sudo apt-get install -y "$browser"; then
  echo "No se pudo instalar Chromium: instálalo (o Google Chrome) a mano antes de abrir la consola." >&2
fi

echo "2/4 Permisos (Wi-Fi, SSH, mandos virtuales)"
sudo bash "$APP/setup/permisos.sh" "$USER"

echo "3/4 Comando paistation"
mkdir -p "$HOME/.local/bin"
ln -sfn "$APP/paistation" "$HOME/.local/bin/paistation"

echo "4/4 Carpetas, menú y emuladores"
"$APP/paistation" instalar
if [ "${1:-}" = --autoarranque ]; then
  "$APP/paistation" autoarranque si
fi
echo "Cierra la sesión y vuelve a entrar una vez (para el grupo 'input')."
