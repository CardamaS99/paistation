#!/bin/bash
# Install the emulators PAIStation opens, for this processor: the Raspberry Pi 5 (aarch64) or a PC (x86_64).
# Run as the desktop user (asks for sudo for the distribution's packages); running it again updates
# DuckStation and skips what is already there. Each emulator ends up in ~/Emulators/<dir> with a VERSION
# file, which is where the console looks for it (see systems.json).
#
#                Raspberry Pi 5 (aarch64)                 PC (x86_64)
#   PS2          ARMSX2 2.9 AppImage (16K or 4K pages)    PCSX2 2.8.2 AppImage              ~/Emulators/armsx2 or pcsx2
#   PlayStation  DuckStation AppImage, latest             the same                          ~/Emulators/duckstation
#   GameCube     Dolphin, distribution package            the package, or Flathub's if none ~/Emulators/dolphin
#   N64          mupen64plus (development branch: 2.6.0 crashes on 16K-page kernels, mupen64plus-core#1047)
#                with GLideN64: the copy built for the Pi 5 that comes with the .deb, else built here
#                (OpenGL ES 3 on the Pi, about 10 minutes; desktop OpenGL on a PC)  ~/Emulators/mupen64plus
#   DS           melonDS 1.1 AppImage                     the same                          ~/Emulators/melonds
#   GB/GBC/GBA   mGBA, distribution package (Qt)          the same                          ~/Emulators/mgba
#
# Usage: bash emulators.sh [all|packages|ps2|duckstation|dolphin|mupen64plus|melonds|mgba]...
set -euo pipefail
APP="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
EMU="$HOME/Emulators"
SRC="$EMU/sources"
ARCH=$(uname -m)
JOBS=$(nproc)
mkdir -p "$EMU"

case "$ARCH" in
  aarch64|x86_64) ;;
  *) echo "No emulators for $ARCH: PAIStation runs on aarch64 (Raspberry Pi 5) and x86_64 (PC)" >&2; exit 1 ;;
esac

# apt_available <package>: the distribution has a version of it to install (Ubuntu only names dolphin-emu)
apt_available() {
  LC_ALL=C apt-cache policy "$1" 2>/dev/null | grep -E 'Candidate: [^(]' > /dev/null  # not -q: apt-cache would die of SIGPIPE (pipefail)
}

