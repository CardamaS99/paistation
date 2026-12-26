#!/usr/bin/env python3
"""PAIStation backend: serves the console UI and exposes the device to it.

Runs as the desktop user (started by the `paistation` launcher), standard library only. Built for the
Raspberry Pi 5 console, it also runs on a PC: what the hardware lacks (battery, backlight) is left out.

  GET  /api/status             clock, battery, network, running game (polled by the UI)
  GET  /api/library            systems, emulators and games found under ~/Games
  GET  /api/system             device information for the settings screens
  POST /api/scan               look for new games
  POST /api/launch   {id}      start a game with its system's emulator
  POST /api/quit               close the running game
  POST /api/pause | /api/resume {then?: save|load|reset}   the console's pause menu (the emulator is stopped)
  POST /api/volume {value}     0-100, of the sound output (GET /api/status has it, and whether it is headphones)
  POST /api/game     {id, favorite?, hidden?}
  POST /api/emulator-setting {system, id, value}
  POST /api/covers             download missing artwork from the libretro thumbnail server
  POST /api/brightness {value}
  POST /api/power    {action}  poweroff | reboot | desktop
  POST /api/language {language}  gl | es | en, for the pages and this server's messages (GET /i18n.js)
  POST /api/fullscreen {enabled}  open the console at full screen or in a window (reopens the browser)
  GET  /api/wifi[?rescan=1]    Wi-Fi networks and connection state
  POST /api/wifi/connect {ssid, password?, identity?} | /api/wifi/disconnect | /api/wifi/forget {ssid}
  POST /api/wifi/radio {enabled}
  GET  /api/bluetooth          Bluetooth gamepads and headphones (paired and found nearby)
  POST /api/bluetooth/scan | /api/bluetooth/power {enabled} | /api/bluetooth/device {mac, action: pair|connect|disconnect|forget}
  GET  /api/ssh, POST /api/ssh {enabled}
  GET  /api/upload, POST /api/upload {enabled}   game upload server on port 8080 (PIN protected)
  GET  /api/controls           per-emulator button mappings and special-button combinations
  POST /api/controls {system, slot: buttons|combos, control, action} | /api/controls/reset {system}
  GET  /api/remote, POST /api/remote {enabled} | /api/remote/forget   phones as controllers (port 8081)
"""
import base64
import fcntl
import glob
import hashlib
import html.parser
import io
import json
import mimetypes
import os
import platform
import re
import secrets
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import zipfile
import zlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = '0.7'
HOME = Path.home()
APP = Path(__file__).resolve().parent
WEB = APP / 'web'
ARCH = platform.machine()  # aarch64 on the Pi, x86_64 on a PC


# The console's own state (play time, covers, settings): the user's data folder, or PAISTATION_DATA
DATA = Path(os.environ.get('PAISTATION_DATA') or
            Path(os.environ.get('XDG_DATA_HOME') or HOME / '.local' / 'share') / 'paistation')
COVERS = DATA / 'covers'
CACHE = DATA / 'cache'
LOGS = DATA / 'logs'
STATE_FILE = DATA / 'state.json'
GAMES = HOME / 'Games'
EMULATORS = HOME / 'Emulators'
PORT = int(os.environ.get('PAISTATION_PORT', '8777'))

for d in (COVERS, CACHE, LOGS):
    d.mkdir(parents=True, exist_ok=True)


# ── Settings ──────────────────────────────────────────────────────────────────

class Settings:
    """The choices that outlive the console (settings.json): the language, whether it opens at full screen.
    The `paistation` launcher reads the latter too."""
    FILE = DATA / 'settings.json'

    @classmethod
    def read(cls):
        try:
            d = json.loads(cls.FILE.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    @classmethod
    def write(cls, **values):
        d = cls.read()
        d.update(values)
        tmp = cls.FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(d), encoding='utf-8')
        tmp.replace(cls.FILE)


# ── Interface language ────────────────────────────────────────────────────────

class Language:
    """The interface language, chosen in Settings › Language: Galician, Spanish (the default) or English.
    The code speaks English; web/i18n/<language>.json translates the pages (see web/i18n.js) and the
    messages this server sends them."""
    CHOICES = ('gl', 'es', 'en')
    dictionaries = {}

    @classmethod
    def load(cls):
        lang = Settings.read().get('language')
        return lang if lang in cls.CHOICES else 'es'

    @classmethod
    def set(cls, lang):
        if lang not in cls.CHOICES:
            raise ValueError(tr('Unknown language'))
        Settings.write(language=lang)
        cls.current = lang

    @classmethod
    def strings(cls):
        if cls.current not in cls.dictionaries:
            try:
                path = WEB / 'i18n' / ('%s.json' % cls.current)
                cls.dictionaries[cls.current] = json.loads(path.read_text(encoding='utf-8')) if cls.current != 'en' else {}
            except (OSError, ValueError):
                cls.dictionaries[cls.current] = {}
        return cls.dictionaries[cls.current]

    @classmethod
    def script(cls):
        """web/i18n.js with the chosen language and its dictionary in front, for every page."""
        head = 'const I18N_LANG = %s;\nconst I18N_STRINGS = %s;\n' % (json.dumps(cls.current), json.dumps(cls.strings(), ensure_ascii=False))
        return head.encode() + (WEB / 'i18n.js').read_bytes()


Language.current = Language.load()


def tr(text, *args):
    """A message for the pages, in the interface language; its %s and %d take the arguments."""
    text = Language.strings().get(text, text)
    return text % args if args else text

SYSTEMS = json.loads((APP / 'systems.json').read_text(encoding='utf-8'))['systems']
SYSTEM = {}
for _s in SYSTEMS:
    # Systems sharing an emulator ("use": another system's id) inherit it and override what differs
    _emu = _s['emulator']
    if 'use' in _emu:
        _emu = dict(SYSTEM[_emu['use']]['emulator'], **{k: v for k, v in _emu.items() if k != 'use'})
    # A different emulator (or other paths) on this processor: ARMSX2 is ARM only, a PC runs PCSX2
    _s['emulator'] = dict(_emu, **_emu.get('arch', {}).get(ARCH, {}))
    SYSTEM[_s['id']] = _s


def log(*args):
    print(time.strftime('%H:%M:%S'), *args, file=sys.stderr, flush=True)


def expand(text, system, rom=None):
    emu = EMULATORS / system['emulator']['dir']
    data = system['emulator'].get('data', '').format(home=HOME)  # the emulator's own data folder
    rom = Path(rom) if rom else None
    return text.format(home=HOME, emu=emu, data=data, rom=rom or '', romdir=rom.parent if rom else '',
                       stem=rom.stem if rom else '')


def run(cmd, timeout=3):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def cached(seconds):
    """Memoize a no-argument function for a few seconds (cheap polling of slow commands)."""
    def wrap(fn):
        box = {'at': None, 'value': None}  # not 0: the monotonic clock starts at boot
        lock = threading.Lock()

        def inner():
            with lock:
                if box['at'] is None or time.monotonic() - box['at'] > seconds:
                    box['value'], box['at'] = fn(), time.monotonic()
                return box['value']
        inner.clear = lambda: box.update(at=None)  # the next call asks again (after a change)
        return inner
    return wrap


# ── Persistent per-game state (favourites, hidden, play time) ─────────────────

class State:
    def __init__(self):
        self.lock = threading.Lock()
        try:
            self.data = json.loads(STATE_FILE.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.data = {}

    def get(self, gid):
        return dict(self.data.get(gid, {}))

    def update(self, gid, **values):
        with self.lock:
            self.data.setdefault(gid, {}).update(values)
            tmp = STATE_FILE.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding='utf-8')
            tmp.replace(STATE_FILE)

    def record_play(self, gid, seconds):
        entry = self.get(gid)
        self.update(gid, played=int(entry.get('played', 0) + seconds), last=int(time.time()),
                    sessions=entry.get('sessions', 0) + 1)


STATE = State()


# ── Hardware: Geekworm X1203 battery (MAX17048 on I2C 0x36, power-loss pin on GPIO6) ──

def read_battery():
    try:
        fd = os.open('/dev/i2c-1', os.O_RDWR)
    except OSError:
        return None
    try:
        fcntl.ioctl(fd, 0x0703, 0x36)  # I2C_SLAVE

        def reg(r):
            os.write(fd, bytes([r]))
            hi, lo = os.read(fd, 2)
            return hi << 8 | lo
        soc = reg(0x04) / 256
        volts = reg(0x02) * 78.125e-6
        rate = reg(0x16)
        rate = (rate - 0x10000 if rate & 0x8000 else rate) * 0.208  # %/hour, negative = draining
    except OSError:
        return None
    finally:
        os.close(fd)
    external = 'active' in run(['gpioget', '-c', 'gpiochip0', 'GPIO6'])
    percent = max(0, min(100, round(soc)))
    if external:
        state = 'full' if percent >= 99 else 'charging'
    else:
        state = 'discharging'
    minutes = None
    if not external and rate < -0.05:
        minutes = int(soc / -rate * 60)
    elif external and rate > 0.05 and percent < 99:
        minutes = int((100 - soc) / rate * 60)
    return {'percent': percent, 'voltage': round(volts, 2), 'rate': round(rate, 2),
            'external': external, 'state': state, 'minutes': minutes, 'board': 'Geekworm X1203'}


@cached(3600)
def cpu_sensor():
    """The processor's thermal zone: the only one on the Pi; on a PC the first ones are usually ACPI's."""
    zones = sorted(Path('/sys/class/thermal').glob('thermal_zone*'))
    for zone in zones:
        try:
            if zone.joinpath('type').read_text().strip() in ('cpu-thermal', 'x86_pkg_temp', 'cpu_thermal', 'soc_thermal'):
                return zone / 'temp'
        except OSError:
            pass
    return zones[0] / 'temp' if zones else None


def cpu_temp():
    try:
        return round(int(cpu_sensor().read_text()) / 1000)
    except (OSError, ValueError, AttributeError):
        return None


@cached(5)
def throttled():
    value = run(['vcgencmd', 'get_throttled']).partition('=')[2]
    try:
        bits = int(value, 16)
    except ValueError:
        return None
    return {'undervoltage': bool(bits & 0x1), 'throttled': bool(bits & 0x4),
            'undervoltage_since_boot': bool(bits & 0x10000)}


@cached(60)
def clock_synced():
    return run(['timedatectl', 'show', '-p', 'NTPSynchronized', '--value']) == 'yes'


def iface_up(name):
    try:
        return Path('/sys/class/net/%s/operstate' % name).read_text().strip() == 'up'
    except OSError:
        return False


@cached(10)
def ip_addresses():
    out = {}
    for line in run(['ip', '-4', '-o', 'addr', 'show']).splitlines():
        parts = line.split()
        if len(parts) > 3 and parts[1] != 'lo':
            out[parts[1]] = parts[3].split('/')[0]
    return out


@cached(60)
def wifi_device():
    """The Wi-Fi interface: wlan0 on the Pi, wlp2s0 or similar on a PC."""
    for d in sorted(Path('/sys/class/net').glob('*')):
        if (d / 'wireless').exists() or (d / 'phy80211').exists():
            return d.name
    return 'wlan0'


@cached(15)
def wifi_info():
    wlan = wifi_device()
    if not iface_up(wlan):
        return {'connected': False}
    ssid = run(['nmcli', '-g', 'GENERAL.CONNECTION', 'device', 'show', wlan])
    quality = None
    try:
        for line in Path('/proc/net/wireless').read_text().splitlines():
            if line.strip().startswith(wlan + ':'):
                quality = min(100, int(float(line.split()[2]) * 100 / 70))
    except (OSError, ValueError, IndexError):
        pass
    return {'connected': True, 'ssid': ssid or None, 'quality': quality}


class Internet:
    """Background reachability check, so status requests never wait on the network."""
    online = False

    @classmethod
    def watch(cls):
        while True:
            try:
                socket.create_connection(('thumbnails.libretro.com', 443), timeout=3).close()
                cls.online = True
            except OSError:
                cls.online = False
            time.sleep(30)


def network():
    return {'ethernet': iface_up('eth0'), 'wifi': wifi_info(), 'online': Internet.online,
            'addresses': ip_addresses()}


@cached(30)
def audio_output():
    env = dict(os.environ, XDG_RUNTIME_DIR='/run/user/%d' % os.getuid())
    try:
        out = subprocess.run(['wpctl', 'inspect', '@DEFAULT_AUDIO_SINK@'], capture_output=True,
                             text=True, timeout=3, env=env).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'node\.description = "([^"]*)"', out)
    name = m.group(1) if m else None
    return None if not name or name == 'Dummy Output' else name


def session_env():
    return dict(os.environ, XDG_RUNTIME_DIR=os.environ.get('XDG_RUNTIME_DIR') or '/run/user/%d' % os.getuid())


@cached(1)
def sound():
    """The sound output (PipeWire's default sink): its name, volume 0-100, and whether it is headphones
    (Bluetooth ones, or wired ones that say so). None without PipeWire."""
    try:
        vol = subprocess.run(['wpctl', 'get-volume', '@DEFAULT_AUDIO_SINK@'], capture_output=True, text=True,
                             timeout=3, env=session_env()).stdout
        info = subprocess.run(['wpctl', 'inspect', '@DEFAULT_AUDIO_SINK@'], capture_output=True, text=True,
                              timeout=3, env=session_env()).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'Volume: ([\d.]+)', vol)
    if not m:
        return None
    prop = lambda key: (re.search(r'\b%s = "([^"]*)"' % re.escape(key), info) or [None, None])[1]
    name = prop('node.description')
    headphones = (prop('node.name') or '').startswith('bluez_output.') and prop('device.form-factor') not in ('speaker', 'car', 'hifi') \
        or prop('device.form-factor') in ('headphone', 'headset')
    return {'output': None if name == 'Dummy Output' else name, 'volume': round(float(m.group(1)) * 100),
            'muted': '[MUTED]' in vol, 'headphones': bool(headphones)}


def set_volume(value):
    value = max(0, min(100, int(value)))
    for cmd in (['wpctl', 'set-volume', '-l', '1.0', '@DEFAULT_AUDIO_SINK@', '%.2f' % (value / 100)],
                ['wpctl', 'set-mute', '@DEFAULT_AUDIO_SINK@', '0']):
        if subprocess.run(cmd, capture_output=True, timeout=3, env=session_env()).returncode:
            raise RuntimeError(tr('Could not change the volume'))
    sound.clear()
    return sound()


def backlight():
    for d in sorted(Path('/sys/class/backlight').glob('*')):
        try:
            return d, int((d / 'brightness').read_text()), int((d / 'max_brightness').read_text())
        except (OSError, ValueError):
            continue
    return None, None, None


# ── Game identification ───────────────────────────────────────────────────────

# Regions and compatibility go to the pages in English, which translate them
REGIONS = {'E': 'USA', 'P': 'Europe', 'J': 'Japan', 'S': 'Spain', 'F': 'France', 'D': 'Germany',
           'I': 'Italy', 'K': 'Korea', 'U': 'Australia'}
COMPAT = {1: 'Does not boot', 2: 'Intro only', 3: 'Menus', 4: 'In-game', 5: 'Playable', 6: 'Perfect'}


CD_SYNC = b'\x00' + b'\xff' * 10 + b'\x00'


