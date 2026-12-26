# PAIStation

The interface of a handheld emulation console built with a **Raspberry Pi 5**, a touch screen and a Geekworm X1203 battery board. It shows your games with their covers, is driven by gamepad, touch or keyboard, and opens each game in its emulator, already set up for the gamepad. It also runs on a Linux PC.

![PAIStation library](docs/library.jpg)

- **Library:** recognises each game by its serial number or checksum and, when online, downloads its name and cover from the [libretro](https://github.com/libretro) databases. Games can be marked as favorites, and each game's save states are listed.
- **One gamepad for everything:** the console writes each emulator's configuration before opening the game. The special **★** button saves or loads a state, pauses or quits (**★ + SELECT**). Everything can be changed in Settings › Controls.
- **Pause menu:** **★** alone (or three fingers on the screen) stops the game and opens the console's menu, with the volume, the brightness, save and load state, Controls, Bluetooth and closing the game.
- **Volume** in Settings › Display and sound and in the pause menu. Headphones connected show up in the status bar.
- **Upload games from your phone or PC** through a PIN-protected web page (with a QR code). `.zip` and `.7z` files are accepted.
- **Your phone as a gamepad:** up to 4 phones over Wi-Fi, for multiplayer.
- **Bluetooth gamepads and headphones:** pair, connect and forget them from Settings › Bluetooth. The sound moves to the headphones when they connect.
- **Console settings:** Wi-Fi (eduroam too), SSH, brightness, battery and power, with no keyboard or mouse.
- **Remastered PlayStation, PlayStation 2 and GameCube games, on a PC:** Settings › Emulators › (the emulator) › Game version is "Remastered" by default, and "Original" plays the games as they were. The game files are never modified: these are settings of the emulator, which the console writes for every game before it starts, keeping any you had of your own for a game.
  - **PlayStation** ([`remaster/duckstation.ini`](remaster/duckstation.ini)): the monitor's own resolution, 4× MSAA, smooth textures (xBR) with clean pixel-art sprites (MMPX), polygons that no longer wobble, true colour and 16:9 widescreen, plus shorter loading and fewer slowdowns.
  - **PlayStation 2** ([`remaster/pcsx2.ini`](remaster/pcsx2.ini)): 4× resolution, sharper textures, more accurate lighting, and 16:9 widescreen in the games PCSX2 has a patch for.
  - **GameCube** ([`remaster/dolphin.ini`](remaster/dolphin.ini)): 4× resolution.
  - The console finds the PC's dedicated graphics card and opens the games on it. With only the processor's own graphics, PlayStation 2 and GameCube games use 2×. The Pi plays every game as it was.
- **Galician, Spanish or English:** Settings › Language changes the interface, the upload page and the phone gamepad. Spanish is the default.
- **Your own vault for the games and saves:** [PAIStation Vault](vault/README.md) is a private, password-protected website that runs on your own server. It keeps every ROM with its versions (translation or remaster patches, modified copies) and the history of its saves. The console sends it everything with `vault/push.py`.

## Systems

| System | Folder | Formats | Raspberry Pi 5 | PC (x86_64) |
|---|---|---|---|---|
| PlayStation 2 | `PS2` | `.iso .chd .cso .zso` | ARMSX2 2.9 | PCSX2 2.8 |
| PlayStation | `PS1` | `.cue` (with its `.bin` files) `.chd .pbp .m3u` | DuckStation | DuckStation |
| GameCube | `GC` | `.rvz .iso .gcm .ciso .gcz` | Dolphin (Debian package) | Dolphin (package or Flathub) |
| Nintendo 64 | `N64` | `.z64 .n64 .v64` | mupen64plus + GLideN64, included in the `.deb` | mupen64plus + GLideN64, built at install time |
| Nintendo DS | `DS` | `.nds` | melonDS 1.1 | melonDS 1.1 |
| Game Boy Advance, Color and original | `GBA` `GBC` `GB` | `.gba .gbc .gb` | mGBA | mGBA |

PAIStation includes no games or BIOS files: use copies of your own.

## Install on a Raspberry Pi 5

You need **Raspberry Pi OS 13 (trixie), 64-bit, with desktop**. Download the package from the [latest release](https://github.com/CardamaS99/paistation/releases/latest) (0.7 here) and install it:

```bash
wget https://github.com/CardamaS99/paistation/releases/download/v0.7/paistation_0.7_arm64.deb
sudo apt install ./paistation_0.7_arm64.deb
sudo paistation setup-permissions
paistation install
paistation autostart on
```

- `apt` installs the app in `/opt/paistation` along with what it needs: Chromium, mGBA, Dolphin and the N64 emulator already built for the Pi 5.
- `sudo paistation setup-permissions` lets the interface manage Wi-Fi and SSH and create virtual gamepads (the phones' ones).
- `paistation install` creates the game folders and downloads the other emulators: ARMSX2, DuckStation and melonDS, about 180 MB.
- `paistation autostart on` opens the console when you log in. Without it, open PAIStation from the applications menu or with `paistation`.

Log out and back in (or reboot) so the gamepad permissions apply.

**Hardware.** All you need is the Pi 5 and a screen. With the [Touch Display 2](https://www.raspberrypi.com/products/touch-display-2/) you can use your fingers, and holding three fingers on it opens the pause menu in a game. The [Geekworm X1203](https://wiki.geekworm.com/X1203) shows the battery level on screen. [CONTROLS.md](CONTROLS.md) describes what the console's own gamepad has to send; any USB or Bluetooth gamepad works too.

## Install on another system (PC with Ubuntu, Debian…)

The installer works on distributions that use `apt`, on x86_64 (a regular PC) or ARM64:
- Ubuntu 22.04 or later.
- Debian 13 or later.
- Raspberry Pi OS.

You need a desktop session (Wayland or X11) and a graphics card with OpenGL and Vulkan, like any PC from recent years.

```bash
sudo apt install git
git clone https://github.com/CardamaS99/paistation.git ~/paistation
cd ~/paistation
./install.sh
```

`install.sh` does the same as the Pi package:
1. Installs Python, Chromium, the window tools for the pause menu (`wlrctl`, `wmctrl`) and any missing libraries.
2. Sets up the permissions (asks for your `sudo` password).
3. Creates the `paistation` command in `~/.local/bin`.
4. Downloads the emulators. A PC uses PCSX2 instead of ARMSX2. If the distribution has no Dolphin package, as on Ubuntu, Flathub's is installed. The N64 emulator is built in a few minutes.

With `./install.sh --autostart` the console also opens at login, handy if the PC will work as a console.

When it finishes, log out and back in. Then open **PAIStation** from the applications menu or with `paistation`. It opens full screen: to get back to the desktop, go to Settings › System › Exit to desktop or press Alt+F4. To have it in a window instead, turn off Settings › Display and sound › Full screen. The mouse pointer shows while you use the mouse.

To update:

```bash
cd ~/paistation && git pull && paistation emulators && paistation restart
```

**Other distributions** (Fedora, Arch…): the installer does not cover them, but the app is the same. You need:
- Python 3 with `qrcode`, `py7zr` and `Pillow`.
- Chromium or Chrome.
- Each emulator in its folder under `~/Emulators`, as [`setup/emulators.sh`](setup/emulators.sh) explains. AppImages go unpacked, with `--appimage-extract`.

## Games and BIOS

- **Games:** in `~/Games/<folder>`, with the folders from the table. They can also be uploaded from Settings › Upload games: the console shows an address, a PIN and a QR code to open the page on a phone or PC. It accepts the formats in the table and `.zip` or `.7z` files with games inside: a `.cue` arrives with its `.bin` files. `.iso` and `.chd` files can belong to two systems, so the console looks inside to decide.
- **BIOS:** PS2 and PlayStation use the `~/Emulators/bios` folder. PS2 BIOS files are 4 MB. DuckStation boots PlayStation games with the PS2 BIOS, which contains the PS1 one, and picks the one for the game's region. The other systems need no BIOS. Settings › Emulators shows which BIOS is in use.
- **Names and covers:** the first time there are games for a system and a connection, the console downloads that system's libretro database (No-Intro and Redump). With it, it recognises each game whatever the file is called (`Pokemon-Amarillo.gb` → "Pokemon - Edicion Amarilla") and downloads its cover. If there is no cover, or it is the wrong one, the "Cover" button on the upload page lets you upload an image or take a photo of the box with your phone.

## Usage

| | Gamepad | Keyboard |
|---|---|---|
| Move | D-pad or stick | arrows |
| Play / accept | A | Enter |
| Back | B | Esc |
| Game details | Y | `y` |
| Favorite | X | `x` |
| Change system | L1 / R1 | `q` / `e` |
| Settings | START | `s` |

- **While playing**, with the special ★ button (the gamepad's centre button):
  - ★ alone opens the pause menu; ★ or B goes back to the game. Holding three fingers on the touch screen for a second and a half opens it too.
  - ★ + SELECT quits the game.
  - ★ + R1 saves the state and ★ + L1 loads it.
  - ★ + START opens the emulator's menu.
  - Each system's combinations can be changed in Settings › Controls, also from the pause menu.
  - The pause menu needs a compositor that lets a program bring a window to the front: labwc (the Pi's), sway or Wayfire through `wlrctl`, or an X11 desktop through `wmctrl`. GNOME and KDE on Wayland don't, so there the pause menu does not open.
- **Remote gamepad** (Settings › Remote gamepad): a phone on the same Wi-Fi opens the page from the QR code and becomes one more gamepad.
  - The first time it asks for the PIN; after that it connects by itself.
  - On iPhone, open the QR code in Safari and add the page to the Home Screen to hide the bars.
  - Up to 4 phones. If one drops, its gamepad is kept for a minute.
- **Bluetooth gamepads and headphones** (Settings › Bluetooth): put the device in pairing mode, press «Look for devices» and tap it. Once paired it connects by itself when turned on, and headphones become the sound output, also for a game already open. Only gamepads and headphones are listed. A DualShock 3 needs a cable to pair, so it is not supported.
- **SSH access** (Settings › SSH access): turns on the SSH server and shows how to connect, handy when the case is closed.

Details about the gamepad, each emulator's profile and the combinations are in [CONTROLS.md](CONTROLS.md).

## How it is built

| File | What it does |
|---|---|
| `server.py` | Server on `127.0.0.1:8777`, Python standard library only. Finds and recognises the games, opens and closes the emulators, writes their configuration and turns ★ combinations into each emulator's shortcuts. It also handles the battery, Wi-Fi, Bluetooth, SSH and the upload (port 8080) and remote gamepad (8081) servers. |
| `systems.json` | Systems and emulators: folder, formats, how each emulator is launched, the settings the console fixes before every game (`preset`) and the ones that can be changed from the interface. Adding a system only means editing this file. Several systems can share an emulator (`"use"`), and `"arch"` switches emulator by processor (ARMSX2 on ARM, PCSX2 on PC). |
| `remaster/` | The remastered version of the games on a PC: the per-game settings of DuckStation, PCSX2 and Dolphin (resolution, filters, widescreen, loading). `"remaster"` in `systems.json` says where each goes. |
| `web/` | The interface (HTML, CSS and dependency-free JavaScript), the upload page (`upload.html`) and the phone gamepad (`gamepad.html`). `i18n.js` and `i18n/` hold the languages. |
| `paistation` | The command: opens the console (server + full-screen Chromium) and does the setup (`install`, `emulators`, `setup-permissions`, `autostart`). |
| `setup/emulators.sh` | Installs each processor's emulators in `~/Emulators/<emulator>`, each with a `VERSION` file. |
| `setup/permissions.sh` | System permissions: Wi-Fi (polkit), turning SSH on and off (sudoers) and `/dev/uinput` for the virtual gamepads. |
| `setup/gpu.py` | Lists the graphics cards Vulkan offers; the server uses it to find the dedicated one. |
| `setup/virtual_gamepad.py` | Test gamepad that sends the same as the console's own gamepad will. |
| `install.sh` | Install from source, on any distribution with `apt`. |
| `packaging/build-deb.sh` | Builds the `.deb` for the Raspberry Pi 5. |
| `tools/check_translations.py` | Checks that every text has its translations. |
| `tests/` | Tests of the remastered version: `python3 -m unittest discover tests`. |
| `vault/` | PAIStation Vault, the private server for games, versions and saves, and `push.py`, which sends the console's (see [vault/README.md](vault/README.md)). |
| `deploy.sh` | Development: copies the code to `~/paistation` on the Pi and restarts the interface. |

**Where things are kept:**
- **Interface data** (state, covers, databases, language, emulator logs): `~/.local/share/paistation`.
- **Server log:** `/tmp/paistation.log`.
- **Emulators:** `~/Emulators`, with their configuration in `~/Emulators/data` (PS2) or in each one's usual folders (`~/.config/…`).

**Development screens:** `http://127.0.0.1:8777/#game=<id>` and `#settings=<section>` open a screen directly. The sections are `library`, `upload`, `emulators`, `controls`, `remote`, `display`, `language`, `power`, `wifi`, `bluetooth`, `ssh` and `system`.

**Recovery after a restart:** if the server restarts with a game open, on start-up it takes back the emulator that is still running, with the ★ combinations, the pause menu and the play time (a game left paused continues).

**Languages.** The code is in English: every interface text goes through `t('…')` in the pages and `tr('…')` in `server.py`, and `web/i18n/gl.json` and `web/i18n/es.json` hold the translations (English needs no file). When you add or change a text, translate it in both files and check nothing is missing:

```bash
python3 tools/check_translations.py
```

To add another language: create `web/i18n/<code>.json` and add the code to `LANGS` in `web/i18n.js` and to `Language.CHOICES` in `server.py`.

**Building the Pi 5 package.** You need the `~/Emulators/mupen64plus` folder of a Pi 5 where the emulator was built with `setup/emulators.sh`:

```bash
packaging/build-deb.sh path/to/mupen64plus     # leaves dist/paistation_<version>_arm64.deb
```

## License

- **PAIStation:** [MIT](LICENSE) license.
- **Fonts** (`web/fonts`): Archivo and IBM Plex Mono, under the SIL Open Font License.
- **Emulators:** each keeps its own license. The Pi 5 package includes mupen64plus and GLideN64 builds (GPL-2.0). Their exact sources are published with each release, and the commits are listed in `/opt/paistation/emulators/mupen64plus/SOURCES`.