apt_install() {
  local missing=()
  for p in "$@"; do dpkg-query -W -f='${Status}\n' "$p" 2>/dev/null | grep -q 'ok installed' || missing+=("$p"); done
  [ ${#missing[@]} -eq 0 ] || sudo apt-get install -y --no-install-recommends "${missing[@]}"
}

packages() {
  # The AppImages bring their own Qt but use the system's OpenGL, and Qt 6 needs xcb-cursor under X11/XWayland
  local pkgs=(mgba-qt curl libopengl0 libxcb-cursor0)
  # Ubuntu has no Dolphin package: Flathub's then
  if apt_available dolphin-emu; then pkgs+=(dolphin-emu); else pkgs+=(flatpak); fi
  apt_install "${pkgs[@]}"
}

# appimage <dir> <url> [version]: download an AppImage and unpack it in ~/Emulators/<dir> (runs without FUSE)
appimage() {
  local dir=$1 url=$2 version=${3:-} tmp
  if [ -n "$version" ] && [ "$(cat "$EMU/$dir/VERSION" 2>/dev/null)" = "$version" ]; then
    echo "$dir $version is already installed"
    return
  fi
  tmp=$(mktemp -d "$EMU/.$dir-XXXX")
  echo "Downloading $(basename "$url")"
  curl -fL --progress-bar -o "$tmp/download" "$url"
  if [[ "$url" == *.zip ]]; then  # melonDS comes zipped
    python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$tmp/download" "$tmp/zip"
    mv "$(find "$tmp/zip" -name '*.AppImage' | head -1)" "$tmp/download"
  fi
  chmod +x "$tmp/download"
  (cd "$tmp" && ./download --appimage-extract > /dev/null)
  rm -rf "${EMU:?}/$dir"
  mv "$tmp/squashfs-root" "$EMU/$dir"
  rm -rf "$tmp"
  [ -z "$version" ] || echo "$version" > "$EMU/$dir/VERSION"
}

ps2() {
  if [ "$ARCH" = aarch64 ]; then
    # Raspberry Pi OS runs the Pi 5 with 16K memory pages; other kernels use 4K
    local pages=16K
    [ "$(getconf PAGESIZE)" = 4096 ] && pages=4K
    appimage armsx2 "https://github.com/ARMSX2/ARMSX2/releases/download/2.9/ARMSX2-2.9-Linux-arm64-$pages-pages.AppImage" 2.9
  else
    appimage pcsx2 https://github.com/PCSX2/pcsx2/releases/download/v2.8.2/pcsx2-v2.8.2-linux-appimage-x64-Qt.AppImage 2.8.2
  fi
}

duckstation() {
  local build=x64
  [ "$ARCH" = aarch64 ] && build=arm64
  appimage duckstation "https://github.com/stenzek/duckstation/releases/download/latest/DuckStation-$build.AppImage"
  # The version: in the AppImage's metadata (arm64 build), else from the program (the x64 build needs a screen for it)
  local d="$EMU/duckstation" v
  v=$(cat "$d"/usr/share/metainfo/*.xml 2>/dev/null | sed -n 's/.*<release version="\([^"]*\)".*/\1/p' | head -1 || true)
  for qpa in "${QT_QPA_PLATFORM:-}" offscreen; do
    [ -z "$v" ] || break
    v=$(QT_QPA_PLATFORM=$qpa timeout 20 "$d/AppRun" -version 2>&1 | sed -n 's/^DuckStation Version \([^ ]*\).*/\1/p' || true)
  done
  echo "$v" > "$d/VERSION"
}

melonds() {
  appimage melonds "https://github.com/melonDS-emu/melonDS/releases/download/1.1/melonDS-1.1-appimage-$ARCH.zip" 1.1
}

# The console starts emulators from ~/Emulators, so the packaged ones get a link there
link_package() {
  local dir=$1 bin=$2 pkg=$3
  mkdir -p "$EMU/$dir"
  ln -sfn "/usr/games/$bin" "$EMU/$dir/$bin"
  dpkg-query -W -f='${Version}\n' "$pkg" | sed 's/+dfsg.*//; s/^[0-9]*://' > "$EMU/$dir/VERSION"
}

mgba() {
  apt_install mgba-qt
  link_package mgba mgba-qt mgba-qt
}

dolphin() {
  if apt_available dolphin-emu; then
    apt_install dolphin-emu
    link_package dolphin dolphin-emu dolphin-emu
    return
  fi
  # Flathub's Dolphin, reading and writing the same files as the packaged one (the console sets them up)
  apt_install flatpak
  flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
  flatpak install --user -y --noninteractive flathub org.DolphinEmu.dolphin-emu
  # Its own settings and saves folders become links to ~/.config/dolphin-emu and ~/.local/share/dolphin-emu
  # (anything it had there is copied over, and its old folder kept aside)
  local app="$HOME/.var/app/org.DolphinEmu.dolphin-emu" pair own shared
  for pair in config:.config data:.local/share; do
    own="$app/${pair%%:*}/dolphin-emu" shared="$HOME/${pair#*:}/dolphin-emu"
    mkdir -p "$shared" "$(dirname "$own")"
    if [ -d "$own" ] && [ ! -L "$own" ]; then
      cp -rn "$own/." "$shared/"
      mv "$own" "$own.before-paistation"
    fi
    ln -sfn "$shared" "$own"
  done
  mkdir -p "$EMU/dolphin"
  rm -f "$EMU/dolphin/dolphin-emu"
  cat > "$EMU/dolphin/dolphin-emu" <<'EOF'
#!/bin/sh
# Dolphin from Flathub; it may use the home folder, where its settings (linked, see setup/emulators.sh) and the games are
exec flatpak run --filesystem=home org.DolphinEmu.dolphin-emu "$@"
EOF
  chmod +x "$EMU/dolphin/dolphin-emu"
  flatpak info --user org.DolphinEmu.dolphin-emu | sed -n 's/^ *Version: //p' > "$EMU/dolphin/VERSION"
}

mupen64plus() {
  local dest="$EMU/mupen64plus" prebuilt="$APP/emulators/mupen64plus"
  if [ -e "$dest/mupen64plus" ]; then
    echo "mupen64plus $(cat "$dest/VERSION") is already installed"
    return
  fi
  # The .deb for the Pi 5 carries a ready-made copy: use it when this system has all its libraries
  if [ -x "$prebuilt/mupen64plus" ] && ! ldd "$prebuilt/mupen64plus" "$prebuilt"/*.so* | grep -q 'not found'; then
    ln -sfn "$prebuilt" "$dest"
    echo "mupen64plus $(cat "$dest/VERSION") (built for the Pi 5)"
    return
  fi
  local opt="-O3" core=(NEW_DYNAREC=1 VULKAN=0) gl=() deps=(git cmake build-essential pkg-config libsdl2-dev
        libpng-dev zlib1g-dev libfreetype-dev libsamplerate0-dev libspeexdsp-dev libzstd-dev)
  if [ "$ARCH" = aarch64 ]; then
    # The Pi 5's GPU has no desktop OpenGL 3.3: OpenGL ES 3, and NEON/CRC instructions of its Cortex-A76
    opt="-O3 -mcpu=cortex-a76"
    core+=(USE_GLES=1)
    gl=(-DGLES3=On -DNEON_OPT=On -DCRC_ARMV8=On -DCMAKE_C_FLAGS="$opt" -DCMAKE_CXX_FLAGS="$opt")
  else
    deps+=(nasm libgl-dev libglu1-mesa-dev)
  fi
  apt_install "${deps[@]}"
  mkdir -p "$SRC" "$dest/data"
  cd "$SRC"
  for repo in core ui-console audio-sdl input-sdl rsp-hle; do
    [ -d "mupen64plus-$repo" ] || git clone -q --depth 1 "https://github.com/mupen64plus/mupen64plus-$repo"
  done
  [ -d GLideN64 ] || git clone -q --depth 1 https://github.com/gonetz/GLideN64
  local api="$SRC/mupen64plus-core/src/api"
  echo "Building mupen64plus and GLideN64 ($JOBS cores)"
  make -s -C mupen64plus-core/projects/unix all "${core[@]}" OPTFLAGS="$opt" -j"$JOBS"
  for repo in ui-console audio-sdl input-sdl rsp-hle; do
    make -s -C "mupen64plus-$repo/projects/unix" all APIDIR="$api" OPTFLAGS="$opt" -j"$JOBS"
  done
  mkdir -p GLideN64/build
  # GLideN64 asks CMake for zstd's package file, which older libzstd-dev (Ubuntu 22.04) lacks; it only
  # links -lzstd, so an empty one is enough
  if ! ls /usr/lib/*/cmake/zstd/zstdConfig.cmake /usr/lib/cmake/zstd/zstdConfig.cmake > /dev/null 2>&1; then
    mkdir -p GLideN64/build/zstd && echo 'set(zstd_FOUND TRUE)' > GLideN64/build/zstd/zstdConfig.cmake
    gl+=(-Dzstd_DIR="$SRC/GLideN64/build/zstd")
  fi
  (cd GLideN64/build && cmake -DCMAKE_BUILD_TYPE=Release -DMUPENPLUSAPI=On -DUSE_SYSTEM_LIBS=On "${gl[@]}" \
     ../src > /dev/null && make -s -j"$JOBS")
  cp mupen64plus-core/projects/unix/libmupen64plus.so.2.0.0 "$dest/libmupen64plus.so.2"
  cp mupen64plus-ui-console/projects/unix/mupen64plus "$dest/"
  for repo in audio-sdl input-sdl rsp-hle; do
    cp "mupen64plus-$repo/projects/unix/mupen64plus-$repo.so" "$dest/"
  done
  cp GLideN64/build/plugin/Release/mupen64plus-video-GLideN64.so "$dest/"
  cp mupen64plus-core/data/* mupen64plus-input-sdl/data/InputAutoCfg.ini GLideN64/ini/GLideN64.custom.ini "$dest/data/"
  echo "git $(git -C mupen64plus-core log -1 --format=%cs) + GLideN64 $(git -C GLideN64 rev-parse --short HEAD)" > "$dest/VERSION"
  for repo in mupen64plus-{core,ui-console,audio-sdl,input-sdl,rsp-hle} GLideN64; do  # GPL: where the sources are
    echo "$(git -C "$repo" remote get-url origin) $(git -C "$repo" rev-parse HEAD)"
  done > "$dest/SOURCES"
}

[ $# -gt 0 ] || set -- all
steps=()
for step in "$@"; do
  case "$step" in
    all) steps+=(packages ps2 duckstation dolphin mupen64plus melonds mgba) ;;
    packages|ps2|duckstation|dolphin|mupen64plus|melonds|mgba) steps+=("$step") ;;
    *) echo "usage: $0 [all|packages|ps2|duckstation|dolphin|mupen64plus|melonds|mgba]..." >&2; exit 1 ;;
  esac
done
if [ ${#steps[@]} -eq 1 ]; then
  "${steps[0]}"
  exit
fi
# One emulator failing (a download, the build) should not leave the others out: each runs on its own
failed=()
for step in "${steps[@]}"; do
  bash "$0" "$step" || failed+=("$step")
done
if [ ${#failed[@]} -gt 0 ]; then
  echo "Could not install: ${failed[*]}. To try again: paistation emulators ${failed[*]}" >&2
  exit 1
fi