def disc_files(f):
    """An open PlayStation disc image: a function that reads its sectors, and the files in its root folder as
    {name: (sector, size)}. Reads 2048-byte ISO sectors and raw 2352-byte CD sectors (.bin)."""
    raw = f.read(12) == CD_SYNC

    def sectors(lba, count=1):
        if not raw:
            f.seek(lba * 2048)
            return f.read(2048 * count)
        out = b''
        for n in range(count):
            f.seek((lba + n) * 2352)
            sector = f.read(2352)
            start = 24 if sector[15:16] == b'\x02' else 16  # mode 2 form 1 has an 8-byte subheader
            out += sector[start:start + 2048]
        return out
    files = {}
    pvd = sectors(16)
    if pvd[1:6] != b'CD001':
        return sectors, files
    root = pvd[156:190]
    lba, size = struct.unpack('<I', root[2:6])[0], struct.unpack('<I', root[10:14])[0]
    data = sectors(lba, min(16, (size + 2047) // 2048))
    i = 0
    while i < len(data):
        length = data[i]
        if length == 0:
            i = (i // 2048 + 1) * 2048
            continue
        rec = data[i:i + length]
        name = rec[33:33 + rec[32]].decode('ascii', 'replace').split(';')[0].upper()
        files.setdefault(name, (struct.unpack('<I', rec[2:6])[0], struct.unpack('<I', rec[10:14])[0]))
        i += length
    return sectors, files


def disc_boot(sectors, files):
    """SYSTEM.CNF of a PlayStation disc: the file it boots and, on the PS2, its video mode."""
    if 'SYSTEM.CNF' not in files:
        return None, None
    lba, size = files['SYSTEM.CNF']
    cnf = sectors(lba)[:size].decode('ascii', 'replace')
    boot = re.search(r'BOOT2?\s*=\s*cdrom0?:\\?([^;\s]+)', cnf)
    vmode = re.search(r'VMODE\s*=\s*(\w+)', cnf)
    return boot.group(1) if boot else None, vmode.group(1) if vmode else None


def disc_serial(path):
    """Boot file named in SYSTEM.CNF of a PlayStation disc image, as a serial (SLES_518.97 -> SLES-51897),
    plus the PS2 video mode."""
    try:
        with open(path, 'rb') as f:
            boot, vmode = disc_boot(*disc_files(f))
    except OSError:
        return None, None
    m = re.match(r'([A-Z]{4})_(\d{3})\.(\d{2})', boot or '')
    return '%s-%s%s' % m.groups() if m else None, vmode


def disc_crc(path):
    """The number PCSX2 knows a PS2 game by, next to its serial: its executable's 32-bit words XORed."""
    try:
        with open(path, 'rb') as f:
            sectors, files = disc_files(f)
            boot, _ = disc_boot(sectors, files)
            if (boot or '').upper() not in files:
                return None
            lba, size = files[boot.upper()]
            data = sectors(lba, (size + 2047) // 2048)[:size]
    except OSError:
        return None
    crc = 0
    for (word,) in struct.iter_unpack('<I', data[:len(data) // 4 * 4]):
        crc ^= word
    return '%08X' % crc


def cue_tracks(path):
    """Files a .cue sheet or an .m3u playlist points to, next to it."""
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    if path.suffix.lower() == '.m3u':
        names = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith('#')]
    else:
        names = re.findall(r'^\s*FILE\s+"?(.+?)"?\s+\w+\s*$', text, re.M)
    return [path.parent / n for n in names]


def disc_size(path):
    """Bytes a game takes: a .cue or .m3u counts the files it points to as well."""
    try:
        size = path.stat().st_size
        if path.suffix.lower() in ('.cue', '.m3u'):
            size += sum(disc_size(t) for t in cue_tracks(path) if t != path and t.is_file())
        return size
    except OSError:
        return 0


def ps1_serial(path):
    if path.suffix.lower() in ('.cue', '.m3u'):
        first = next(iter(cue_tracks(path)), None)
        return ps1_serial(first) if first and first != path else None
    if path.suffix.lower() in ('.bin', '.img', '.iso'):
        return disc_serial(path)[0]
    return None


def name_serial(name):
    """A PlayStation serial written in the file name, as dumps often carry: '[SLES-03973]'."""
    m = re.search(r'\b(S[CL][EUP][SMD]|SCPS|PAPX)[-_ ]?(\d{3})\.?(\d{2})\b', name)
    return '%s-%s%s' % m.groups() if m else None


N64_ORDER = {b'\x80\x37\x12\x40': None, b'\x37\x80\x40\x12': 2, b'\x40\x12\x37\x80': 4}


def n64_big_endian(data):
    """N64 dumps come in three byte orders (.z64, .v64, .n64); No-Intro checksums are of the .z64 one."""
    swap = N64_ORDER.get(data[:4])
    if not swap:
        return data
    words = memoryview(bytearray(data))
    if swap == 2:
        words[0::2], words[1::2] = data[1::2], data[0::2]
    else:
        for i in range(4):
            words[i::4] = data[3 - i::4]
    return bytes(words)


def cart_header(system_id, path):
    """Internal name, product code and region from a cartridge header (GB, GBC, GBA, N64)."""
    try:
        with open(path, 'rb') as f:
            head = f.read(0x150)
    except OSError:
        return None, None, None

    def text(raw):
        return raw.split(b'\x00')[0].decode('ascii', 'replace').strip() or None
    if system_id == 'n64':
        head = n64_big_endian(head[:0x40])
        code = head[0x3B:0x3F].decode('ascii', 'replace')
        return text(head[0x20:0x34]), ('NUS-' + code if code.isalnum() else None), REGIONS.get(code[-1:])
    if system_id == 'gba':
        code = head[0xAC:0xB0].decode('ascii', 'replace')
        return text(head[0xA0:0xAC]), ('AGB-' + code if code.isalnum() else None), REGIONS.get(code[-1:])
    # Game Boy: newer carts end their 11-character title with a 4-character product code
    code = head[0x13F:0x143].decode('ascii', 'replace')
    has_code = head[0x143] in (0x80, 0xC0) and re.fullmatch(r'[A-Z0-9]{3}[A-Z]', code)
    title = text(head[0x134:0x13F] if has_code else head[0x134:0x144])
    serial = ('CGB-' if system_id == 'gbc' else 'DMG-') + code if has_code else None
    return title, serial, (REGIONS.get(code[-1:]) if has_code else None)


def gc_header(path):
    """Game ID (GZLP01) and title of a GameCube disc: plain image, CISO, or Dolphin's RVZ/WIA."""
    try:
        with open(path, 'rb') as f:
            head = f.read(0x8100)
    except OSError:
        return None, None
    if head[:4] in (b'RVZ\x01', b'WIA\x01'):
        disc = head[0x58:0xD8]
    elif head[:4] == b'CISO':
        disc = head[0x8000:0x8080]
    elif head[0x1C:0x20] == b'\xc2\x33\x9f\x3d':
        disc = head[:0x80]
    else:
        return None, None
    gid = disc[:6].decode('ascii', 'replace')
    title = disc[0x20:].split(b'\x00')[0].decode('latin-1').strip()
    return (gid if gid.isalnum() else None), (title or None)


def sniff(path):
    """Which system a disc image with a shared extension (.iso, .chd) belongs to, from its contents."""
    try:
        with open(path, 'rb') as f:
            head = f.read(0x9400)
            if head[:8] == b'MComprHD':  # CHD: CD track metadata means PlayStation, DVD means PS2
                offset = struct.unpack('>Q', head[0x30:0x38])[0]
                for _ in range(16):
                    if not offset:
                        break
                    f.seek(offset)
                    entry = f.read(16)
                    if entry[:4] in (b'CHT2', b'CHCD', b'CHTR', b'CHGD'):
                        return 'ps1'
                    if entry[:4] == b'DVD ':
                        return 'ps2'
                    offset = struct.unpack('>Q', entry[8:16])[0]
                return None
    except OSError:
        return None
    if head[0x1C:0x20] == b'\xc2\x33\x9f\x3d' or head[:4] in (b'RVZ\x01', b'WIA\x01', b'CISO'):
        return 'gc'
    if head[0x8001:0x8006] == b'CD001':
        return 'ps2'
    if head[:12] == CD_SYNC:
        return 'ps1'
    return None


def nds_header(path):
    try:
        with open(path, 'rb') as f:
            head = f.read(16)
        title = head[:12].decode('ascii', 'replace').strip('\x00 ')
        code = head[12:16].decode('ascii', 'replace')
        return title, ('NTR-' + code if code.isalnum() else None), REGIONS.get(code[-1:])
    except OSError:
        return None, None, None


class GameDB:
    """Titles, regions and compatibility from the PCSX2 GameIndex.yaml shipped inside ARMSX2."""
    entries = None
    lock = threading.Lock()

    @classmethod
    def get(cls, serial):
        with cls.lock:
            if cls.entries is None:
                cls.entries = cls.load()
        return cls.entries.get(serial)

    @staticmethod
    def load():
        entries, current = {}, None
        system = SYSTEM.get('ps2')
        if not system:
            return entries
        path = Path(expand(system['emulator'].get('gamedb', ''), system))
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                for line in f:
                    if line[:1].isalpha():
                        m = re.match(r'([A-Z]{4}-\d{5}):', line)
                        current = entries.setdefault(m.group(1), {}) if m else None
                    elif current is not None and line.startswith('  ') and not line.startswith('   '):
                        m = re.match(r'  (name|region|compat):\s*"?(.*?)"?\s*(#.*)?$', line)
                        if m:
                            current[m.group(1)] = m.group(2)
                    elif current is not None:
                        m = re.match(r'    recommendedBlendingLevel:\s*(\d)', line)
                        if m:
                            current['blending'] = int(m.group(1))
        except OSError:
            pass
        log('gamedb: %d PS2 entries' % len(entries))
        return entries


def region_label(region):
    if not region:
        return None
    if region.startswith('PAL'):
        return 'Europe · PAL'
    if region.startswith('NTSC-U'):
        return 'USA · NTSC'
    if region.startswith('NTSC-J'):
        return 'Japan · NTSC'
    if region.startswith('NTSC-K'):
        return 'Korea · NTSC'
    return region


def clean_title(stem):
    title = re.sub(r'\s*[\(\[][^\)\]]*[\)\]]', '', stem).replace('_', ' ').strip()
    title = re.sub(r'^\d{3,5}\s*-\s*', '', title)  # release numbers of ROM sets ("0022 - Super Mario 64 DS")
    # No-Intro puts the article last: "Legend of Zelda, The - Ocarina of Time"
    title = re.sub(r'^(.+?), (The|A|An|El|La|Los|Las|Le|Les|Der|Die|Das)\b', r'\2 \1', title)
    return re.sub(r'\s+', ' ', title) or stem


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60] or 'game'


DAT_REGIONS = {'Europe': 'Europe', 'USA': 'USA', 'Japan': 'Japan', 'Spain': 'Spain', 'Germany': 'Germany',
               'France': 'France', 'Italy': 'Italy', 'Korea': 'Korea', 'Australia': 'Australia', 'World': 'Worldwide'}


class Dats:
    """Game names from the libretro database (No-Intro for cartridges, Redump for discs): cartridges are
    found by checksum, discs by serial. The same names are the ones the cover server uses."""
    base = 'https://raw.githubusercontent.com/libretro/libretro-database/master/metadat/'
    tables = {}
    checksums = {}  # (path, size, mtime) → (CRC32, MD5), so a rescan does not read every ROM again
    lock = threading.Lock()

    @staticmethod
    def path(system):
        return CACHE / ('dat-%s.json' % system['id'])

    @classmethod
    def get(cls, system):
        with cls.lock:
            if system['id'] not in cls.tables:
                try:
                    cls.tables[system['id']] = json.loads(cls.path(system).read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    return None
            return cls.tables[system['id']]

    @classmethod
    def download(cls, system):
        url = cls.base + urllib.parse.quote('%s/%s.dat' % (system['dat'], system['libretro']))
        text = Covers.fetch(url, timeout=120).decode('utf-8', 'replace').replace('\r', '')
        table = {'crc': {}, 'serial': {}}
        for block in re.findall(r'^game \($(.*?)^\)$', text, re.M | re.S):
            name = re.search(r'^\s*name "(.*)"$', block, re.M)
            if not name:
                continue
            for crc in re.findall(r'\bcrc ([0-9A-Fa-f]{8})\b', block):
                table['crc'].setdefault(crc.upper(), name.group(1))
            for serial in re.findall(r'\bserial "([^"]+)"', block):
                for one in serial.split(', '):
                    gc = re.match(r'DL-DOL-(\w{4})', one)  # Redump's GameCube serials: DL-DOL-GZLP-EUR
                    table['serial'].setdefault(gc.group(1) if gc else one, name.group(1))
        tmp = cls.path(system).with_suffix('.tmp')
        tmp.write_text(json.dumps(table, ensure_ascii=False), encoding='utf-8')
        tmp.replace(cls.path(system))
        with cls.lock:
            cls.tables[system['id']] = table
        log('dat: %s, %d names' % (system['id'], len(set(table['crc'].values()) | set(table['serial'].values()))))

    @classmethod
    def fetch_missing(cls):
        """Download the databases of systems that have games but no database yet; True if any arrived."""
        have = {g['system'] for g in LIBRARY.snapshot()}
        got = False
        for system in SYSTEMS:
            if system.get('dat') and system['id'] in have and not cls.path(system).exists():
                try:
                    cls.download(system)
                    got = True
                except OSError as e:
                    log('dat: %s failed (%s)' % (system['id'], e))
        return got

    @classmethod
    def sums(cls, system_id, path):
        """CRC32 and MD5 of a cartridge as No-Intro and mupen64plus see it (N64 in its .z64 byte order)."""
        st = path.stat()
        key = (str(path), st.st_size, st.st_mtime)
        if key not in cls.checksums:
            if st.st_size > 128 << 20:
                return None, None
            data = path.read_bytes()
            if system_id == 'n64':
                data = n64_big_endian(data)
            cls.checksums[key] = ('%08X' % zlib.crc32(data), hashlib.md5(data).hexdigest().upper())
        return cls.checksums[key]

    @classmethod
    def name(cls, system, path, serial):
        table = cls.get(system) if system.get('dat') else None
        if not table:
            return None
        if system['dat'] == 'no-intro':
            try:
                found = table['crc'].get(cls.sums(system['id'], path)[0])
            except OSError:
                found = None
            if found:
                return found
        if serial:
            key = {'n64': serial.split('-', 1)[-1], 'gc': serial[:4]}.get(system['id'], serial)
            return table['serial'].get(key)
        return None


def identify(system, path):
    info = {'title': clean_title(path.stem), 'serial': None, 'region': None, 'compat': None, 'video': None,
            'header': None, 'md5': None, 'dat_name': None}
    sid, ext = system['id'], path.suffix.lower()
    if sid == 'ps2' and ext == '.iso':
        serial, vmode = disc_serial(path)
        info['serial'], info['video'] = serial, vmode
        entry = GameDB.get(serial) if serial else None
        if entry:
            info['title'] = entry.get('name') or info['title']
            info['region'] = region_label(entry.get('region'))
            compat = int(entry['compat']) if str(entry.get('compat', '')).isdigit() else None
            info['compat'] = COMPAT.get(compat)
        elif vmode:
            info['region'] = 'PAL' if vmode == 'PAL' else 'NTSC'
    elif sid == 'ds':
        _, code, region = nds_header(path)
        info['serial'], info['region'] = code, region
    elif sid == 'ps1':
        info['serial'] = ps1_serial(path) or name_serial(path.name)
    elif sid in ('gb', 'gbc', 'gba', 'n64'):
        info['header'], info['serial'], info['region'] = cart_header(sid, path)
        if sid == 'n64':  # mupen64plus names save states after the ROM's MD5
            try:
                info['md5'] = (Dats.sums(sid, path)[1] or '')[:8] or None
            except OSError:
                pass
    elif sid == 'gc':
        gid, title = gc_header(path)
        info['serial'], info['region'] = (gid, REGIONS.get(gid[3])) if gid else (None, None)
        if title and not re.search(r'[\(\[]', path.stem) and len(path.stem) < 12:
            info['title'] = title  # a bare ID or short file name says less than the disc's own title
    name = Dats.name(system, path, info['serial'])
    if name:
        info['dat_name'] = name
        if sid == 'ps2' and info['serial'] and GameDB.get(info['serial']):
            return info  # PCSX2's database already gave its name in the game's own language (with accents)
        info['title'] = clean_title(name)
        region = re.search(r'\((\w+)', name[len(name.split(' (')[0]):])
        info['region'] = DAT_REGIONS.get(region.group(1), info['region']) if region else info['region']
    return info


# ── Library ───────────────────────────────────────────────────────────────────

class Library:
    def __init__(self):
        self.lock = threading.Lock()
        self.games = []
        self.scanned = 0

    def scan(self):
        games, seen = [], set()
        for system in SYSTEMS:
            folder = GAMES / system['folder']
            folder.mkdir(parents=True, exist_ok=True)
            exts = {e.lower() for e in system['extensions']}
            files = sorted(p for p in folder.rglob('*') if p.is_file() and not p.name.startswith('.'))
            # The discs an .m3u groups are one game, and the tracks a .cue points to are part of it;
            # a loose .bin without its .cue is a game of its own (DuckStation boots it)
            discs = {t for p in files if p.suffix.lower() == '.m3u' for t in cue_tracks(p)}
            tracks = {t for p in files if p.suffix.lower() == '.cue' for t in cue_tracks(p)}
            loose = {e for e in system.get('companions', []) if e not in ('.sub', '.sbi')}
            for path in files:
                ext = path.suffix.lower()
                if path in discs or ext not in exts and (ext not in loose or path in tracks):
                    continue
                info = identify(system, path)
                rel = path.relative_to(GAMES).as_posix()
                key = info['serial'] or '%s-%s' % (system['id'], slug(info['title']))
                gid = '%s-%s' % (system['id'], info['serial'] or hashlib.sha1(rel.encode()).hexdigest()[:10])
                while gid in seen:
                    gid += '+'
                seen.add(gid)
                games.append(dict(info, id=gid, system=system['id'], file=rel, path=str(path),
                                  size=disc_size(path), added=int(path.stat().st_mtime), art_key=key))
        with self.lock:
            self.games, self.scanned = games, time.time()
        log('scan: %d games' % len(games))
        return games

    def find(self, gid):
        with self.lock:
            return next((g for g in self.games if g['id'] == gid), None)

    def touch(self):
        """Something the interface shows changed (a cover) without anything to scan: it reloads."""
        with self.lock:
            self.scanned = time.time()

    def snapshot(self):
        with self.lock:
            return list(self.games)


LIBRARY = Library()


def art_path(game, kind):
    """Cover ('boxart'), in-game screenshot ('snap') or title screen ('title') for a game, if any."""
    suffix = {'boxart': '', 'snap': '.snap', 'title': '.title'}[kind]
    for ext in ('.png', '.jpg', '.webp'):
        p = COVERS / (game['art_key'] + suffix + ext)
        if p.exists():
            return p
    if kind == 'boxart':
        rom = Path(game['path'])
        for ext in ('.png', '.jpg', '.webp'):
            p = rom.with_suffix(ext)
            if p.exists():
                return p
    return None


IMAGE_TYPES = ((b'\x89PNG', '.png'), (b'\xff\xd8\xff', '.jpg'), (b'RIFF', '.webp'))


def save_cover(game, data):
    """A cover chosen by hand (from the upload page, a photo of the box, say). It replaces the one the
    game had, and is made small enough for the console to show without effort."""
    ext = next((e for magic, e in IMAGE_TYPES if data.startswith(magic)), None)
    if not ext or ext == '.webp' and data[8:12] != b'WEBP':
        raise ValueError(tr('The cover has to be a PNG, JPEG or WebP image'))
    try:
        from PIL import Image, ImageOps
    except ImportError:
        Image = None  # stored as it came
    if Image:
        try:
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))  # phone photos come rotated by a tag
            img.thumbnail((1200, 1200))
            out = io.BytesIO()
            if img.mode in ('RGBA', 'LA', 'P'):
                img.convert('RGBA').save(out, 'PNG', optimize=True)
                ext = '.png'
            else:
                img.convert('RGB').save(out, 'JPEG', quality=90)
                ext = '.jpg'
            data = out.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise ValueError(tr('The image cannot be read'))
    for old in ('.png', '.jpg', '.webp'):  # a downloaded .png would otherwise win over a new .jpg
        (COVERS / (game['art_key'] + old)).unlink(missing_ok=True)
    (COVERS / (game['art_key'] + ext)).write_bytes(data)
    LIBRARY.touch()
    log('covers: %s has a cover chosen by hand' % game['title'])


def savestates(game):
    """The emulator's save states for a game, newest first. Each emulator names them its own way
    (by serial, by ROM file name, by the cartridge's internal name): systems.json says how."""
    system = SYSTEM[game['system']]
    spec = system['emulator'].get('savestates')
    fields = {'serial': game.get('serial'), 'stem': Path(game['path']).stem, 'md5': game.get('md5')}
    used = re.findall(r'\{(\w+)\}', spec['glob']) if spec else []
    if not spec or not all(fields.get(f) for f in used):
        return []
    pattern = spec['glob']
    for f in used:
        pattern = pattern.replace('{%s}' % f, glob.escape(fields[f]))
    out = []
    for p in Path(expand(spec['dir'], system, game['path'])).glob(pattern):
        m = re.search(spec['slot'], p.name)
        if m:  # numbered slots only, not the state some emulators keep to resume where you quit
            out.append({'slot': int(m.group(1)), 'time': int(p.stat().st_mtime)})
    return sorted(out, key=lambda s: -s['time'])


def ini_value(path, section, key):
    current = None
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return None
    for line in lines:
        m = re.match(r'\[(.+)\]\s*$', line)
        if m:
            current = m.group(1)
            continue
        name, sep, value = line.partition('=')
        if current == section and sep and name.strip() == key:
            return value.strip() or None
    return None


def ini_edit(path, section, edit):
    """Replace the body of [section] in an INI/TOML-style file by edit(body_lines); the rest stays as is."""
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        lines = []
    ini_edit_lines(lines, section, edit)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def ini_edit_lines(lines, section, edit):
    start = next((i for i, l in enumerate(lines) if l.strip() == '[%s]' % section), None)
    if start is None:
        lines += ['', '[%s]' % section]
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if re.match(r'\[.+\]\s*$', lines[i])), len(lines))
    body = lines[start + 1:end]
    trailing = 0  # keep the blank lines that separate sections
    while body and not body[-1].strip():
        body.pop()
        trailing += 1
    lines[start + 1:end] = edit(body) + [''] * trailing


def ini_setter(values):
    """An edit for ini_edit that sets every `key = value`."""
    def edit(body):
        body = list(body)
        for key, value in values.items():
            hit = next((i for i, l in enumerate(body) if l.partition('=')[0].strip() == key), None)
            if hit is None:
                body.append('%s = %s' % (key, value))
            else:
                body[hit] = '%s = %s' % (key, value)
        return body
    return edit


def ini_set_many(path, section, values):
    ini_edit(path, section, ini_setter(values))


def ini_set(path, section, key, value):
    """Set `key = value` inside [section] of an INI/TOML-style file, keeping everything else as is."""
    ini_set_many(path, section, {key: value})


def emulator_settings(system):
    spec = system['emulator'].get('settings')
    if not spec:
        return None
    items = []
    for item in spec['items']:
        if item['id'] == 'remaster' and not system['emulator'].get('remaster'):
            continue  # the remastered version is made for a PC, not for the Pi
        path = Path(expand(item.get('file', spec['file']), system))
        value = ini_value(path, item.get('section', spec['section']), item['key']) or item['default']
        items.append({'id': item['id'], 'label': item['label'], 'value': value,
                      'options': [{'value': v, 'label': label} for v, label in item['options']]})
    return {'preview': spec.get('preview'), 'items': items}


def set_emulator_setting(system, setting_id, value):
    spec = system['emulator'].get('settings') or {}
    item = next((i for i in spec.get('items', []) if i['id'] == setting_id), None)
    if not item or value not in [v for v, _ in item['options']]:
        raise ValueError(tr('Invalid setting'))
    playing = RUNNER.running()
    if playing and SYSTEM[LIBRARY.find(playing['id'])['system']]['emulator']['id'] == system['emulator']['id']:
        raise RuntimeError(tr('Close the game before changing the settings of %s', system['emulator']['name']))
    ini_set(Path(expand(item.get('file', spec['file']), system)), item.get('section', spec['section']), item['key'], value)
    apply_remaster(system)  # the emulator opened on its own then shows the chosen version too


def dedicated_gpu():
    """The PC's own graphics card (NVIDIA, AMD…) as Vulkan sees it, or None with only the processor's graphics.
    Asked once: a card does not come and go. The Pi has none."""
    if ARCH != 'x86_64':
        return None
    with dedicated_gpu.lock:
        if dedicated_gpu.cards is None:
            try:
                dedicated_gpu.cards = json.loads(run([sys.executable, str(APP / 'setup' / 'gpu.py')], timeout=10) or '[]')
            except ValueError:
                dedicated_gpu.cards = []
            log('graphics: %s' % (', '.join(c['name'] for c in dedicated_gpu.cards) or 'no Vulkan'))
        return next((c for c in dedicated_gpu.cards if c['dedicated']), None)


dedicated_gpu.cards, dedicated_gpu.lock = None, threading.Lock()


def apply_remaster(system):
    """The remastered version of a system's games: one profile of enhancements (remaster/<emulator>.ini in the
    repository) written as the emulator's own settings of every game of that system in the library, while
    "Game version" is "Remastered"; "Original" takes them out again. The emulator's compatibility database still
    turns off what breaks a game."""
    spec = system['emulator'].get('remaster')
    if not spec:
        return
    try:
        lines = (APP / spec['profile']).read_text(encoding='utf-8').splitlines()
    except OSError as e:
        log('remaster: no profile (%s)' % e)
        return
    text = '\n'.join(l for l in lines if not l.lstrip().startswith('#')).strip() + '\n'
    if 'scale' in spec:
        text = text.replace('{scale}', spec['scale']['dedicated' if dedicated_gpu() else 'integrated'])
    games = [g for g in LIBRARY.snapshot()
             if g.get('serial') and SYSTEM[g['system']]['emulator']['id'] == system['emulator']['id']]
    store, target = Path(expand(spec['store'], system)), Path(expand(spec['target'], system))
    on = (ini_value(store / 'remaster.ini', 'Remaster', 'Enabled') or 'true') == 'true'
    try:
        if spec.get('widescreen'):
            files, patches = ps2_remaster(system, spec['widescreen'], games, text, store / 'patches')
            switch_remaster(store / 'patches', Path(expand(spec['widescreen']['patches'], system)), patches, on, '.pnach')
        else:
            files = {g['serial']: text for g in games}
        switch_remaster(store, target, files, on)
    except OSError as e:
        log('remaster: could not switch the game version (%s)' % e)


def ps2_remaster(system, spec, games, text, store):
    """What the PS2 profile takes for each game: {name: settings} and {name: patch}, by the name PCSX2 gives a
    game's files (serial_CRC). A game goes 16:9 only with a patch that widens what it draws: PCSX2 brings
    thousands (patches.zip), but each for one release of a game. spec["same_code"] lists the releases that share
    their code with another that has the patch, which is then copied for them."""
    label, folder = spec['patch'], Path(expand(spec['patches'], system))
    try:
        bundled = zipfile.ZipFile(expand(spec['bundled'], system))
    except (OSError, zipfile.BadZipFile):
        bundled = None

    def section(text):
        """The widescreen section of a .pnach, with the game's title line."""
        m = re.search(r'^\[%s\]\s*$.*?(?=^\[|\Z)' % re.escape(label), text, re.M | re.S)
        title = re.search(r'^gametitle=.*$', text, re.M)
        return '%s\n\n%s\n' % (title.group(0).strip() if title else '', m.group(0).strip()) if m else None

    def from_bundle(name):
        try:
            return section(bundled.read(name + '.pnach').decode('utf-8', 'replace').replace('\r\n', '\n')) if bundled else None
        except KeyError:
            return None
    ours = remaster_active(store)
    files, patches = {}, {}
    for game in games:
        crc = disc_crc(game['path'])
        if not crc:
            continue
        name = '%s_%s' % (game['serial'], crc)
        wide = from_bundle(name)
        if not wide:
            own = folder / (name + '.pnach')
            if own.exists() and name not in ours:  # the player's own patches are left alone
                wide = section(own.read_text(encoding='utf-8', errors='replace'))
            elif name in spec['same_code']:
                wide = from_bundle(spec['same_code'][name])
                if wide:
                    patches[name] = wide
        lines = text.splitlines()
        if wide:
            for part, values in spec['values'].items():
                ini_edit_lines(lines, part, ini_setter(values))
        blending = (GameDB.get(game['serial']) or {}).get('blending', 0)
        if blending > 2 and dedicated_gpu():
            ini_edit_lines(lines, 'EmuCore/GS', ini_setter({'accurate_blending_unit': blending}))
        files[name] = '\n'.join(lines) + '\n'
    if bundled:
        bundled.close()
    return files, patches


def remaster_active(store):
    """The files switch_remaster wrote, with the SHA-256 of each."""
    try:
        return dict(l.split(None, 1) for l in (store / 'active').read_text().splitlines() if len(l.split()) == 2)
    except OSError:
        return {}


def switch_remaster(store, target, files, on, ext='.ini'):
    """Write each game's file ({name: text}, name without its extension) in the emulator's folder, or take them
    out if not `on`. Settings the player already had for a game are kept in <store>/original meanwhile and come
    back with "Original". If the player changes a remastered game's settings in the emulator, those changes stay,
    and are kept in <store>/changed while the game is "Original". <store>/active lists each game written, with the
    SHA-256 of what was written: a file that still has it is the console's, and follows the profile when it changes."""
    active = remaster_active(store)
    if not files and not active:
        return
    kept, changed = store / 'original', store / 'changed'

    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    for key in sorted(set(files) | set(active)):
        name, text = key + ext, files.get(key)
        want = hashlib.sha256(text.encode()).hexdigest() if text is not None else None
        dst = target / name
        if on and key in active:
            current = sha(dst)
            if text is not None and (current is None or current == active[key] != want):
                target.mkdir(parents=True, exist_ok=True)
                dst.write_text(text, encoding='utf-8')  # a newer profile, or the file was deleted
                active[key] = want
        elif on and text is not None:
            if dst.exists():
                kept.mkdir(parents=True, exist_ok=True)
                dst.replace(kept / name)
            target.mkdir(parents=True, exist_ok=True)
            if (changed / name).exists():
                (changed / name).replace(dst)
            else:
                dst.write_text(text, encoding='utf-8')
            active[key] = want
        elif not on and key in active:
            if dst.exists() and sha(dst) != active[key]:
                changed.mkdir(parents=True, exist_ok=True)
                dst.replace(changed / name)
            dst.unlink(missing_ok=True)
            if (kept / name).exists():
                (kept / name).replace(dst)
            del active[key]
    store.mkdir(parents=True, exist_ok=True)
    (store / 'active').write_text(''.join('%s %s\n' % kv for kv in sorted(active.items())))


def emulator_info(system):
    emu = system['emulator']
    folder = EMULATORS / emu['dir']
    launcher = Path(expand(emu['command'][0], system))
    info = {'id': emu['id'], 'name': emu['name'], 'about': emu.get('about'),
            'installed': launcher.exists() and os.access(launcher, os.X_OK), 'version': None,
            'folder': str(folder).replace(str(HOME), '~'), 'settings': emulator_settings(system)}
    try:
        info['version'] = (folder / 'VERSION').read_text().strip()
    except OSError:
        pass
    if emu.get('bios'):
        files, selected = bios_choice(system)
        info['bios'] = {'required': True, 'files': files, 'selected': selected, 'ok': bool(selected), 'auto': bool(emu['bios'].get('auto')),
                        'dir': expand(emu['bios']['dir'], system).replace(str(HOME), '~')}
    else:
        info['bios'] = {'required': False}
    return info


def bios_choice(system):
    """BIOS images in the system's BIOS folder and the one its emulator will boot: the one set in its
    configuration, else the first one found (written there when the game starts)."""
    bios = system['emulator']['bios']
    bios_dir = Path(expand(bios['dir'], system))
    # PS2 images are 4 MB; DuckStation also takes 512 KB PlayStation ones
    smallest = (512 << 10) if bios.get('auto') else (4 << 20)
    files = sorted(p.name for p in bios_dir.glob('*') if p.suffix.lower() == '.bin' and p.stat().st_size >= smallest)
    if bios.get('auto'):  # the emulator picks the right one for each game's region
        return files, 'auto' if files else None
    file, section, key = bios['config']
    selected = ini_value(Path(expand(file, system)), section, key)
    if not (selected and (bios_dir / selected).exists()):
        selected = files[0] if files else None
    return files, selected


def apply_bios(system):
    bios = system['emulator'].get('bios')
    if bios and 'config' in bios:
        _, selected = bios_choice(system)
        if selected:
            file, section, key = bios['config']
            ini_set(Path(expand(file, system)), section, key, selected)


def library_payload():
    games = []
    for g in LIBRARY.snapshot():
        state = STATE.get(g['id'])
        art = {k: ('/art/%s/%s?v=%d' % (g['id'], k, int(p.stat().st_mtime))) if p else None
               for k in ('boxart', 'snap', 'title') for p in [art_path(g, k)]}
        games.append(dict({k: v for k, v in g.items() if k != 'path'}, art=art,
                          favorite=bool(state.get('favorite')), hidden=bool(state.get('hidden')),
                          played=state.get('played', 0), last=state.get('last'),
                          sessions=state.get('sessions', 0), states=savestates(g)))
    systems = []
    for s in SYSTEMS:
        systems.append({'id': s['id'], 'name': s['name'], 'short': s['short'], 'color': s['color'],
                        'folder': '~/Games/' + s['folder'], 'extensions': s['extensions'],
                        'emulator': emulator_info(s),
                        'count': sum(1 for g in games if g['system'] == s['id'] and not g['hidden'])})
    return {'systems': systems, 'games': games, 'scanned': LIBRARY.scanned, 'covers': Covers.status}


# ── Artwork download (libretro thumbnail server) ─────────────────────────────

class LinkParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = []

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get('href') or ''
        if tag == 'a' and href.endswith('.png'):
            self.names.append(urllib.parse.unquote(href)[:-4])


def name_tokens(name):
    # Cover names carry no accents: "Cámara" has to match "Camara"
    name = ''.join(c for c in unicodedata.normalize('NFKD', name.lower()) if not unicodedata.combining(c))
    name = re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', name)
    return set(re.findall(r'[a-z0-9]+', name.replace('&', ' '))) - {'the', 'and', 'a', 'of'}


class Covers:
    status = {'running': False, 'done': 0, 'total': 0, 'found': 0, 'error': None}
    base = 'https://thumbnails.libretro.com/'
    lock = threading.Lock()
    again = False  # asked for while a run was going: games added meanwhile need another pass

    @classmethod
    def start(cls):
        with cls.lock:
            cls.again = True
            if cls.status['running']:
                return
            cls.status = dict(cls.status, running=True)
        threading.Thread(target=cls.run, daemon=True).start()

    @classmethod
    def fetch(cls, url, timeout=20):
        req = urllib.request.Request(url, headers={'User-Agent': 'PAIStation/' + VERSION})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    @classmethod
    def index(cls, system):
        cache = CACHE / ('libretro-%s.json' % system['id'])
        if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
            return json.loads(cache.read_text(encoding='utf-8'))
        parser = LinkParser()
        url = cls.base + urllib.parse.quote(system['libretro']) + '/Named_Boxarts/'
        parser.feed(cls.fetch(url, timeout=60).decode('utf-8', 'replace'))
        cache.write_text(json.dumps(parser.names), encoding='utf-8')
        return parser.names

    @staticmethod
    def match(names, game):
        want = name_tokens(game['title'])
        if not want:
            return None
        prefer = {'Europe': 'Europe', 'USA': 'USA', 'Japan': 'Japan'}
        region = next((v for k, v in prefer.items() if (game.get('region') or '').startswith(k)), None)
        best, best_score = None, 0
        for name in names:
            have = name_tokens(name)
            score = len(want & have) / len(want | have)
            if region and region in name:
                score += 0.05
            if re.search(r'\((Beta|Demo|Proto|Sample)', name):
                score -= 0.1
            if score > best_score:
                best, best_score = name, score
        return best if best_score >= 0.75 else None

    @classmethod
    def run(cls):
        while True:
            with cls.lock:
                if not cls.again:
                    cls.status['running'] = False
                    return
                cls.again = False
            cls.run_once()

    @classmethod
    def run_once(cls):
        cls.status = {'running': True, 'done': 0, 'total': 0, 'found': 0, 'error': None}
        if Dats.fetch_missing():  # exact names first: they are the cover server's file names
            LIBRARY.scan()
        missing = [g for g in LIBRARY.snapshot() if not art_path(g, 'boxart')]
        cls.status['total'] = len(missing)
        try:
            for game in missing:
                system = SYSTEM[game['system']]
                names = cls.index(system)
                exact = re.sub(r'[&*/:`<>?\\|"]', '_', game.get('dat_name') or '')
                name = exact if exact in names else cls.match(names, game)
                if name:
                    for kind, suffix in (('Named_Boxarts', ''), ('Named_Snaps', '.snap'), ('Named_Titles', '.title')):
                        url = '%s%s/%s/%s.png' % (cls.base, urllib.parse.quote(system['libretro']), kind,
                                                  urllib.parse.quote(name))
                        try:
                            (COVERS / (game['art_key'] + suffix + '.png')).write_bytes(cls.fetch(url))
                        except OSError:
                            pass
                    cls.status['found'] += 1
                cls.status['done'] += 1
        except OSError as e:
            cls.status['error'] = tr('No connection with the cover server (%s)', getattr(e, 'reason', e))
        log('covers: %s' % cls.status)


# ── Controls: per-emulator mappings and the input translator ────────────────
#
# The console's controls have positional names (the face buttons print Nintendo-style labels:
# north X, west Y, east A, south B). The Pico 2 firmware reports them as a standard Linux
# gamepad (BTN_SOUTH…BTN_THUMBR, D-pad on the hat, sticks X/Y RX/RY, triggers Z/RZ).

CONTROLS_FILE = DATA / 'controls.json'
DEVICE_CONTROLS = ['up', 'down', 'left', 'right', 'south', 'east', 'west', 'north',
                   'l1', 'r1', 'l2', 'r2', 'l3', 'r3', 'select', 'start', 'home']
# What each emulator calls every control of the console. North and west look swapped for SDL on
# purpose: Linux's BTN_NORTH shares its code with BTN_X, which SDL reads as the left button.
_SDL_COMMON = {'l1': 'LeftShoulder', 'r1': 'RightShoulder', 'l2': '+LeftTrigger', 'r2': '+RightTrigger',
               'l3': 'LeftStick', 'r3': 'RightStick', 'select': 'Back', 'start': 'Start', 'home': 'Guide',
               'up': 'DPadUp', 'down': 'DPadDown', 'left': 'DPadLeft', 'right': 'DPadRight'}
SDL_NAMES = {
    # PCSX2 2.x rejects the older 'A', 'B', 'X', 'Y' for the face buttons
    'pcsx2': dict(_SDL_COMMON, south='FaceSouth', east='FaceEast', west='FaceNorth', north='FaceWest'),
    'duckstation': dict(_SDL_COMMON, south='A', east='B', west='Y', north='X'),
}
# mupen64plus reads the raw joystick: SDL numbers buttons in key code order, the D-pad is hat 0.
# The triggers are buttons and also axes (Z, RZ), so a second action can still take them.
MUPEN_TOKENS = {'south': ['button(0)'], 'east': ['button(1)'], 'north': ['button(2)'], 'west': ['button(3)'],
                'l1': ['button(4)'], 'r1': ['button(5)'], 'l2': ['button(6)', 'axis(2+)'], 'r2': ['button(7)', 'axis(5+)'],
                'select': ['button(8)'], 'start': ['button(9)'], 'l3': ['button(11)'], 'r3': ['button(12)'],
                'up': ['hat(0 Up)'], 'down': ['hat(0 Down)'], 'left': ['hat(0 Left)'], 'right': ['hat(0 Right)']}
# Dolphin's evdev backend uses the kernel's names (BTN_ dropped); the hat is its axes 6 and 7
DOLPHIN_NAMES = {'south': 'SOUTH', 'east': 'EAST', 'north': 'NORTH', 'west': 'WEST', 'l1': 'TL', 'r1': 'TR',
                 'l2': 'TL2', 'r2': 'TR2', 'select': 'SELECT', 'start': 'START', 'l3': 'THUMBL', 'r3': 'THUMBR',
                 'up': '`Axis 7-`', 'down': '`Axis 7+`', 'left': '`Axis 6-`', 'right': '`Axis 6+`'}
EV_BUTTONS = {0x130: 'south', 0x131: 'east', 0x133: 'north', 0x134: 'west', 0x136: 'l1', 0x137: 'r1',
              0x138: 'l2', 0x139: 'r2', 0x13a: 'select', 0x13b: 'start', 0x13c: 'home', 0x13d: 'l3', 0x13e: 'r3',
              0x220: 'up', 0x221: 'down', 0x222: 'left', 0x223: 'right'}
KEYS = {'KEY_ESC': 1, 'KEY_BACKSPACE': 14, 'KEY_TAB': 15, 'KEY_Q': 16, 'KEY_W': 17, 'KEY_E': 18, 'KEY_R': 19, 'KEY_Y': 21, 'KEY_P': 25,
        'KEY_ENTER': 28, 'KEY_LEFTCTRL': 29, 'KEY_A': 30, 'KEY_S': 31, 'KEY_F': 33, 'KEY_GRAVE': 41, 'KEY_LEFTSHIFT': 42,
        'KEY_Z': 44, 'KEY_X': 45, 'KEY_UP': 103, 'KEY_LEFT': 105, 'KEY_RIGHT': 106, 'KEY_DOWN': 108,
        'KEY_F11': 87, 'KEY_F12': 88, **{'KEY_F%d' % n: 58 + n for n in range(1, 11)}}
# Qt key codes, as melonDS and mGBA store their keyboard mapping
QT_KEYS = {'KEY_X': 0x58, 'KEY_Z': 0x5A, 'KEY_S': 0x53, 'KEY_A': 0x41, 'KEY_Q': 0x51, 'KEY_W': 0x57,
           'KEY_ENTER': 0x01000004, 'KEY_BACKSPACE': 0x01000003, 'KEY_UP': 0x01000013, 'KEY_DOWN': 0x01000015,
           'KEY_LEFT': 0x01000012, 'KEY_RIGHT': 0x01000014, **{'KEY_F%d' % n: 0x0100002F + n for n in range(1, 11)}}


class Controls:
    lock = threading.Lock()
    try:
        data = json.loads(CONTROLS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}

    @staticmethod
    def spec(system):
        return system['emulator'].get('controls')

    @classmethod
    def mapping(cls, system):
        spec, saved = cls.spec(system), cls.data.get(system['id'], {})
        out = {}
        for slot in ('buttons', 'combos'):
            merged = dict(spec['defaults'].get(slot, {}), **saved.get(slot, {}))
            out[slot] = {k: v for k, v in merged.items() if k in DEVICE_CONTROLS and k != 'home' and v}
        return out

    @classmethod
    def save(cls):
        tmp = CONTROLS_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(cls.data, indent=1), encoding='utf-8')
        tmp.replace(CONTROLS_FILE)

    @classmethod
    def set(cls, system, slot, control, action):
        spec = cls.spec(system)
        allowed = {s['id'] for s in spec['specials']} | ({b['id'] for b in spec['buttons']} if slot == 'buttons' else set())
        if slot not in ('buttons', 'combos') or control not in DEVICE_CONTROLS or control == 'home':
            raise ValueError(tr('Invalid control'))
        if action and action not in allowed:
            raise ValueError(tr('Invalid action'))
        with cls.lock:
            cls.data.setdefault(system['id'], {}).setdefault(slot, {})[control] = action or ''
            cls.save()

    @classmethod
    def reset(cls, system):
        with cls.lock:
            cls.data.pop(system['id'], None)
            cls.save()

    @classmethod
    def payload(cls):
        systems = []
        for s in SYSTEMS:
            spec = cls.spec(s)
            if not spec:
                continue
            systems.append({'id': s['id'], 'name': s['name'], 'short': s['short'], 'color': s['color'],
                            'emulator': s['emulator']['name'], 'input': spec['input'],
                            'buttons': [{'id': b['id'], 'label': b['label']} for b in spec['buttons']],
                            'specials': [{'id': b['id'], 'label': b['label']} for b in spec['specials']],
                            'map': cls.mapping(s)})
        return {'device': DEVICE_CONTROLS, 'systems': systems}


