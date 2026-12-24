#!/bin/bash
# Build the PAIStation package for the Raspberry Pi 5 (Raspberry Pi OS 13 "trixie", 64-bit):
# the app in /opt/paistation, the `paistation` command, a menu entry, and mupen64plus + GLideN64
# already built for the Pi 5 (the only emulator that has to be compiled).
#
#   packaging/build-deb.sh <mupen64plus build> [output folder]
#
# The build is the folder setup/emulators.sh leaves in ~/Emulators/mupen64plus on a Pi 5. Its SOURCES file
# lists the commits it was built from: publish those sources next to the package (mupen64plus and GLideN64
# are GPL-2.0). Needs only dpkg-deb, so it also runs on a PC.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
N64="${1:?usage: $0 <mupen64plus build> [output folder]}"
OUT="${2:-$ROOT/dist}"
VERSION=$(sed -n "s/^VERSION = '\(.*\)'$/\1/p" "$ROOT/server.py")
[ -x "$N64/mupen64plus" ] && file -L "$N64/mupen64plus" | grep -q aarch64 || { echo "$N64: no aarch64 mupen64plus build" >&2; exit 1; }
[ -f "$N64/SOURCES" ] || { echo "$N64: no SOURCES file (the commits it was built from)" >&2; exit 1; }

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
chmod 755 "$STAGE"  # mktemp's 700 would end up as the mode of / in the package
APP="$STAGE/opt/paistation"
mkdir -p "$APP/emulators" "$STAGE/usr/bin" "$STAGE/usr/share/applications" "$STAGE/usr/share/doc/paistation" "$STAGE/DEBIAN"
(cd "$ROOT" && cp -r server.py systems.json paistation web setup remaster README.md CONTROLS.md LICENSE "$APP/")
cp -r "$N64" "$APP/emulators/mupen64plus"
find "$APP" -name __pycache__ -prune -exec rm -rf {} +
ln -s /opt/paistation/paistation "$STAGE/usr/bin/paistation"

cat > "$STAGE/usr/share/applications/paistation.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=PAIStation
Comment=Handheld emulation console
Comment[es]=Consola portátil de emulación
Comment[gl]=Consola portátil de emulación
Exec=paistation start
Icon=applications-games
Categories=Game;
Terminal=false
EOF

cat > "$STAGE/usr/share/doc/paistation/copyright" <<'EOF'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: paistation
Source: https://github.com/CardamaS99/paistation

Files: *
Copyright: 2026 CardamaS99
License: MIT

Files: opt/paistation/web/fonts/*
Copyright: Archivo and IBM Plex Mono authors
License: OFL-1.1

Files: opt/paistation/emulators/mupen64plus/*
Copyright: mupen64plus and GLideN64 authors
License: GPL-2.0+
Comment: Built from the commits listed in opt/paistation/emulators/mupen64plus/SOURCES; their sources
 are published with each release at https://github.com/CardamaS99/paistation/releases
EOF

cat > "$STAGE/DEBIAN/control" <<EOF
Package: paistation
Version: $VERSION
Architecture: arm64
Maintainer: CardamaS99 <francardama@gmail.com>
Section: games
Priority: optional
Homepage: https://github.com/CardamaS99/paistation
Depends: python3, curl, chromium | chromium-browser | google-chrome-stable, python3-qrcode, python3-py7zr,
 python3-pil, mgba-qt, dolphin-emu, libsdl2-2.0-0, libpng16-16t64, zlib1g, libspeexdsp1, libsamplerate0,
 libopengl0, libglx0, libfreetype6, libzstd1, libstdc++6, wlrctl
Recommends: network-manager, bluez, wmctrl
Installed-Size: $(du -sk "$STAGE" | cut -f1)
Description: handheld emulation console interface for the Raspberry Pi 5
 Full-screen game library driven by gamepad or touch, which opens each game
 with its emulator (PS2, PlayStation, GameCube, N64, DS, Game Boy, Game Boy
 Color and Advance), plus game uploads and phones as gamepads. The interface
 speaks Galician, Spanish and English. After installing:
 sudo paistation setup-permissions; paistation install.
EOF

mkdir -p "$OUT"
dpkg-deb --root-owner-group -Zxz --build "$STAGE" "$OUT/paistation_${VERSION}_arm64.deb" > /dev/null
echo "$OUT/paistation_${VERSION}_arm64.deb"