def apply_preset(system):
    """Settings the console relies on (full screen, no first-run dialogs, its hotkeys), set before every game."""
    for block in system['emulator'].get('preset', []):
        if block.get('arch', ARCH) != ARCH:
            continue
        path = Path(expand(block['file'], system))
        for section, values in block['values'].items():
            ini_set_many(path, section, {k: expand(v, system) for k, v in values.items()})


def apply_controls(system):
    """Write the system's mapping into its emulator's own configuration before a game starts."""
    spec = Controls.spec(system)
    if not spec:
        return
    mapping = Controls.mapping(system)
    path = Path(expand(spec['file'], system))

    def controls_for(action):
        return [c for c, a in mapping['buttons'].items() if a == action]
    if spec['input'] == 'sdl':
        # PCSX2/DuckStation INI: each pad button lists its SDL bindings; keyboard bindings are kept
        names, fixed = SDL_NAMES[spec['names']], spec.get('fixed', {})
        pad_keys = {b['config'] for b in spec['buttons']} | set(fixed)
        wanted = {b['config']: ['SDL-0/' + names[c] for c in controls_for(b['id'])] for b in spec['buttons']}
        for key, value in fixed.items():
            wanted.setdefault(key, []).append('SDL-0/' + value)

        def edit_pad(body):
            out = []
            for line in body:
                key, _, value = (p.strip() for p in line.partition('='))
                if key in pad_keys and value.startswith('SDL-0/'):
                    continue
                out.append(line)
                if key in wanted:
                    out.extend('%s = %s' % (key, v) for v in wanted.pop(key))
            out.extend('%s = %s' % (k, v) for k, vs in wanted.items() for v in vs)
            return out
        ini_edit(path, spec['section'], edit_pad)
        if spec.get('player2'):
            # A second controller (a phone, say) is player 2 with the same mapping; the keyboard stays player 1's
            pad1 = []
            ini_edit(path, spec['section'], lambda body: pad1.extend(body) or body)
            ini_edit(path, spec['player2'], lambda body: [l.replace('SDL-0/', 'SDL-1/') for l in pad1
                                                          if 'Keyboard/' not in l and l.strip()])
        # The special button is a modifier handled by the translator, never a hotkey on its own
        ini_edit(path, 'Hotkeys', lambda body: [l for l in body if 'SDL-0/Guide' not in l])
    elif spec['input'] == 'keyboard':
        # Keyboard-driven emulator (melonDS, mGBA): the translator types these keys
        actions = [a for a in spec['buttons'] + spec['specials'] if a.get('config')]
        ini_set_many(path, spec['section'], {a['config']: QT_KEYS[a['key']] for a in actions})
        if spec.get('joystick_section'):  # and the gamepad itself is ignored
            ini_set_many(path, spec['joystick_section'], {a['config']: -1 for a in actions})
    elif spec['input'] == 'mupen':
        # One binding of each kind (button, axis, hat) per N64 control: a second console control
        # mapped to the same one uses another kind if it has it. The sticks are fixed.
        values = {}
        for b in spec['buttons']:
            mapped = [MUPEN_TOKENS[c] for c in controls_for(b['id']) if c in MUPEN_TOKENS]
            fixed = [spec['fixed'][b['config']]] if b['config'] in spec['fixed'] else []
            candidates = [t[0] for t in mapped] + fixed + [alt for t in mapped for alt in t[1:]]
            tokens = []
            for token in candidates:
                if token.split('(')[0] not in [t.split('(')[0] for t in tokens]:
                    tokens.append(token)
            values[b['config']] = '"%s"' % ' '.join(tokens)
        for key, token in spec['fixed'].items():
            values.setdefault(key, '"%s"' % token)
        order = [index for index, _ in players()] or [0]
        for n, section in enumerate(spec['sections']):
            device = order[n] if n < len(order) else n
            ini_set_many(path, section, dict(values, version='2.000000', mode='0', device=str(device), name='""',
                                             plugged='True' if n < len(order) else 'False', plugin='2', mouse='False'))
    elif spec['input'] == 'dolphin':
        # Each connected controller is one GameCube pad, by its evdev name (two with the same name: /0/, /1/)
        values = {b['config']: ' | '.join(DOLPHIN_NAMES[c] for c in controls_for(b['id']) if c in DOLPHIN_NAMES)
                  for b in spec['buttons']}
        values.update(spec['fixed'])
        names = [name for _, name in gamepads()]
        connected = players()[:len(spec['sections'])]
        for section, (index, name) in zip(spec['sections'], connected):
            ini_set_many(path, section, dict(values, Device='evdev/%d/%s' % (names[:index].count(name), name)))
        ini_set_many(path.with_name('Dolphin.ini'), 'Core',
                     {'SIDevice%d' % n: '6' if n < max(1, len(connected)) else '0' for n in range(4)})


UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT = 0x40045564, 0x40045565, 0x40045567
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
EVENT = struct.Struct('llHHi')
PAD_BUTTONS = {name: code for code, name in EV_BUTTONS.items() if code < 0x200}
PAD_AXES = {0x00: (-32768, 32767), 0x01: (-32768, 32767), 0x02: (0, 1023), 0x03: (-32768, 32767),
            0x04: (-32768, 32767), 0x05: (0, 1023), 0x10: (-1, 1), 0x11: (-1, 1)}
DPAD = ('up', 'down', 'left', 'right')


class VirtualKeyboard:
    def __init__(self):
        self.fd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, 1)
        for code in set(KEYS.values()):
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
        os.write(self.fd, struct.pack('80s4HI64i64i64i64i', b'PAIStation teclado virtual', 0x06, 0x1209, 0x5042, 1, 0,
                                      *([0] * 256)))
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(0.5)  # give the compositor time to add the keyboard

    def key(self, code, down):
        os.write(self.fd, EVENT.pack(0, 0, 1, code, 1 if down else 0) + EVENT.pack(0, 0, 0, 0, 0))

    def close(self):
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


class VirtualGamepad:
    """A controller that reports exactly what the console's own one will (see CONTROLS.md): standard
    Linux gamepad buttons, D-pad on the hat, sticks on X/Y and RX/RY, triggers on Z/RZ plus their
    digital button. Phones used as controllers are one of these, and so is setup/virtual_gamepad.py."""

    def __init__(self, name, product=0x5041):
        self.fd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, 1)
        for code in PAD_BUTTONS.values():
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, 3)
        lo, hi = [0] * 64, [0] * 64
        for code, (a, b) in PAD_AXES.items():
            fcntl.ioctl(self.fd, UI_SET_ABSBIT, code)
            lo[code], hi[code] = a, b
        os.write(self.fd, struct.pack('80s4HI64i64i64i64i', name.encode()[:79], 0x03, 0x1209, product, 1, 0,
                                      *hi, *lo, *([0] * 128)))
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        self.dpad = set()

    def emit(self, *events):
        """Write (type, code, value) events as one report."""
        os.write(self.fd, b''.join(EVENT.pack(0, 0, *e) for e in events) + EVENT.pack(0, 0, 0, 0, 0))

    def button(self, name, down):
        if name in DPAD:
            (self.dpad.add if down else self.dpad.discard)(name)
            d = self.dpad
            self.emit((3, 0x10, ('right' in d) - ('left' in d)), (3, 0x11, ('down' in d) - ('up' in d)))
        elif name in ('l2', 'r2'):
            self.trigger(name, 1.0 if down else 0.0)
        elif name in PAD_BUTTONS:
            self.emit((1, PAD_BUTTONS[name], int(down)))

    def trigger(self, name, value):
        """Analog pull from 0 to 1; the digital button goes down past half travel."""
        self.emit((3, 0x02 if name == 'l2' else 0x05, round(max(0.0, min(1.0, value)) * 1023)),
                  (1, PAD_BUTTONS[name], int(value >= 0.5)))

    def stick(self, side, x, y):
        ax, ay = (0x00, 0x01) if side == 'l' else (0x03, 0x04)
        self.emit(*((3, axis, round(max(-1.0, min(1.0, v)) * 32767)) for axis, v in ((ax, x), (ay, y))))

    def release(self):
        self.dpad.clear()
        self.emit(*((1, c, 0) for c in PAD_BUTTONS.values()), *((3, c, 0) for c in PAD_AXES))

    def close(self):
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


def gamepads():
    """(event device, name) of every controller connected: the console's own, phones, anything plugged in.
    In the kernel's order, which is also the order SDL and Dolphin number them."""
    try:
        blocks = Path('/proc/bus/input/devices').read_text().split('\n\n')
    except OSError:
        return []
    pads = []
    for block in blocks:
        name = re.search(r'N: Name="([^"]*)"', block)
        handler = re.search(r'H: Handlers=.*?\b(event\d+)', block)
        if handler and re.search(r'H: Handlers=.*\bjs\d+', block) and name and 'teclado virtual' not in name.group(1):
            pads.append(('/dev/input/' + handler.group(1), name.group(1)))
    return pads


def find_gamepads():
    return [path for path, _ in gamepads()]


def players():
    """(index in kernel order, name) of each controller in player order: the console's own first,
    then phones (which keep their controller a minute after they drop) and anything else."""
    pads = [(i, name) for i, (_, name) in enumerate(gamepads())]
    return sorted(pads, key=lambda p: (not re.search(r'PAIStation|Pico', p[1]) or 'phone' in p[1], p[0]))


# In the pause menu the controllers drive the interface through the keys it knows (app.js KEYS)
MENU_KEYS = {'up': 'KEY_UP', 'down': 'KEY_DOWN', 'left': 'KEY_LEFT', 'right': 'KEY_RIGHT', 'east': 'KEY_ENTER',
             'south': 'KEY_ESC', 'north': 'KEY_X', 'west': 'KEY_Y', 'l1': 'KEY_Q', 'r1': 'KEY_E', 'start': 'KEY_S'}
EVIOCGRAB = 0x40044590


class InputBridge(threading.Thread):
    """While a game runs, turns the console's controllers into the emulator's shortcuts.

    Special button + another button runs the profile's combination (lid, microphone, save state…)
    by typing the emulator's own hotkey on a virtual keyboard. Emulators driven by keyboard
    (melonDS) get every button this way, so a combination never leaks into the game.
    Every controller is read, also the ones connected mid-game (a phone joining, say).
    The special button pressed alone opens the console's pause menu (and closes it). While it is
    open the controllers are grabbed (nothing else reads them, so nothing piles up for the stopped
    emulator to read when it continues) and drive the interface as arrow keys, Enter and Esc.
    """
    ALONE = 0.8  # seconds: a longer press of the special button alone is not a pause

    def __init__(self, system):
        super().__init__(daemon=True)
        self.system = system
        spec = Controls.spec(system)
        self.keyboard = spec['input'] == 'keyboard'
        self.actions = {a['id']: a for a in spec['buttons'] + spec['specials']}
        self.specials = {a['id'] for a in spec['specials']}
        self.reload()
        self.menu = False
        self.stopped = threading.Event()
        self.pads = {}  # open device → its state
        self.keys = {}  # virtual key → how many buttons hold it down
        self.kb = None

    def stop(self):
        self.stopped.set()

    def reload(self):
        mapping = Controls.mapping(self.system)
        self.buttons, self.combos = mapping['buttons'], mapping['combos']

    def release_all(self):
        for pad in list(self.pads.values()):
            for action in pad['held'].values():
                self.fire(action, False)
            pad['held'].clear()

    def set_menu(self, on):
        """Controllers to the pause menu (grabbed) or back to the game."""
        self.menu = on
        for fd, pad in list(self.pads.items()):
            self.grab(fd, on)
            for key in pad.pop('menu_keys', set()):
                self.kb.key(KEYS[key], False)

    @staticmethod
    def grab(fd, on):
        try:
            fcntl.ioctl(fd, EVIOCGRAB, 1 if on else 0)
        except OSError:
            pass

    def tap(self, action):
        if self.kb:
            self.fire(action, True)
            time.sleep(0.1)
            self.fire(action, False)

    def run(self):
        try:
            self.kb = VirtualKeyboard()
        except OSError as e:
            log('controls: no virtual keyboard (%s)' % e)
            return
        looked = 0
        try:
            while not self.stopped.is_set():
                if time.monotonic() - looked > 1:
                    looked = time.monotonic()
                    self.open_new()
                if not self.pads:
                    self.stopped.wait(0.2)
                    continue
                for fd in select.select(list(self.pads), [], [], 0.2)[0]:
                    self.read(fd)
        finally:
            for fd in list(self.pads):
                self.drop(fd)
            self.kb.close()

    def open_new(self):
        known = {pad['path'] for pad in self.pads.values()}
        for path in find_gamepads():
            if path in known:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            triggers, stick = {}, {}
            for code in (0x00, 0x01, 0x02, 0x05):  # left stick (for the menu); analog triggers: pressed past half travel
                try:
                    info = struct.unpack('6i', fcntl.ioctl(fd, 0x80184540 + code, bytes(24)))
                except OSError:
                    continue
                middle, half = info[1] + (info[2] - info[1]) / 2, (info[2] - info[1]) / 2
                if code in (0x02, 0x05):
                    triggers[code] = [middle, False]
                else:
                    stick[code] = [middle, half * 0.6, 0]
            self.pads[fd] = {'path': path, 'hat': {0x10: 0, 0x11: 0}, 'triggers': triggers, 'stick': stick,
                             'home': False, 'held': {}}
            if self.menu:
                self.grab(fd, True)
            log('controls: reading', path)

    def drop(self, fd):
        pad = self.pads.pop(fd)
        for action in pad['held'].values():
            self.fire(action, False)
        os.close(fd)

    def read(self, fd):
        pad = self.pads[fd]
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            return self.drop(fd)  # controller unplugged, phone gone
        hat, triggers = pad['hat'], pad['triggers']
        for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _, _, typ, code, value = EVENT.unpack_from(data, i)
            if typ == 1 and code in EV_BUTTONS:
                self.control(pad, EV_BUTTONS[code], value != 0)
            elif typ == 3 and code in hat:
                neg, pos = ('left', 'right') if code == 0x10 else ('up', 'down')
                old, hat[code] = hat[code], value
                if old != value:
                    if old:
                        self.control(pad, neg if old < 0 else pos, False)
                    if value:
                        self.control(pad, neg if value < 0 else pos, True)
            elif typ == 3 and code in pad['stick'] and self.menu:
                middle, dead, old = pad['stick'][code]
                now = -1 if value < middle - dead else 1 if value > middle + dead else 0
                if now != old:
                    pad['stick'][code][2] = now
                    neg, pos = ('left', 'right') if code == 0x00 else ('up', 'down')
                    if old:
                        self.control(pad, neg if old < 0 else pos, False)
                    if now:
                        self.control(pad, neg if now < 0 else pos, True)
            elif typ == 3 and code in triggers:
                down = value > triggers[code][0]
                if down != triggers[code][1]:
                    triggers[code][1] = down
                    self.control(pad, 'l2' if code == 0x02 else 'r2', down)

    def control(self, pad, name, down):
        if name == 'home':
            pad['home'] = down
            if down:
                pad['alone'] = time.monotonic()
            elif pad.get('alone') and time.monotonic() - pad['alone'] < self.ALONE:
                pad['alone'] = None
                threading.Thread(target=RUNNER.resume if RUNNER.paused is not None else self.pause, daemon=True).start()
            return
        if down:
            pad['alone'] = None  # a combination, not a pause
        if self.menu:
            key = MENU_KEYS.get(name)
            keys = pad.setdefault('menu_keys', set())
            if key and down != (key in keys):
                (keys.add if down else keys.discard)(key)
                self.kb.key(KEYS[key], down)
            return
        if RUNNER.paused is not None:
            return
        if down and name not in pad['held']:  # triggers report both their button and their axis
            action = self.combos.get(name) if pad['home'] else None
            if not action:
                plain = self.buttons.get(name)
                action = plain if plain and (self.keyboard or plain in self.specials) else None
            if action:
                pad['held'][name] = action
                self.fire(action, True)
        elif not down and name in pad['held']:
            self.fire(pad['held'].pop(name), False)

    def pause(self):
        self.release_all()  # a key left down would go to the interface
        RUNNER.pause()

    def fire(self, action, down):
        if action == 'quit':
            if down:
                threading.Thread(target=RUNNER.quit, daemon=True).start()
            return
        # A shortcut can need a modifier ("KEY_LEFTSHIFT+KEY_F1"): pressed in order, released backwards,
        # with a moment in between, or Dolphin sees both at once and takes it for plain F1 (load, not save)
        keys = [KEYS[k] for k in (self.actions.get(action, {}).get('key') or '').split('+') if k in KEYS]
        for n, key in enumerate(keys if down else reversed(keys)):
            if n:
                time.sleep(0.05)
            count = max(0, self.keys.get(key, 0) + (1 if down else -1))
            self.keys[key] = count
            if count == (1 if down else 0):  # two controllers on the same key: first press, last release
                self.kb.key(key, down)


# ── Emulator process ─────────────────────────────────────────────────────────

class Adopted:
    """An emulator a previous run of this server left running (restarted mid-game): not our child,
    so it is watched through /proc instead of waited for."""

    def __init__(self, pid):
        self.pid = pid
        self.returncode = None

    def poll(self):
        if self.returncode is None:
            try:
                if Path('/proc/%d/stat' % self.pid).read_text().rsplit(')', 1)[1].split()[0] == 'Z':
                    self.returncode = 0
            except OSError:
                self.returncode = 0
        return self.returncode

    def wait(self, timeout=None):
        end = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if end is not None and time.monotonic() > end:
                raise subprocess.TimeoutExpired('emulator', timeout)
            time.sleep(0.25)
        return self.returncode


def orphan_emulator():
    """(pid, game, start time) of an emulator still running a library game in its own session, if any."""
    games = {g['path']: g for g in LIBRARY.snapshot()}
    for d in Path('/proc').iterdir():
        if not d.name.isdigit():
            continue
        pid = int(d.name)
        try:
            if os.getsid(pid) != pid or d.stat().st_uid != os.getuid():
                continue
            args = [a.decode(errors='replace') for a in (d / 'cmdline').read_bytes().split(b'\0') if a]
            ticks = int((d / 'stat').read_text().rsplit(')', 1)[1].split()[19])
        except (OSError, ValueError, IndexError):
            continue
        game = next((games[a] for a in args if a in games), None)
        if game and args[0].startswith(str(EMULATORS)):
            boot = int(re.search(r'btime (\d+)', Path('/proc/stat').read_text()).group(1))
            return pid, game, boot + ticks / os.sysconf('SC_CLK_TCK')
    return None


class Windows:
    """Bring the console's interface or the game to the front, for the pause menu. Emulators open full
    screen over the interface; nothing else needs to move windows. wlroots compositors (labwc on the
    Pi, sway, Wayfire) through wlrctl, X11 desktops through wmctrl. GNOME and KDE on Wayland let no
    program do it, so the pause is not available there."""

    @staticmethod
    def wlr():
        return bool(os.environ.get('WAYLAND_DISPLAY')) and shutil.which('wlrctl')

    @classmethod
    def toplevels(cls):
        """[{id, title, pid}] of the open windows, or None when they cannot be moved."""
        if cls.wlr():
            r = subprocess.run(['wlrctl', 'toplevel', 'list'], capture_output=True, text=True, timeout=3, env=session_env())
            if r.returncode:
                return None
            return [{'id': 'app_id:' + a, 'title': t, 'pid': None}
                    for a, t in (line.split(': ', 1) for line in r.stdout.splitlines() if ': ' in line)]
        if not os.environ.get('WAYLAND_DISPLAY') and shutil.which('wmctrl'):
            r = subprocess.run(['wmctrl', '-lp'], capture_output=True, text=True, timeout=3)
            if r.returncode:
                return None
            wins = []
            for line in r.stdout.splitlines():
                f = line.split(None, 4)
                if len(f) == 5:
                    wins.append({'id': f[0], 'title': f[4], 'pid': int(f[2]) if f[2].isdigit() else None})
            return wins
        return None

    @staticmethod
    def kiosk(wins):
        return next((w for w in wins if w['title'].startswith('PAIStation')), None)

    @classmethod
    def game(cls, wins, pgid):
        """The emulator's window: by process (X11), else the one with the focus (the game being played)."""
        others = [w for w in wins if not w['title'].startswith('PAIStation')]
        for w in others:
            try:
                if w['pid'] and os.getpgid(w['pid']) == pgid:
                    return w
            except OSError:
                pass
        if cls.wlr():
            for w in others:
                if subprocess.run(['wlrctl', 'toplevel', 'find', w['id'], 'state:focused'], capture_output=True,
                                  timeout=3, env=session_env()).returncode == 0:
                    return w
        return others[0] if others else None

    @classmethod
    def focus(cls, win):
        if not win:
            return False
        cmd = ['wlrctl', 'toplevel', 'focus', win['id']] if cls.wlr() else ['wmctrl', '-i', '-a', win['id']]
        try:
            return subprocess.run(cmd, capture_output=True, timeout=3, env=session_env()).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False


class Runner:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.game = None
        self.started = None
        self.last = None
        self.bridge = None
        self.paused = None  # the game's window while the pause menu is open

    def running(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return {'id': self.game['id'], 'title': self.game['title'], 'since': int(self.started),
                        'paused': self.paused is not None}
        return None

    def pause(self):
        """The console's pause menu: the emulator stops where it is (SIGSTOP to its whole process group)
        and the interface comes to the front."""
        with self.lock:
            proc = self.proc
            if not proc or proc.poll() is not None or self.paused is not None:
                return False
            wins = Windows.toplevels()
            kiosk = Windows.kiosk(wins) if wins else None
            if not kiosk:
                log('pause: cannot bring the interface to the front here')
                return False
            game = Windows.game(wins, proc.pid)
            try:
                os.killpg(proc.pid, signal.SIGSTOP)
            except ProcessLookupError:
                return False
            if not Windows.focus(kiosk):
                os.killpg(proc.pid, signal.SIGCONT)
                log('pause: the interface did not come to the front')
                return False
            self.paused = game or {}
            if self.bridge:
                self.bridge.set_menu(True)
        log('pause: %s (window %s)' % (self.game['title'], (game or {}).get('id')))
        return True

    def resume(self, then=None):
        """Back to the game; `then` is an action to run in it right after (save, load…)."""
        with self.lock:
            proc, game, self.paused = self.proc, self.paused, None
            if game is None or not proc:
                return False
            if self.bridge:
                self.bridge.set_menu(False)
            Windows.focus(game)
            try:
                os.killpg(proc.pid, signal.SIGCONT)
            except ProcessLookupError:
                return False
            bridge = self.bridge
        if bridge:
            bridge.reload()  # the controls may have changed in the pause menu
            if then:
                threading.Timer(0.4, bridge.tap, args=(then,)).start()
        log('resume' + (' then %s' % then if then else ''))
        return True

    def launch(self, game):
        system = SYSTEM[game['system']]
        emu = system['emulator']
        with self.lock:
            if self.proc and self.proc.poll() is None:
                raise RuntimeError(tr('A game is already open'))
            try:
                apply_preset(system)
                apply_bios(system)
                apply_controls(system)
            except (OSError, KeyError) as e:
                log('controls: could not apply mapping (%s)' % e)
            apply_remaster(system)
            cmd = [expand(a, system, game['path']) for a in emu['command']]
            env = dict(os.environ)
            env.setdefault('DISPLAY', ':0')
            env.setdefault('XAUTHORITY', str(HOME / '.Xauthority'))
            env.update({k: expand(v, system) for k, v in emu.get('env', {}).items()})
            gpu = dedicated_gpu()
            if gpu:  # Vulkan lists a laptop's integrated graphics first, and the emulators take the first
                env.setdefault('MESA_VK_DEVICE_SELECT', gpu['id'])
            out = open(LOGS / ('%s.log' % emu['id']), 'w')
            log('launch:', ' '.join(cmd))
            self.proc = subprocess.Popen(cmd, env=env, stdout=out, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, start_new_session=True,
                                         cwd=EMULATORS / emu['dir'])
            self.game, self.started = game, time.time()
            self.watch(system)

    def watch(self, system):
        bridge = InputBridge(system) if Controls.spec(system) else None
        if bridge:
            bridge.start()
        self.bridge, self.paused = bridge, None
        threading.Thread(target=self.wait, args=(self.proc, self.game, self.started, bridge), daemon=True).start()

    def adopt(self):
        """After a restart mid-game, take the emulator that is still running back under control."""
        found = orphan_emulator()
        if not found:
            return
        pid, game, started = found
        try:
            os.killpg(pid, signal.SIGCONT)  # the previous run may have left it paused
        except OSError:
            pass
        with self.lock:
            self.proc, self.game, self.started = Adopted(pid), game, started
            self.watch(SYSTEM[game['system']])
        log('adopted: %s (pid %d)' % (game['title'], pid))

    def wait(self, proc, game, started, bridge=None):
        code = proc.wait()
        if bridge:
            bridge.stop()
        seconds = time.time() - started
        STATE.record_play(game['id'], seconds)
        log('exit: %s code=%s after %ds' % (game['title'], code, seconds))
        with self.lock:
            self.last = {'id': game['id'], 'code': code, 'seconds': int(seconds), 'at': int(time.time())}
            if self.proc is proc:
                self.proc = self.game = self.bridge = self.paused = None

    def quit(self):
        with self.lock:
            proc, game = self.proc, self.game
            if self.paused is not None and proc:
                self.paused = None
                if self.bridge:
                    self.bridge.set_menu(False)
                try:
                    os.killpg(proc.pid, signal.SIGCONT)  # a stopped emulator cannot close
                except ProcessLookupError:
                    pass
        if not proc or proc.poll() is not None:
            return False
        # Each emulator has its own polite way out (melonDS only exits cleanly on SIGINT)
        polite = getattr(signal, SYSTEM[game['system']]['emulator'].get('quit_signal', 'SIGTERM'))
        for sig, grace in ((polite, 6), (signal.SIGKILL, 2)):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                return True
            # The whole group, not only the process started: Flathub's Dolphin runs under bwrap, which may go first
            end = time.monotonic() + grace
            while time.monotonic() < end:
                if proc.poll() is not None and not group_alive(proc.pid):
                    return True
                time.sleep(0.2)
        return True


def group_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


RUNNER = Runner()


class TouchPause(threading.Thread):
    """Three fingers held on the touchscreen for a second and a half open the pause menu.

    Reads the touchscreen directly (the user is in the 'input' group), so it works even
    while the emulator owns the screen. Only acts when a game is running.
    """
    HOLD = 1.5

    def __init__(self):
        super().__init__(daemon=True)

    @staticmethod
    def device():
        try:
            blocks = Path('/proc/bus/input/devices').read_text().split('\n\n')
        except OSError:
            return None
        for block in blocks:
            if re.search(r'N: Name=".*(Touch|Goodix|ft5x06)', block, re.I):
                m = re.search(r'H: Handlers=.*?\b(event\d+)', block)
                if m:
                    return '/dev/input/' + m.group(1)
        return None

    def run(self):
        path = self.device()
        if not path:
            log('touch: no touchscreen found')
            return
        log('touch: watching', path)
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        size = struct.calcsize('llHHi')
        slots, slot, since, fired = set(), 0, None, False
        while True:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if ready:
                try:
                    data = os.read(fd, size * 64)
                except BlockingIOError:
                    data = b''
                for i in range(0, len(data) - size + 1, size):
                    _, _, typ, code, value = struct.unpack('llHHi', data[i:i + size])
                    if typ == 3 and code == 0x2f:      # ABS_MT_SLOT
                        slot = value
                    elif typ == 3 and code == 0x39:    # ABS_MT_TRACKING_ID
                        if value < 0:
                            slots.discard(slot)
                        else:
                            slots.add(slot)
            if len(slots) >= 3:
                since = since or time.monotonic()
                if not fired and time.monotonic() - since >= self.HOLD and RUNNER.running() and RUNNER.paused is None:
                    log('touch: three-finger hold, pausing')
                    fired = True
                    if RUNNER.bridge:
                        RUNNER.bridge.release_all()
                    threading.Thread(target=RUNNER.pause, daemon=True).start()
            else:
                since, fired = None, False


# ── Wi-Fi (NetworkManager) ───────────────────────────────────────────────────

def nmcli(*args, timeout=15):
    try:
        r = subprocess.run(['nmcli', *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except subprocess.TimeoutExpired:
        return 1, '', 'Tiempo de espera agotado'
    except OSError as e:
        return 1, '', str(e)


def nm_fields(line):
    """Split one line of `nmcli -t` output (':' separated, '\\:' escaped)."""
    return [p.replace('\\:', ':').replace('\\\\', '\\') for p in re.split(r'(?<!\\):', line)]


def nm_error(text):
    if re.search(r'Secrets were required|password.*(wrong|incorrect)|802-1x|supplicant', text, re.I):
        return tr('Could not get in: check the password (and the user)')
    if re.search(r'No network with SSID', text, re.I):
        return tr('That network cannot be found')
    return text.replace('Error: ', '') or tr('Could not connect')


class Wifi:
    lock = threading.Lock()
    networks = []
    scanned = 0
    scanning = False
    job = None  # {ssid, running, ok, error}

    @classmethod
    def known(cls):
        _, out, _ = nmcli('-t', '-f', 'NAME,TYPE', 'connection', 'show')
        return {f[0] for f in map(nm_fields, out.splitlines()) if len(f) > 1 and f[1] == '802-11-wireless'}

    @classmethod
    def scan(cls):
        cls.scanning = True
        try:
            _, out, _ = nmcli('-t', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list', '--rescan', 'yes', timeout=25)
            best = {}
            for f in map(nm_fields, out.splitlines()):
                if len(f) < 4 or not f[1]:
                    continue
                net = {'ssid': f[1], 'signal': int(f[2] or 0), 'security': f[3].strip(), 'active': f[0] == '*'}
                prev = best.get(net['ssid'])
                if not prev or net['active'] or (net['signal'] > prev['signal'] and not prev['active']):
                    best[net['ssid']] = net
            with cls.lock:
                cls.networks, cls.scanned = list(best.values()), time.time()
        finally:
            cls.scanning = False

    @classmethod
    def state(cls, rescan=False):
        if (rescan or time.time() - cls.scanned > 60) and not cls.scanning:
            threading.Thread(target=cls.scan, daemon=True).start()
        _, radio, _ = nmcli('radio', 'wifi')
        _, conn, _ = nmcli('-t', '-f', 'CONNECTIVITY', 'general')
        known = cls.known()
        with cls.lock:
            nets = [dict(n, known=n['ssid'] in known) for n in cls.networks]
        nets.sort(key=lambda n: (not n['active'], not n['known'], -n['signal']))
        current = next((n for n in nets if n['active']), None)
        return {'enabled': radio == 'enabled', 'scanning': cls.scanning, 'networks': nets, 'current': current,
                'address': ip_addresses().get(wifi_device()), 'connectivity': conn or None, 'job': cls.job,
                'saved': sorted(known)}

    @classmethod
    def connect(cls, ssid, password=None, identity=None):
        if cls.job and cls.job['running']:
            raise RuntimeError(tr('Already connecting to %s', cls.job['ssid']))
        cls.job = {'ssid': ssid, 'running': True, 'ok': None, 'error': None}
        threading.Thread(target=cls._connect, args=(ssid, password, identity), daemon=True).start()

    @classmethod
    def _connect(cls, ssid, password, identity):
        known = ssid in cls.known()
        if identity:
            # WPA2-Enterprise (eduroam and similar): PEAP + MSCHAPv2 with user and password
            nmcli('connection', 'delete', 'id', ssid)
            rc, _, err = nmcli('connection', 'add', 'type', 'wifi', 'ifname', wifi_device(), 'con-name', ssid, 'ssid', ssid,
                               'wifi-sec.key-mgmt', 'wpa-eap', '802-1x.eap', 'peap', '802-1x.phase2-auth', 'mschapv2',
                               '802-1x.identity', identity, '802-1x.password', password or '')
            if rc == 0:
                rc, _, err = nmcli('--wait', '40', 'connection', 'up', 'id', ssid, timeout=50)
        elif known and password is None:
            rc, _, err = nmcli('--wait', '40', 'connection', 'up', 'id', ssid, timeout=50)
        else:
            if known:
                nmcli('connection', 'delete', 'id', ssid)
            args = ['--wait', '40', 'device', 'wifi', 'connect', ssid, 'ifname', wifi_device()]
            if password:
                args += ['password', password]
            rc, _, err = nmcli(*args, timeout=50)
        if rc != 0 and not known:
            nmcli('connection', 'delete', 'id', ssid)  # don't keep a profile with wrong credentials
        cls.job = {'ssid': ssid, 'running': False, 'ok': rc == 0, 'error': None if rc == 0 else nm_error(err)}
        log('wifi: connect %s -> %s' % (ssid, 'ok' if rc == 0 else err))
        threading.Thread(target=cls.scan, daemon=True).start()


# ── Bluetooth gamepads and headphones (BlueZ) ──────────────────────────────────────────

def btctl(*args, timeout=8, until=None):
    """Run one bluetoothctl command. It waits forever when bluetoothd is not running, hence the timeout.
    With an agent (--agent) it stays open until its timeout, so `until` ends it at the first line that
    gives the command's result."""
    try:
        proc = subprocess.Popen(['bluetoothctl', *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except OSError as e:
        return 1, str(e)
    lines = []
    timer = threading.Timer(timeout + 2, proc.kill)
    timer.start()
    try:
        for line in proc.stdout:
            lines.append(re.sub(r'\x1b\[[0-9;]*m|\x01|\x02', '', line).rstrip())
            if until and until.search(lines[-1]):
                proc.terminate()
                break
        rc = proc.wait()
    finally:
        timer.cancel()
        proc.stdout.close()
    if rc == -signal.SIGKILL:
        return 1, tr('Timed out')
    if until:
        rc = 0 if lines and until.search(lines[-1]) else 1
    return rc, '\n'.join(lines).strip()


BT_RESULT = re.compile(r'successful|Failed|Error|not available')


def bt_fields(text):
    """`bluetoothctl info` / `show` as {field: value} (the first value of repeated fields)."""
    out = {}
    for line in text.splitlines():
        m = re.match(r'\s+([\w .-]+?): (.*)$', line)
        if m:
            out.setdefault(m.group(1), m.group(2).strip())
    return out


GAMEPAD_NAME = re.compile(r'controller|gamepad|joy-?con|8bitdo|dualshock|dualsense|\bpad\b|joystick|xbox|stadia|nimbus', re.I)


class Bluetooth:
    """Pair, connect and forget Bluetooth gamepads and headphones. A paired gamepad is a gamepad like a
    USB one: the emulators and the input bridge see it through the kernel. Headphones become PipeWire's
    sound output when they connect. Only those two kinds are listed: an office has dozens of anonymous
    Bluetooth devices around."""
    lock = threading.Lock()
    devices = {}      # mac -> {mac, name, kind: gamepad|audio|None, paired, connected, battery}
    refreshed = 0
    refreshing = False
    scan_proc = None
    scan_until = 0
    job = None        # {mac, name, action, running, ok, error}

    @staticmethod
    def available():
        return any(Path('/sys/class/bluetooth').glob('hci*')) and run(['systemctl', 'is-active', 'bluetooth']) == 'active'

    @classmethod
    def refresh(cls):
        cls.refreshing = True
        try:
            _, out = btctl('devices')
            found = {}
            for line in out.splitlines():
                m = re.match(r'Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2}) (.*)$', line.strip())
                if not m:
                    continue
                mac, name = m.groups()
                old = cls.devices.get(mac)
                # Devices without a name (their alias is the address) are not worth an `info` call
                if re.fullmatch(r'(?:[0-9A-F]{2}-){5}[0-9A-F]{2}', name) and not (old and old['paired']):
                    continue
                if old and not old['paired'] and old['name'] == name:
                    found[mac] = old  # an unpaired device doesn't change: no need to ask again
                    continue
                _, text = btctl('info', mac)
                f = bt_fields(text)
                battery = re.search(r'\((\d+)\)', f.get('Battery Percentage', ''))
                icon = f.get('Icon', '')
                if (icon in ('input-gaming', 'input-joystick') or f.get('Appearance', '').startswith(('0x03c4', '0x03c3'))
                        or GAMEPAD_NAME.search(name)):
                    kind = 'gamepad'
                elif icon in ('audio-headset', 'audio-headphones', 'audio-card') or 'Audio Sink' in text:
                    kind = 'audio'
                else:
                    kind = None
                found[mac] = {'mac': mac, 'name': f.get('Alias') or name, 'kind': kind, 'paired': f.get('Paired') == 'yes',
                              'connected': f.get('Connected') == 'yes', 'battery': int(battery.group(1)) if battery else None}
            with cls.lock:
                cls.devices, cls.refreshed = found, time.monotonic()
        finally:
            cls.refreshing = False

    @classmethod
    def scanning(cls):
        return bool(cls.scan_proc and cls.scan_proc.poll() is None)

    @classmethod
    def scan(cls, seconds=30):
        if not cls.available() or cls.scanning() or (cls.job and cls.job['running']):
            return
        cls.job = None  # a new search: the last error doesn't matter any more
        try:
            cls.scan_proc = subprocess.Popen(['bluetoothctl', '--timeout', str(seconds), 'scan', 'on'],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            cls.scan_proc = None

    @classmethod
    def stop_scan(cls):
        if cls.scanning():
            cls.scan_proc.terminate()
            try:
                cls.scan_proc.wait(5)
            except subprocess.TimeoutExpired:
                cls.scan_proc.kill()

    @classmethod
    def state(cls):
        if not cls.available():
            return {'available': False}
        if time.monotonic() - cls.refreshed > 1.5 and not cls.refreshing:
            threading.Thread(target=cls.refresh, daemon=True).start()
        _, show = btctl('show', timeout=3)
        with cls.lock:
            pads = [d for d in cls.devices.values() if d['kind'] or d['paired']]
        pads.sort(key=lambda d: (not d['connected'], not d['paired'], d['name'].lower()))
        return {'available': True, 'powered': bt_fields(show).get('Powered') == 'yes', 'scanning': cls.scanning(),
                'devices': pads, 'job': cls.job}

    @classmethod
    def set_powered(cls, on):
        if not on:
            cls.stop_scan()
        rc, out = btctl('power', 'on' if on else 'off')
        if rc and on and 'Blocked' in out:
            run(['rfkill', 'unblock', 'bluetooth'])  # soft-blocked (airplane mode): /dev/rfkill is the seat user's
            rc, out = btctl('power', 'on')
        if rc:
            raise RuntimeError(tr('Could not change Bluetooth: %s', out.splitlines()[-1] if out else tr('permission denied')))
        log('bluetooth: power %s' % ('on' if on else 'off'))

    @classmethod
    def start(cls, action, mac):
        if not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', mac or ''):
            raise RuntimeError(tr('Unknown device'))
        if cls.job and cls.job['running']:
            raise RuntimeError(tr('Already connecting to %s', cls.job['name']))
        name = cls.devices.get(mac, {}).get('name', mac)
        cls.job = {'mac': mac, 'name': name, 'action': action, 'running': True, 'ok': None, 'error': None}
        threading.Thread(target=cls._run, args=(action, mac), daemon=True).start()

    @classmethod
    def _run(cls, action, mac):
        steps = {'pair': [('pair', 40), ('trust', 8), ('connect', 20)], 'connect': [('connect', 20)],
                 'disconnect': [('disconnect', 10)], 'forget': [('remove', 10)]}[action]
        if action == 'pair':
            cls.stop_scan()  # some gamepads fail to pair while the adapter is still discovering
        ok, out = True, ''
        for command, seconds in steps:
            args = ['--timeout', str(seconds)]
            if command == 'pair':
                args += ['--agent', 'NoInputNoOutput']  # gamepads pair without a PIN ("just works")
            rc, out = btctl(*args, command, mac, timeout=seconds, until=BT_RESULT)
            ok = rc == 0 and not re.search(r'Failed|Error|not available', out)
            if command == 'pair' and not ok and 'AlreadyExists' in out:
                ok = True
            if not ok:
                break
        error = None
        if not ok:
            if action == 'pair':
                btctl('remove', mac)  # a half-done pairing makes the next try fail
            reason = (out.splitlines() or [''])[-1]
            error = (tr('The device is not in pairing mode any more: try again')
                     if action == 'pair' and re.search(r'not available|AuthenticationTimeout|Page Timeout', reason)
                     else tr('Could not connect to %s', cls.job['name']))
        log('bluetooth: %s %s -> %s' % (action, mac, 'ok' if ok else out.replace('\n', ' | ')[-200:]))
        if ok and action in ('pair', 'connect') and cls.devices.get(mac, {}).get('kind') == 'audio':
            sound_to_bluetooth(mac)
        cls.job = dict(cls.job, running=False, ok=ok, error=error)
        cls.refreshed = 0
        cls.refresh()


def sound_to_bluetooth(mac, wait=8):
    """Make the headphones PipeWire's default output; games already open follow it. Their sink shows
    up a few seconds after the connection. When they go, PipeWire falls back to the previous output."""
    env = dict(os.environ, XDG_RUNTIME_DIR='/run/user/%d' % os.getuid())
    prefix = 'bluez_output.' + mac.replace(':', '_')
    for _ in range(wait * 2):
        try:
            nodes = json.loads(subprocess.run(['pw-dump'], capture_output=True, text=True, timeout=5, env=env).stdout or '[]')
        except (OSError, subprocess.SubprocessError, ValueError):
            return
        for node in nodes:
            props = (node.get('info') or {}).get('props') or {}
            if props.get('media.class') == 'Audio/Sink' and str(props.get('node.name', '')).startswith(prefix):
                subprocess.run(['wpctl', 'set-default', str(node['id'])], capture_output=True, timeout=5, env=env)
                log('bluetooth: sound output -> %s' % props.get('node.description'))
                return
        time.sleep(0.5)
    log('bluetooth: no sound output for %s' % mac)


# ── SSH server switch ────────────────────────────────────────────────────────

def ssh_state():
    addresses = ip_addresses()
    return {'enabled': run(['systemctl', 'is-enabled', 'ssh']) == 'enabled',
            'active': run(['systemctl', 'is-active', 'ssh']) == 'active',
            'user': os.environ.get('USER') or HOME.name, 'hostname': socket.gethostname(),
            'addresses': addresses}


def ssh_set(enabled):
    # Allowed by /etc/sudoers.d/paistation (setup/permissions.sh), exactly these two commands
    cmd = ['sudo', '-n', '/usr/bin/systemctl', 'enable' if enabled else 'disable', '--now', 'ssh']
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise RuntimeError(tr('Could not change SSH: %s', r.stderr.strip() or tr('permission denied')))
    log('ssh: %s' % ('enabled' if enabled else 'disabled'))


# ── Game uploads over the network ────────────────────────────────────────────

ARCHIVES = ('.zip', '.7z')


def system_for(ext, path=None):
    """The system a file belongs to by its extension (tracks such as .bin count); a shared extension
    (.iso is PS2 or GameCube, .chd PS2 or PlayStation) is decided by the file's contents."""
    hits = [s for s in SYSTEMS if ext in [e.lower() for e in s['extensions'] + s.get('companions', [])]]
    if len(hits) > 1 and path:
        hits = [s for s in hits if s['id'] == sniff(path)]
    return hits[0] if len(hits) == 1 else None


def known_ext(ext):
    return any(ext in [e.lower() for e in s['extensions'] + s.get('companions', [])] for s in SYSTEMS)


def safe_name(name):
    name = Path((name or '').replace('\\', '/')).name
    name = re.sub(r'[\x00-\x1f<>:"|?*]', '', name).strip(' .')
    return name[:180] or None


def unique_path(path):
    if not path.exists():
        return path
    for n in range(2, 1000):
        candidate = path.with_name('%s (%d)%s' % (path.stem, n, path.suffix))
        if not candidate.exists():
            return candidate
    raise OSError(tr('Too many files with the same name'))


def lan_urls(port):
    """Addresses a phone on the same network can open, Wi-Fi first, the .local name last."""
    addresses = sorted(ip_addresses().items(), key=lambda kv: kv[0] != wifi_device())
    return ['http://%s:%d' % (ip, port) for _, ip in addresses] + ['http://%s.local:%d' % (socket.gethostname(), port)]


def web_font(path):
    """The interface's own font files, also served to phones by the network pages."""
    target = (WEB / path.lstrip('/')).resolve()
    return target if (WEB / 'fonts').resolve() in target.parents and target.is_file() else None


def qr_svg(text):
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=1)
    return img.to_string(encoding='unicode')


class UploadError(Exception):
    pass


def upload_game(game):
    """What the upload page shows of a game: its name, whether a database recognised it, its cover."""
    art = art_path(game, 'boxart')
    known = bool(game.get('dat_name')) or bool(game['system'] == 'ps2' and game.get('serial') and GameDB.get(game['serial']))
    return {'id': game['id'], 'title': game['title'], 'system': game['system'], 'region': game.get('region'),
            'known': known, 'art': '/art/%s/boxart?v=%d' % (urllib.parse.quote(game['id']), art.stat().st_mtime) if art else None}


class Uploads:
    """Small web server for phones and PCs on the same network, only while enabled from the console."""
    port = 8080
    server = None
    pin = None
    jobs = []
    lock = threading.Lock()

    @classmethod
    def set_enabled(cls, enabled):
        with cls.lock:
            if enabled and not cls.server:
                cls.pin = '%04d' % secrets.randbelow(10000)
                cls.server = ThreadingHTTPServer(('0.0.0.0', cls.port), UploadHandler)
                cls.server.daemon_threads = True
                threading.Thread(target=cls.server.serve_forever, daemon=True).start()
                log('uploads: listening on port %d' % cls.port)
            elif not enabled and cls.server:
                server, cls.server, cls.pin = cls.server, None, None
                threading.Thread(target=lambda: (server.shutdown(), server.server_close()), daemon=True).start()
                log('uploads: stopped')

    @classmethod
    def state(cls):
        urls = lan_urls(cls.port)
        on = cls.server is not None
        return {'enabled': on, 'pin': cls.pin, 'port': cls.port, 'urls': urls,
                'qr': qr_svg('%s/#%s' % (urls[0], cls.pin)) if on else None,
                'jobs': [cls.public(j) for j in cls.jobs[:8]], 'archives': list(ARCHIVES),
                'free': shutil.disk_usage(GAMES).free}

    @classmethod
    def info(cls):
        return {'systems': [{'id': s['id'], 'name': s['name'], 'short': s['short'], 'color': s['color'],
                             'extensions': s['extensions'], 'companions': s.get('companions', [])} for s in SYSTEMS],
                'archives': list(ARCHIVES), 'free': shutil.disk_usage(GAMES).free,
                'games': [dict(upload_game(g), size=g['size']) for g in LIBRARY.snapshot()],
                'jobs': [cls.public(j) for j in cls.jobs[:8]], 'online': Internet.online}

    @staticmethod
    def public(job):
        """A job as the pages see it, with the games it added as the library knows them now: with a
        connection, their database name and cover arrive a few seconds after the upload."""
        out = {k: v for k, v in job.items() if k != 'paths'}
        games = {g['path']: g for g in LIBRARY.snapshot()}
        out['games'] = [upload_game(games[p]) for p in job['paths'] if p in games]
        if job['lookup'] == 'online':
            out['lookup'] = 'running' if Covers.status['running'] else 'done'
        return out

    @classmethod
    def receive(cls, rfile, name, length):
        ext = Path(name).suffix.lower()
        system = None if ext in ARCHIVES else system_for(ext)
        if ext not in ARCHIVES and not known_ext(ext):
            raise UploadError(tr('Format not supported (%s)', ext or tr('no extension')))
        if length > shutil.disk_usage(GAMES).free - (512 << 20):
            raise UploadError(tr('There is not enough space on the console'))
        job = {'id': secrets.token_hex(4), 'name': name, 'system': system['id'] if system else None,
               'size': length, 'received': 0, 'state': 'receiving', 'error': None, 'added': [], 'paths': [],
               'lookup': None, 'at': int(time.time())}
        with cls.lock:
            cls.jobs.insert(0, job)
            del cls.jobs[12:]
        tmp = GAMES / ('.subida-%s.part' % job['id'])
        try:
            with open(tmp, 'wb') as f:
                left = length
                while left:
                    chunk = rfile.read(min(1 << 20, left))
                    if not chunk:
                        raise UploadError(tr('The upload was cut off'))
                    f.write(chunk)
                    left -= len(chunk)
                    job['received'] += len(chunk)
            if ext not in ARCHIVES:
                system = system_for(ext, tmp)
                if not system:
                    raise UploadError(tr('Cannot tell which console %s is for', name))
                job['system'] = system['id']
                (GAMES / system['folder']).mkdir(parents=True, exist_ok=True)
                final = unique_path(GAMES / system['folder'] / name)
                tmp.rename(final)
                job['paths'] = [str(final)]
            else:
                job['state'] = 'extracting'
                job['paths'] = [str(p) for p in cls.extract(tmp, ext)]
                job['added'] = [Path(p).name for p in job['paths']]
                if not job['added']:
                    raise UploadError(tr('The file has no games for %s', ', '.join(s['short'] for s in SYSTEMS)))
            job['state'] = 'done'
        except (UploadError, OSError, ValueError) as e:
            job.update(state='error', error=str(e))
            raise UploadError(str(e))
        finally:
            tmp.unlink(missing_ok=True)
        job['added'] = [Path(p).name for p in job['paths']]
        log('uploads: %s -> %s' % (name, job['added']))
        LIBRARY.scan()
        job['lookup'] = 'online' if Internet.online else 'offline'
        if Internet.online:
            Covers.start()  # also fetches the name databases a new system needs
        return job

    @staticmethod
    def extract(archive, ext):
        """Unpack the games in a .zip or .7z into their systems' folders. Returns the games added;
        the tracks of a .cue go next to it but are not games of their own."""
        added, moved = [], []
        with tempfile.TemporaryDirectory(dir=GAMES) as tmp:
            if ext == '.zip':
                with zipfile.ZipFile(archive) as z:
                    for info in z.infolist():
                        base = safe_name(info.filename)
                        if info.is_dir() or not base or not known_ext(Path(base).suffix.lower()):
                            continue
                        with z.open(info) as src, open(unique_path(Path(tmp) / base), 'wb') as out:
                            shutil.copyfileobj(src, out, 1 << 20)
            else:
                try:
                    import py7zr
                except ImportError:
                    raise UploadError(tr('This console cannot open .7z files (python3-py7zr is missing)'))
                with py7zr.SevenZipFile(archive) as z:
                    z.extract(path=tmp, targets=[n for n in z.getnames() if known_ext(Path(n).suffix.lower())])
            for src in sorted(Path(tmp).rglob('*')):
                base = safe_name(src.name)
                system = system_for(src.suffix.lower(), src) if src.is_file() and base else None
                if not system:
                    continue
                dest = unique_path(GAMES / system['folder'] / base)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), dest)
                moved.append(dest)
                if src.suffix.lower() in [e.lower() for e in system['extensions']]:
                    added.append(dest)
        return added or moved  # a lone .bin is a game too


class UploadHandler(BaseHTTPRequestHandler):
    server_version = 'PAIStation-subidas/' + VERSION
    timeout = 120

    def log_message(self, fmt, *args):
        pass

    send = None  # set below, shared with Handler

    def authorized(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        pin = self.headers.get('X-Pin') or query.get('pin', [''])[0]
        if Uploads.pin and secrets.compare_digest(pin.encode(), Uploads.pin.encode()):
            return True
        time.sleep(1)  # slow down guessing
        self.close_connection = True
        self.send({'error': tr('Wrong PIN')}, 403)
        return False

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ('/', '/index.html'):
            return self.send((WEB / 'upload.html').read_bytes(), ctype='text/html; charset=utf-8')
        if path == '/i18n.js':
            return self.send(Language.script(), ctype='text/javascript; charset=utf-8')
        if path.startswith('/fonts/') and web_font(path):
            return self.send(web_font(path).read_bytes(), ctype='font/woff2', cache=True)
        if path == '/api/info':
            if self.authorized():
                self.send(Uploads.info())
            return
        m = re.match(r'/art/([^/]+)/boxart$', path)
        if m:
            if self.authorized():
                game = LIBRARY.find(urllib.parse.unquote(m.group(1)))
                art = art_path(game, 'boxart') if game else None
                if not art:
                    return self.send({'error': 'no cover'}, 404)
                self.send(art.read_bytes(), ctype=mimetypes.guess_type(art.name)[0] or 'image/png', cache=True)
            return
        self.send({'error': 'not found'}, 404)

    def do_PUT(self):
        path = urllib.parse.urlparse(self.path).path
        if path not in ('/api/upload', '/api/cover'):
            return self.send({'error': 'not found'}, 404)
        if not self.authorized():
            return
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if path == '/api/cover':
            return self.cover(query.get('id', [''])[0])
        name = safe_name(query.get('name', [''])[0])
        try:
            length = int(self.headers.get('Content-Length') or -1)
        except ValueError:
            length = -1
        if not name or length <= 0:
            self.close_connection = True
            return self.send({'error': tr('The file is missing')}, 400)
        try:
            job = Uploads.receive(self.rfile, name, length)
        except UploadError as e:
            self.close_connection = True
            return self.send({'error': str(e)}, 400)
        self.send({'ok': True, 'added': job['added'], 'job': job['id']})

    def cover(self, gid):
        game = LIBRARY.find(gid)
        try:
            length = int(self.headers.get('Content-Length') or -1)
        except ValueError:
            length = -1
        if not game or not 0 < length <= 20 << 20:
            self.close_connection = True
            return self.send({'error': tr('Game not found') if not game else tr('The image is over 20 MB')}, 400)
        try:
            save_cover(game, self.rfile.read(length))
        except ValueError as e:
            return self.send({'error': str(e)}, 400)
        self.send(upload_game(game))


# ── Phones as controllers over the network ───────────────────────────────────

REMOTE_FILE = DATA / 'remote.json'
WS_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
REMOTE_MAX = 4
def manifest():
    return {'name': 'PAIStation · %s' % tr('Gamepad'), 'short_name': tr('Gamepad'), 'start_url': '/', 'display': 'fullscreen',
            'orientation': 'landscape', 'background_color': '#0A0A0B', 'theme_color': '#0A0A0B',
            'icons': [{'src': '/icon.svg', 'sizes': 'any', 'type': 'image/svg+xml'}]}
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><rect width="96" height="96" fill="#0A0A0B"/>'
        '<path d="M48 22l7.6 15.4 17 2.5-12.3 12 2.9 16.9L48 60.8l-15.2 8 2.9-16.9-12.3-12 17-2.5z" fill="#3D6BFF"/></svg>')


def device_name(agent):
    for pattern, name in (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Macintosh', 'Mac'),
                          ('Windows', 'PC con Windows'), ('Linux', 'PC con Linux')):
        if pattern in agent:
            return name
    return 'Navegador'


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):  # phones drop connections all the time
            super().handle_error(request, client_address)


class WebSocket:
    """Just enough of RFC 6455 for short text messages from a browser."""

    def __init__(self, sock, rfile):
        self.sock, self.rfile = sock, rfile
        self.lock = threading.Lock()

    def read(self, n):
        data = self.rfile.read(n)
        if len(data) < n:
            raise ConnectionError('closed')
        return data

    def recv(self):
        """The next text message; ConnectionError once the other side is gone."""
        while True:
            b0, b1 = self.read(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack('>H', self.read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self.read(8))[0]
            if n > 1 << 16:
                raise ConnectionError('message too long')
            mask = self.read(4) if b1 & 0x80 else None
            data = self.read(n)
            if mask:
                data = (int.from_bytes(data, 'big') ^ int.from_bytes((mask * (n // 4 + 1))[:n], 'big')).to_bytes(n, 'big')
            if op == 0x8:
                self.send(data[:2], 0x8)
                raise ConnectionError('closed')
            if op == 0x9:
                self.send(data, 0xA)
            elif op == 0x1:
                return data.decode('utf-8', 'replace')

    def send(self, data, op=0x1):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=False)
        if isinstance(data, str):
            data = data.encode('utf-8')
        n = len(data)
        head = struct.pack('>BB', 0x80 | op, n) if n < 126 else struct.pack('>BBH', 0x80 | op, 126, n)
        with self.lock:
            self.sock.sendall(head + data)


class Remote:
    """Phones on the console's network used as controllers.

    The phone opens a touch gamepad page (port 8081) that sends every press over a WebSocket; the
    console turns each phone into a virtual controller identical to its own one, so the interface,
    the emulators and the special-button combinations all work with it. A phone pairs once with a
    PIN and keeps a token, so later it reconnects by itself. Its controller belongs to the phone's
    address and outlives short drops (screen locked, page reloaded, Wi-Fi hiccup) for a minute, so
    the game doesn't see it unplugged and it keeps its number.
    """
    port = 8081
    server = None
    lock = threading.Lock()
    phones = {}    # live connections
    pads = {}      # phone address → its virtual controller
    failures = {}  # address → [wrong PINs in a row, locked until]
    try:
        data = json.loads(REMOTE_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def save(cls):
        tmp = REMOTE_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(cls.data, indent=1, ensure_ascii=False), encoding='utf-8')
        tmp.replace(REMOTE_FILE)

    @classmethod
    def start(cls):
        threading.Thread(target=cls.reap, daemon=True).start()
        if cls.data.get('enabled'):
            try:
                cls.set_enabled(True)
            except RuntimeError as e:
                log('remote:', e)

    @classmethod
    def set_enabled(cls, enabled):
        with cls.lock:
            if enabled and not cls.server:
                try:
                    server = QuietServer(('0.0.0.0', cls.port), RemoteHandler)
                except OSError as e:
                    raise RuntimeError(tr('Port %d cannot be opened: %s', cls.port, e.strerror))
                server.daemon_threads = True
                cls.server = server
                threading.Thread(target=server.serve_forever, daemon=True).start()
                cls.data.setdefault('pin', '%04d' % secrets.randbelow(10000))
                log('remote: listening on port %d' % cls.port)
            elif not enabled and cls.server:
                server, cls.server = cls.server, None
                threading.Thread(target=lambda: (server.shutdown(), server.server_close()), daemon=True).start()
                cls.close_idle()
                log('remote: stopped')
            cls.data['enabled'] = bool(enabled)
            cls.save()
        if not enabled:
            cls.kick(tr('The remote gamepad was turned off on the console'))

    @classmethod
    def forget(cls):
        """Unpair every phone and change the PIN."""
        with cls.lock:
            cls.data['phones'] = {}
            cls.data['pin'] = '%04d' % secrets.randbelow(10000)
            cls.save()
            for entry in cls.pads.values():
                entry['drop'] = True
            cls.close_idle()
        cls.kick(tr('The console has forgotten this phone: scan the code again'), forget=True)

    @classmethod
    def close_idle(cls):
        """Controllers of phones that dropped recently are not kept for them any more (lock held)."""
        for key, entry in list(cls.pads.items()):
            if not entry['users']:
                cls.pads.pop(key)['pad'].close()

    @classmethod
    def kick(cls, reason, forget=False):
        for phone in list(cls.phones.values()):
            try:
                phone['ws'].send({'bye': reason, 'forget': forget})
                phone['ws'].sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    @classmethod
    def login(cls, hello, address, agent):
        """A phone's saved token or the PIN shown on the console → (token, name); ValueError if neither."""
        now = time.monotonic()
        wrong, until = cls.failures.get(address, (0, 0))
        if until > now:
            raise ValueError(tr('Too many attempts. Wait a minute.'))
        token = str(hello.get('token') or '')
        if token:
            phone = cls.data.get('phones', {}).get(cls.digest(token))
            if phone:
                return token, phone['name']
            raise ValueError(tr('The console no longer remembers this phone. Enter the PIN.'))
        if not secrets.compare_digest(str(hello.get('pin') or '').encode(), cls.data.get('pin', '').encode()):
            wrong += 1
            cls.failures[address] = (0, now + 60) if wrong >= 5 else (wrong, 0)
            time.sleep(1)  # slow down guessing
            raise ValueError(tr('Wrong PIN'))
        cls.failures.pop(address, None)
        token, name = secrets.token_urlsafe(24), device_name(agent)
        with cls.lock:
            phones = cls.data.setdefault('phones', {})
            phones[cls.digest(token)] = {'name': name, 'paired': int(time.time())}
            for old in sorted(phones, key=lambda k: phones[k]['paired'])[:-8]:
                del phones[old]  # browsers that forget their token (private tabs) would pile up
            cls.save()
        log('remote: paired a new phone (%s at %s)' % (name, address))
        return token, name

    @classmethod
    def attach(cls, key):
        with cls.lock:
            entry = cls.pads.get(key)
            if not entry:
                used = {e['slot'] for e in cls.pads.values()}
                slot = next((n for n in range(1, REMOTE_MAX + 1) if n not in used), None)
                if not slot:
                    raise ValueError(tr('There are already %d phones used as gamepads', REMOTE_MAX))
                try:
                    pad = VirtualGamepad('PAIStation phone %d' % slot, product=0x5043)
                except OSError as e:
                    raise ValueError(tr('The console cannot create the gamepad (%s). Run: sudo paistation setup-permissions.', e.strerror))
                entry = cls.pads[key] = {'pad': pad, 'slot': slot, 'users': 0, 'idle': None, 'drop': False}
            entry['users'] += 1
            entry['idle'] = None
            return entry

    @classmethod
    def detach(cls, key):
        with cls.lock:
            entry = cls.pads[key]
            entry['users'] -= 1
            try:
                entry['pad'].release()  # nothing stays pressed when a phone drops
            except OSError:
                pass
            if not entry['users']:
                entry['idle'] = time.monotonic()
                if not cls.server or entry['drop']:
                    cls.pads.pop(key)['pad'].close()

    @classmethod
    def reap(cls):
        while True:
            time.sleep(5)
            with cls.lock:
                for key, entry in list(cls.pads.items()):
                    if not entry['users'] and time.monotonic() - entry['idle'] > 60:
                        cls.pads.pop(key)['pad'].close()

    @classmethod
    def session(cls, ws, address, agent):
        try:
            hello = json.loads(ws.recv())
            token, name = cls.login(hello if isinstance(hello, dict) else {}, address, agent)
            key = address
            entry = cls.attach(key)
        except ValueError as e:
            try:
                ws.send({'error': str(e)})
            except OSError:
                pass
            return
        except (ConnectionError, OSError):
            return
        pad, cid = entry['pad'], secrets.token_hex(4)
        cls.phones[cid] = {'ws': ws, 'name': name, 'slot': entry['slot'], 'since': int(time.time()), 'rtt': None}
        log('remote: %s connected as controller %d' % (name, entry['slot']))
        try:
            ws.send({'ok': True, 'token': token, 'slot': entry['slot'], 'console': socket.gethostname()})
            while True:
                try:
                    msg = json.loads(ws.recv())
                    if 'b' in msg:
                        pad.button(str(msg['b']), bool(msg.get('v')))
                    elif 's' in msg:
                        pad.stick('l' if msg['s'] == 'l' else 'r', float(msg.get('x', 0)), float(msg.get('y', 0)))
                    elif 'p' in msg:
                        rtt = msg.get('rtt')
                        cls.phones[cid]['rtt'] = round(rtt) if isinstance(rtt, (int, float)) else None
                        ws.send(dict(cls.playing(), p=msg['p']))
                    elif 'r' in msg:
                        pad.release()
                except (ValueError, TypeError, AttributeError):
                    continue  # a malformed message is skipped, the connection stays
        except (ConnectionError, OSError):
            pass
        finally:
            cls.phones.pop(cid, None)
            cls.detach(key)
            log('remote: %s disconnected' % name)

    @staticmethod
    def playing():
        r = RUNNER.running()
        game = LIBRARY.find(r['id']) if r else None
        return {'game': r['title'], 'color': SYSTEM[game['system']]['color']} if game else {'game': None}

    @classmethod
    def state(cls):
        on = cls.server is not None
        urls = lan_urls(cls.port)
        pin = cls.data.get('pin') if on else None
        return {'enabled': on, 'pin': pin, 'port': cls.port, 'urls': urls,
                'qr': qr_svg('%s/#%s' % (urls[0], pin)) if on else None,
                'phones': sorted(({k: p[k] for k in ('name', 'slot', 'since', 'rtt')} for p in list(cls.phones.values())),
                                 key=lambda p: p['slot']),
                'paired': len(cls.data.get('phones', {}))}


class RemoteHandler(BaseHTTPRequestHandler):
    server_version = 'PAIStation-mando/' + VERSION
    protocol_version = 'HTTP/1.1'  # browsers only accept the WebSocket handshake over HTTP/1.1
    timeout = 20

    def log_message(self, fmt, *args):
        pass

    send = None  # set below, shared with Handler

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == '/ws':
            return self.websocket()
        if path in ('/', '/index.html'):
            return self.send((WEB / 'gamepad.html').read_bytes(), ctype='text/html; charset=utf-8')
        if path == '/manifest.webmanifest':
            return self.send(json.dumps(manifest()).encode(), ctype='application/manifest+json')
        if path == '/i18n.js':
            return self.send(Language.script(), ctype='text/javascript; charset=utf-8')
        if path == '/icon.svg':
            return self.send(ICON.encode(), ctype='image/svg+xml', cache=True)
        if path.startswith('/fonts/') and web_font(path):
            return self.send(web_font(path).read_bytes(), ctype='font/woff2', cache=True)
        self.send({'error': 'not found'}, 404)

    def websocket(self):
        key = self.headers.get('Sec-WebSocket-Key', '')
        origin = self.headers.get('Origin')
        if 'websocket' not in self.headers.get('Upgrade', '').lower() or not key:
            return self.send({'error': 'a WebSocket was expected'}, 400)
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
            return self.send({'error': 'origin not allowed'}, 403)  # pages from other sites can't drive the console
        self.send_response(101)
        self.send_header('Upgrade', 'websocket')
        self.send_header('Connection', 'Upgrade')
        self.send_header('Sec-WebSocket-Accept', base64.b64encode(hashlib.sha1(key.encode() + WS_GUID).digest()).decode())
        self.end_headers()
        self.close_connection = True
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.connection.settimeout(15)  # the phone pings every second; silence means it's gone
        Remote.session(WebSocket(self.connection, self.rfile), self.client_address[0], self.headers.get('User-Agent', ''))


# ── Device information ───────────────────────────────────────────────────────

def system_info():
    def read(path, default=''):
        try:
            return Path(path).read_text().strip('\x00\n ')
        except OSError:
            return default
    os_name = re.search(r'PRETTY_NAME="([^"]*)"', read('/etc/os-release'))
    mem = dict(re.findall(r'(\w+):\s+(\d+) kB', read('/proc/meminfo')))
    disk = shutil.disk_usage(HOME)
    light, value, top = backlight()
    return {
        'model': read('/proc/device-tree/model'),
        'os': os_name.group(1) if os_name else None,
        'kernel': os.uname().release,
        'hostname': socket.gethostname(),
        'uptime': int(float(read('/proc/uptime', '0').split()[0])),
        'disk': {'free': disk.free, 'total': disk.total},
        'memory': {'total': int(mem.get('MemTotal', 0)) * 1024, 'available': int(mem.get('MemAvailable', 0)) * 1024},
        'brightness': {'value': value, 'max': top} if light else None,
        'audio': audio_output(),
        'clock_synced': clock_synced(),
        'throttled': throttled(),
        'version': VERSION, 'language': Language.current,
        'fullscreen': Settings.read().get('fullscreen', True),
        'network': network(),
    }


def status_payload():
    return {'time': int(time.time()), 'battery': read_battery(), 'network': network(),
            'temp': cpu_temp(), 'running': RUNNER.running(), 'last': RUNNER.last,
            'scanned': LIBRARY.scanned, 'covers': Covers.status, 'phones': len(Remote.phones), 'sound': sound()}


# ── HTTP ─────────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = 'PAIStation/' + VERSION

    def log_message(self, fmt, *args):
        pass

    def send(self, body, status=200, ctype='application/json; charset=utf-8', cache=False):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'max-age=31536000' if cache else 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        length = int(self.headers.get('Content-Length') or 0)
        try:
            return json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            return {}

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == '/api/status':
            return self.send(status_payload())
        if path == '/api/library':
            return self.send(library_payload())
        if path == '/api/system':
            return self.send(system_info())
        if path == '/api/wifi':
            return self.send(Wifi.state(rescan='rescan' in self.path))
        if path == '/api/bluetooth':
            return self.send(Bluetooth.state())
        if path == '/api/ssh':
            return self.send(ssh_state())
        if path == '/api/upload':
            return self.send(Uploads.state())
        if path == '/api/controls':
            return self.send(Controls.payload())
        if path == '/api/remote':
            return self.send(Remote.state())
        if path == '/i18n.js':
            return self.send(Language.script(), ctype='text/javascript; charset=utf-8')
        m = re.match(r'/art/([^/]+)/(boxart|snap|title)$', path)
        if m:
            game = LIBRARY.find(urllib.parse.unquote(m.group(1)))
            p = art_path(game, m.group(2)) if game else None
            if not p:
                return self.send({'error': 'no image'}, 404)
            return self.send(p.read_bytes(), ctype=mimetypes.guess_type(p.name)[0] or 'image/png', cache=True)
        rel = 'index.html' if path in ('/', '') else path.lstrip('/')
        target = (WEB / rel).resolve()
        if WEB.resolve() not in target.parents or not target.is_file():
            return self.send({'error': 'not found'}, 404)
        ctype = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype.endswith('javascript'):
            ctype += '; charset=utf-8'
        self.send(target.read_bytes(), ctype=ctype, cache=target.suffix == '.woff2')

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        data = self.body()
        try:
            if path == '/api/scan':
                LIBRARY.scan()
                return self.send(library_payload())
            if path == '/api/launch':
                game = LIBRARY.find(data.get('id'))
                if not game:
                    return self.send({'error': tr('Game not found')}, 404)
                if not emulator_info(SYSTEM[game['system']])['installed']:
                    return self.send({'error': tr('The emulator is not installed')}, 409)
                RUNNER.launch(game)
                return self.send({'ok': True})
            if path == '/api/quit':
                return self.send({'ok': RUNNER.quit()})
            if path == '/api/pause':
                return self.send({'ok': RUNNER.pause()})
            if path == '/api/resume':
                then = data.get('then')
                return self.send({'ok': RUNNER.resume(then if then in ('save', 'load', 'reset') else None)})
            if path == '/api/volume':
                return self.send(set_volume(data.get('value', 50)))
            if path == '/api/game':
                if not LIBRARY.find(data.get('id')):
                    return self.send({'error': tr('Game not found')}, 404)
                STATE.update(data['id'], **{k: bool(data[k]) for k in ('favorite', 'hidden') if k in data})
                return self.send(library_payload())
            if path == '/api/emulator-setting':
                system = SYSTEM.get(data.get('system'))
                if not system:
                    return self.send({'error': tr('Unknown system')}, 404)
                set_emulator_setting(system, data.get('id'), str(data.get('value')))
                return self.send(library_payload())
            if path == '/api/covers':
                Covers.start()
                return self.send({'ok': True})
            if path == '/api/wifi/connect':
                ssid = str(data.get('ssid') or '').strip()
                if not ssid:
                    return self.send({'error': tr('The network name is missing')}, 400)
                Wifi.connect(ssid, data.get('password'), data.get('identity'))
                return self.send(Wifi.state())
            if path == '/api/wifi/disconnect':
                nmcli('device', 'disconnect', wifi_device())
                return self.send(Wifi.state(rescan=True))
            if path == '/api/wifi/forget':
                nmcli('connection', 'delete', 'id', str(data.get('ssid') or ''))
                return self.send(Wifi.state(rescan=True))
            if path == '/api/wifi/radio':
                nmcli('radio', 'wifi', 'on' if data.get('enabled') else 'off')
                return self.send(Wifi.state(rescan=True))
            if path == '/api/bluetooth/scan':
                Bluetooth.scan()
                return self.send(Bluetooth.state())
            if path == '/api/bluetooth/power':
                Bluetooth.set_powered(bool(data.get('enabled')))
                if data.get('enabled'):
                    Bluetooth.scan()
                return self.send(Bluetooth.state())
            if path == '/api/bluetooth/device':
                if data.get('action') not in ('pair', 'connect', 'disconnect', 'forget'):
                    return self.send({'error': tr('Unknown action')}, 400)
                Bluetooth.start(data['action'], str(data.get('mac') or '').upper())
                return self.send(Bluetooth.state())
            if path == '/api/ssh':
                ssh_set(bool(data.get('enabled')))
                return self.send(ssh_state())
            if path == '/api/upload':
                Uploads.set_enabled(bool(data.get('enabled')))
                return self.send(Uploads.state())
            if path == '/api/remote':
                Remote.set_enabled(bool(data.get('enabled')))
                return self.send(Remote.state())
            if path == '/api/remote/forget':
                Remote.forget()
                return self.send(Remote.state())
            if path in ('/api/controls', '/api/controls/reset'):
                system = SYSTEM.get(data.get('system'))
                if not system or not Controls.spec(system):
                    return self.send({'error': tr('Unknown system')}, 404)
                if path.endswith('reset'):
                    Controls.reset(system)
                else:
                    Controls.set(system, data.get('slot'), data.get('control'), data.get('action') or '')
                return self.send(Controls.payload())
            if path == '/api/brightness':
                light, _, top = backlight()
                if not light:
                    return self.send({'error': tr('No brightness control')}, 404)
                value = max(1, min(top, int(data.get('value', top))))
                (light / 'brightness').write_text(str(value))
                return self.send({'value': value, 'max': top})
            if path == '/api/language':
                Language.set(data.get('language'))
                return self.send({'language': Language.current})
            if path == '/api/fullscreen':
                Settings.write(fullscreen=bool(data.get('enabled')))
                # The launcher reopens the browser the new way; after this answer has gone out
                threading.Timer(0.3, lambda: subprocess.Popen([str(APP / 'paistation'), 'start'], start_new_session=True,
                                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)).start()
                return self.send({'ok': True})
            if path == '/api/power':
                action = data.get('action')
                commands = {'poweroff': ['systemctl', 'poweroff'], 'reboot': ['systemctl', 'reboot'],
                            'desktop': [str(APP / 'paistation'), 'exit']}
                if action not in commands:
                    return self.send({'error': tr('Unknown action')}, 400)
                subprocess.Popen(commands[action], start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self.send({'ok': True})
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as e:
            return self.send({'error': str(e)}, 409)
        return self.send({'error': 'not found'}, 404)


UploadHandler.send = RemoteHandler.send = Handler.send


def startup():
    LIBRARY.scan()
    RUNNER.adopt()
    for _ in range(10):  # the first reachability check takes a moment
        if Internet.online:
            break
        time.sleep(1)
    if Internet.online and Dats.fetch_missing():  # proper names for cartridges and discs
        LIBRARY.scan()


def main():
    threading.Thread(target=Internet.watch, daemon=True).start()
    threading.Thread(target=startup, daemon=True).start()
    TouchPause().start()
    Remote.start()
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    server.daemon_threads = True
    log('PAIStation %s on http://127.0.0.1:%d' % (VERSION, PORT))
    server.serve_forever()


if __name__ == '__main__':
    main()
