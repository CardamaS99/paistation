#!/usr/bin/env python3
"""PAIStation Vault: a private, password-protected home for your games, their versions and their saves.

One person's server (standard library only): the games with their covers, every version of each one
(the original dump, patches such as translations or remasters, complete modified copies) and the history
of its saves. The console pushes its library here with vault/push.py.

Usage: vault.py [command]
  serve [--host H] [--port P] [--tls]
                                 run the server (default 127.0.0.1:8790; put HTTPS in front to reach it
                                 from the internet, see vault/README.md); --tls serves HTTPS itself with
                                 the certificate made by "cert", for a private network such as a VPN
  cert [ADDRESS...]              a self-signed certificate for --tls, valid for this machine's name and
                                 address, localhost and the ADDRESSes given; prints its fingerprint
  password                       set the password (asked twice); signs out every browser
  token <name>                   a key for a device (a console), printed once
  check                          blobs on disk against the database

Data lives in $VAULT_DATA (default ~/.local/share/paistation-vault): vault.db (SQLite) and blobs/,
the files themselves, stored once each by their SHA-256 (two versions sharing a .bin keep one copy).

  POST /api/login {password} | /api/logout          a cookie session (30 days)
  GET  /api/me                                     signed in, language
  GET  /api/library                                systems and games
  GET  /api/games/<id>                             a game with its versions and saves
  POST /api/games {system, title, serial?, region?, notes?, files: [{name, sha256}]}   new game + its original
  POST /api/games/<id> {title?, serial?, region?, notes?, cover?: sha256} | DELETE
  POST /api/games/<id>/versions {name, kind: original|patch|full, base?, notes?, files}
  POST /api/versions/<id> {name?, notes?} | DELETE
  GET  /api/versions/<id>/download                 the version ready to play (a patch is applied to its base)
  GET  /api/download[?system=<id>]                 every game's newest version as one zip, laid out like the
                                                   console's Games folder (Games/PS2/..., Games/DS/...)
  POST /api/games/<id>/saves {kind: save|state, name, sha256, mtime?, device?, note?}
  POST /api/saves {system, kind: memcard, ...}     saves shared by every game of a system (PS2 memory cards)
  POST /api/saves/<id> {note} | DELETE
  POST /api/uploads {size} -> {id}; PUT /api/uploads/<id>?offset=N (a chunk) -> {received, sha256 when complete}
  POST /api/blobs/missing {hashes} -> the ones the vault does not have yet
  POST /api/sync/game, /api/sync/save              what push.py sends: adds only what changed
  GET  /dl/<sha256>/<name>                         a file (with Range); /cover/<game id>
  GET  /api/tokens, POST /api/tokens {name}, DELETE /api/tokens/<id>   device keys
  POST /api/password {current, new}, POST /api/language {language}

Signing in takes the password or, for devices, "Authorization: Bearer <key>". With a cookie, changes need
the X-Vault header, which another site cannot send (no CORS here): that is the CSRF protection.
"""
import argparse
import getpass
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = Path(__file__).resolve().parent
REPO = APP.parent
WEB = APP / 'web'
DATA = Path(os.environ.get('VAULT_DATA') or
            Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'paistation-vault')
BLOBS = DATA / 'blobs'
UPLOADS = DATA / 'uploads'
DB = DATA / 'vault.db'
TLS = DATA / 'tls'
SYSTEMS = json.loads((REPO / 'systems.json').read_text(encoding='utf-8'))['systems']
SYSTEM = {s['id']: s for s in SYSTEMS}
LANGUAGES = ('gl', 'es', 'en')
SESSION_DAYS = 30
CHUNK = 1 << 20
SHA = re.compile(r'^[0-9a-f]{64}$')


def now():
    return int(time.time())


def log(text):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), text, flush=True)


# ── Database ──────────────────────────────────────────────────────────────────

SCHEMA = '''
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sessions (hash TEXT PRIMARY KEY, created INT, expires INT, agent TEXT);
CREATE TABLE IF NOT EXISTS tokens (id INTEGER PRIMARY KEY, name TEXT, hash TEXT UNIQUE, created INT, used INT);
CREATE TABLE IF NOT EXISTS blobs (sha256 TEXT PRIMARY KEY, size INT, created INT);
CREATE TABLE IF NOT EXISTS games (id INTEGER PRIMARY KEY, system TEXT, title TEXT, serial TEXT, region TEXT,
  dat_name TEXT, notes TEXT DEFAULT '', cover TEXT, added INT, updated INT);
CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY, game INT REFERENCES games(id) ON DELETE CASCADE,
  name TEXT, kind TEXT, base INT REFERENCES versions(id) ON DELETE SET NULL, notes TEXT DEFAULT '', created INT, built TEXT);
CREATE TABLE IF NOT EXISTS files (version INT REFERENCES versions(id) ON DELETE CASCADE, name TEXT, blob TEXT, size INT,
  PRIMARY KEY (version, name));
CREATE TABLE IF NOT EXISTS saves (id INTEGER PRIMARY KEY, game INT REFERENCES games(id) ON DELETE CASCADE, system TEXT,
  kind TEXT, name TEXT, blob TEXT, size INT, mtime INT, created INT, device TEXT, note TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS saves_game ON saves (game, kind, name);
'''


def db():
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA foreign_keys = ON')
    return con


def setup():
    for d in (BLOBS, UPLOADS):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(DATA, 0o700)
    with db() as con:
        con.execute('PRAGMA journal_mode = WAL')
        con.executescript(SCHEMA)


def setting(key, default=None):
    with db() as con:
        row = con.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    return row['value'] if row else default


def set_setting(key, value):
    with db() as con:
        con.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)', (key, value))


def rows(cursor):
    return [dict(r) for r in cursor]


# ── Languages ─────────────────────────────────────────────────────────────────
# The pages use the console's web/i18n.js; vault/web/i18n/<language>.json translates their texts and the
# messages below.

DICTIONARIES = {}


def strings(lang):
    if lang not in DICTIONARIES:
        try:
            DICTIONARIES[lang] = json.loads((WEB / 'i18n' / ('%s.json' % lang)).read_text(encoding='utf-8')) if lang != 'en' else {}
        except (OSError, ValueError):
            DICTIONARIES[lang] = {}
    return DICTIONARIES[lang]


def language():
    lang = setting('language')
    return lang if lang in LANGUAGES else 'es'


def tr(text, *args):
    text = strings(language()).get(text, text)
    return text % args if args else text


# ── Password, sessions and device keys ───────────────────────────────────────

ITERATIONS = 600_000


def hash_password(password):
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, ITERATIONS)
    return 'pbkdf2_sha256$%d$%s$%s' % (ITERATIONS, salt.hex(), key.hex())


def check_password(password):
    stored = setting('password')
    if not stored:
        return False
    _, iterations, salt, key = stored.split('$')
    got = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(got.hex(), key)


def set_password(password):
    if len(password) < 10:
        raise ValueError(tr('The password needs at least 10 characters'))
    set_setting('password', hash_password(password))
    with db() as con:
        con.execute('DELETE FROM sessions')  # every browser signs in again


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def new_session(agent):
    token = secrets.token_urlsafe(32)
    with db() as con:
        con.execute('DELETE FROM sessions WHERE expires < ?', (now(),))
        con.execute('INSERT INTO sessions VALUES (?, ?, ?, ?)', (digest(token), now(), now() + SESSION_DAYS * 86400, agent[:200]))
    return token


def session_valid(token):
    with db() as con:
        row = con.execute('SELECT expires FROM sessions WHERE hash = ?', (digest(token),)).fetchone()
    return bool(row and row['expires'] > now())


def new_token(name):
    name = (name or '').strip()[:60]
    if not name:
        raise ValueError(tr('The key needs a name'))
    token = 'pv_' + secrets.token_urlsafe(32)
    with db() as con:
        con.execute('INSERT INTO tokens (name, hash, created) VALUES (?, ?, ?)', (name, digest(token), now()))
    return token


def token_device(token):
    """The name of the device a key belongs to, or None."""
    with db() as con:
        row = con.execute('SELECT id, name FROM tokens WHERE hash = ?', (digest(token),)).fetchone()
        if row:
            con.execute('UPDATE tokens SET used = ? WHERE id = ?', (now(), row['id']))
    return row['name'] if row else None


class Throttle:
    """Failed sign-ins: after 5 from one address, it waits 30 s, then twice as long after each new one."""
    lock = threading.Lock()
    fails = {}

    @classmethod
    def wait(cls, ip):
        with cls.lock:
            count, last = cls.fails.get(ip, (0, 0))
        return max(0, int(last + 30 * 2 ** (count - 5) - time.time())) if count >= 5 else 0

    @classmethod
    def failed(cls, ip):
        with cls.lock:
            count, _ = cls.fails.get(ip, (0, 0))
            cls.fails[ip] = (count + 1, time.time())

    @classmethod
    def clear(cls, ip):
        with cls.lock:
            cls.fails.pop(ip, None)


# ── Files ─────────────────────────────────────────────────────────────────────

def blob_path(sha):
    return BLOBS / sha[:2] / sha


def has_blob(sha):
    return bool(SHA.match(sha or '')) and blob_path(sha).exists()


def blob_size(sha):
    return blob_path(sha).stat().st_size


def store(path, sha=None):
    """Moves a finished file into the blobs, by its SHA-256 (computed if not given); returns the hash."""
    if not sha:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(CHUNK * 8), b''):
                h.update(chunk)
        sha = h.hexdigest()
    target = blob_path(sha)
    if target.exists():
        Path(path).unlink()
    else:
        target.parent.mkdir(exist_ok=True)
        os.replace(path, target)
        os.chmod(target, 0o600)
    with db() as con:
        con.execute('INSERT OR IGNORE INTO blobs VALUES (?, ?, ?)', (sha, target.stat().st_size, now()))
    return sha


def store_bytes(data):
    fd, tmp = tempfile.mkstemp(dir=UPLOADS)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    return store(tmp, hashlib.sha256(data).hexdigest())


def collect():
    """Deletes the blobs nothing points at any more (after deleting a game, a version or a save)."""
    with db() as con:
        used = {r[0] for r in con.execute('SELECT blob FROM files UNION SELECT blob FROM saves UNION SELECT cover FROM games '
                                          'UNION SELECT built FROM versions')}
        gone = [r[0] for r in con.execute('SELECT sha256 FROM blobs') if r[0] not in used]
        con.executemany('DELETE FROM blobs WHERE sha256 = ?', [(s,) for s in gone])
    for sha in gone:
        blob_path(sha).unlink(missing_ok=True)
    return len(gone)


class Uploads:
    """Uploads in chunks, so a 4 GB disc survives a dropped connection: the page (or push.py) asks for an id,
    sends the chunks in order with their offset, and can ask how much arrived to carry on."""
    lock = threading.Lock()

    @staticmethod
    def path(uid):
        if not re.match(r'^[A-Za-z0-9_-]{16,64}$', uid or ''):
            raise ValueError(tr('Unknown upload'))
        return UPLOADS / (uid + '.part')

    @classmethod
    def start(cls, size):
        size = int(size)
        if size < 0:
            raise ValueError(tr('Wrong size'))
        if shutil.disk_usage(DATA).free < size + (1 << 30):
            raise ValueError(tr('Not enough free space on the server'))
        uid = secrets.token_urlsafe(18)
        path = cls.path(uid)
        path.write_bytes(b'')
        (UPLOADS / (uid + '.size')).write_text(str(size))
        return {'id': uid}

    @classmethod
    def put(cls, uid, offset, stream, length):
        path = cls.path(uid)
        size_file = UPLOADS / (uid + '.size')
        if not path.exists() or not size_file.exists():
            raise ValueError(tr('Unknown upload'))
        size = int(size_file.read_text())
        with cls.lock:
            have = path.stat().st_size
            if offset != have:
                return {'received': have}  # the client carries on from here
            if have + length > size:
                raise ValueError(tr('Wrong size'))
            with open(path, 'ab') as f:
                left = length
                while left:
                    chunk = stream.read(min(CHUNK, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            have = path.stat().st_size
        if have < size:
            return {'received': have}
        size_file.unlink()
        return {'received': have, 'sha256': store(path)}

    @classmethod
    def clean(cls):
        """Uploads left half done for a week."""
        for p in UPLOADS.glob('*'):
            if p.stat().st_mtime < time.time() - 7 * 86400:
                p.unlink(missing_ok=True)


# ── Patches ───────────────────────────────────────────────────────────────────
# A version of kind "patch" holds only the patch file; downloading it applies the patch to its base version.
# IPS, UPS and BPS are applied here; xdelta (the usual one for discs) needs the xdelta3 program.

PATCH_TYPES = ('.ips', '.ups', '.bps', '.xdelta', '.vcdiff', '.xdelta3')
MEMORY_LIMIT = 1 << 30


def varint(data, pos):
    value, shift = 0, 1
    while True:
        x = data[pos]
        pos += 1
        value += (x & 0x7f) * shift
        if x & 0x80:
            return value, pos
        shift <<= 7
        value += shift


def apply_ips(source, patch):
    if patch[:5] != b'PATCH':
        raise ValueError(tr('This is not an IPS patch'))
    out = bytearray(source)
    pos = 5
    while patch[pos:pos + 3] != b'EOF':
        offset = int.from_bytes(patch[pos:pos + 3], 'big')
        size = int.from_bytes(patch[pos + 3:pos + 5], 'big')
        pos += 5
        if size:
            data = patch[pos:pos + size]
            pos += size
        else:  # run-length: a byte repeated
            size = int.from_bytes(patch[pos:pos + 2], 'big')
            data = patch[pos + 2:pos + 3] * size
            pos += 3
        if offset + size > len(out):
            out.extend(b'\0' * (offset + size - len(out)))
        out[offset:offset + size] = data
    if len(patch) >= pos + 6:  # an extension: the size to truncate to
        del out[int.from_bytes(patch[pos + 3:pos + 6], 'big'):]
    return bytes(out)


def check_crcs(source, target, patch, kind):
    end = len(patch)
    want_source, want_target, want_patch = (int.from_bytes(patch[end - i:end - i + 4], 'little') for i in (12, 8, 4))
    if zlib.crc32(patch[:-4]) != want_patch:
        raise ValueError(tr('The %s patch is damaged', kind))
    if zlib.crc32(source) != want_source:
        raise ValueError(tr('This %s patch is for another dump of the game', kind))
    if zlib.crc32(target) != want_target:
        raise ValueError(tr('The %s patch did not produce the expected result', kind))


def apply_ups(source, patch):
    if patch[:4] != b'UPS1':
        raise ValueError(tr('This is not a UPS patch'))
    in_size, pos = varint(patch, 4)
    out_size, pos = varint(patch, pos)
    out = bytearray(source[:out_size].ljust(out_size, b'\0'))
    at, end = 0, len(patch) - 12
    while pos < end:
        skip, pos = varint(patch, pos)
        at += skip
        while patch[pos]:
            if at < out_size:
                out[at] ^= patch[pos]
            at += 1
            pos += 1
        at += 1
        pos += 1
    check_crcs(source, out, patch, 'UPS')
    return bytes(out)


def apply_bps(source, patch):
    if patch[:4] != b'BPS1':
        raise ValueError(tr('This is not a BPS patch'))
    _, pos = varint(patch, 4)
    size, pos = varint(patch, pos)
    meta, pos = varint(patch, pos)
    pos += meta
    out = bytearray(size)
    at = source_rel = target_rel = 0
    end = len(patch) - 12
    while pos < end:
        data, pos = varint(patch, pos)
        command, length = data & 3, (data >> 2) + 1
        if command == 0:  # source read
            out[at:at + length] = source[at:at + length]
        elif command == 1:  # target read
            out[at:at + length] = patch[pos:pos + length]
            pos += length
        else:
            data, pos = varint(patch, pos)
            delta = -(data >> 1) if data & 1 else data >> 1
            if command == 2:  # source copy
                source_rel += delta
                out[at:at + length] = source[source_rel:source_rel + length]
                source_rel += length
            else:  # target copy: may overlap what it writes, so byte by byte
                target_rel += delta
                for i in range(length):
                    out[at + i] = out[target_rel + i]
                target_rel += length
        at += length
    check_crcs(source, out, patch, 'BPS')
    return bytes(out)


def apply_patch(source_path, patch_path, patch_name, out_path):
    ext = Path(patch_name).suffix.lower()
    if ext in ('.xdelta', '.vcdiff', '.xdelta3'):
        if not shutil.which('xdelta3'):
            raise ValueError(tr('xdelta patches need the xdelta3 program on the server'))
        r = subprocess.run(['xdelta3', '-d', '-f', '-s', str(source_path), str(patch_path), str(out_path)],
                           capture_output=True, text=True)
        if r.returncode:
            raise ValueError(tr('xdelta3 could not apply the patch: %s', r.stderr.strip()[-200:]))
        return
    if Path(source_path).stat().st_size > MEMORY_LIMIT:
        raise ValueError(tr('Files this big need an xdelta patch'))
    source, patch = Path(source_path).read_bytes(), Path(patch_path).read_bytes()
    apply = {'.ips': apply_ips, '.ups': apply_ups, '.bps': apply_bps}.get(ext)
    if not apply:
        raise ValueError(tr('Unknown patch type'))
    Path(out_path).write_bytes(apply(source, patch))


# ── Library ───────────────────────────────────────────────────────────────────

GAME_FIELDS = ('title', 'serial', 'region', 'notes', 'dat_name')
KINDS = ('original', 'patch', 'full')
SAVE_KINDS = ('save', 'state', 'memcard')


def clean_name(name):
    """A file name as it will be saved: no folders, nothing hidden."""
    name = Path(str(name or '').replace('\\', '/')).name.strip()
    if not name or name.startswith('.'):
        raise ValueError(tr('Wrong file name'))
    return name[:200]


def check_files(files):
    out, seen = [], set()
    for f in files or []:
        name, sha = clean_name(f.get('name')), f.get('sha256')
        if not has_blob(sha):
            raise ValueError(tr('The file %s has not been uploaded', name))
        if name in seen:
            raise ValueError(tr('Two files are called %s', name))
        seen.add(name)
        out.append((name, sha, blob_size(sha)))
    if not out:
        raise ValueError(tr('A version needs at least one file'))
    return out


def library():
    with db() as con:
        games = rows(con.execute('''SELECT g.id, g.system, g.title, g.serial, g.region, g.cover IS NOT NULL AS cover, g.added, g.updated,
            (SELECT COUNT(*) FROM versions v WHERE v.game = g.id) AS versions,
            (SELECT COUNT(DISTINCT kind || name) FROM saves s WHERE s.game = g.id) AS saves,
            (SELECT COALESCE(SUM(size), 0) FROM files f JOIN versions v ON f.version = v.id WHERE v.game = g.id) AS size
            FROM games g ORDER BY g.title COLLATE NOCASE'''))
        memcards = rows(con.execute("SELECT system, COUNT(DISTINCT name) AS n FROM saves WHERE game IS NULL GROUP BY system"))
        used = con.execute('SELECT COALESCE(SUM(size), 0) FROM blobs').fetchone()[0]
    disk = shutil.disk_usage(DATA)
    systems = [{k: s[k] for k in ('id', 'name', 'short', 'color')} for s in SYSTEMS]
    return {'systems': systems, 'games': games, 'memcards': {m['system']: m['n'] for m in memcards},
            'storage': {'used': used, 'free': disk.free}}


def game_payload(gid):
    with db() as con:
        game = con.execute('SELECT * FROM games WHERE id = ?', (gid,)).fetchone()
        if not game:
            raise LookupError(tr('Unknown game'))
        game = dict(game)
        game['cover'] = bool(game['cover'])
        versions = rows(con.execute('SELECT id, name, kind, base, notes, created FROM versions WHERE game = ? ORDER BY created, id', (gid,)))
        for v in versions:
            v['files'] = rows(con.execute('SELECT name, blob AS sha256, size FROM files WHERE version = ? ORDER BY name', (v['id'],)))
        saves = rows(con.execute('SELECT id, kind, name, blob AS sha256, size, mtime, created, device, note FROM saves '
                                 'WHERE game = ? ORDER BY kind, name, created DESC, id DESC', (gid,)))
    game['versions'], game['saves'] = versions, saves
    return game


def memcards_payload(system):
    with db() as con:
        return rows(con.execute('SELECT id, kind, name, blob AS sha256, size, mtime, created, device, note FROM saves '
                                'WHERE game IS NULL AND system = ? ORDER BY name, created DESC, id DESC', (system,)))


def add_game(data):
    system = data.get('system')
    if system not in SYSTEM:
        raise ValueError(tr('Unknown system'))
    title = (data.get('title') or '').strip()[:200]
    if not title:
        raise ValueError(tr('The game needs a title'))
    files = check_files(data.get('files'))
    with db() as con:
        gid = con.execute('INSERT INTO games (system, title, serial, region, dat_name, notes, added, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                          (system, title, data.get('serial'), data.get('region'), data.get('dat_name'), data.get('notes') or '',
                           now(), now())).lastrowid
        add_version_rows(con, gid, tr('Original'), 'original', None, '', files)
    return gid


def add_version_rows(con, gid, name, kind, base, notes, files):
    vid = con.execute('INSERT INTO versions (game, name, kind, base, notes, created) VALUES (?, ?, ?, ?, ?, ?)',
                      (gid, name, kind, base, notes, now())).lastrowid
    con.executemany('INSERT INTO files VALUES (?, ?, ?, ?)', [(vid, n, s, z) for n, s, z in files])
    con.execute('UPDATE games SET updated = ? WHERE id = ?', (now(), gid))
    return vid


def add_version(gid, data):
    name = (data.get('name') or '').strip()[:100]
    kind = data.get('kind')
    if not name:
        raise ValueError(tr('The version needs a name'))
    if kind not in KINDS:
        raise ValueError(tr('Unknown kind of version'))
    files = check_files(data.get('files'))
    base = data.get('base')
    with db() as con:
        if not con.execute('SELECT 1 FROM games WHERE id = ?', (gid,)).fetchone():
            raise LookupError(tr('Unknown game'))
        if kind == 'patch':
            if not con.execute('SELECT 1 FROM versions WHERE id = ? AND game = ? AND kind != ?', (base, gid, 'patch')).fetchone():
                raise ValueError(tr('A patch needs the version it applies to'))
            if len(files) != 1 or Path(files[0][0]).suffix.lower() not in PATCH_TYPES:
                raise ValueError(tr('A patch version holds one patch file (.ips, .ups, .bps or .xdelta)'))
        else:
            base = None
        return add_version_rows(con, gid, name, kind, base, (data.get('notes') or '')[:2000], files)


def update(table, rid, data, fields):
    values = {k: (str(data[k])[:2000] if isinstance(data[k], str) else data[k]) for k in fields if k in data}
    if any(v is not None and not isinstance(v, (str, int)) for v in values.values()):
        raise ValueError(tr('Wrong request'))
    if not values:
        return
    with db() as con:
        con.execute('UPDATE %s SET %s WHERE id = ?' % (table, ', '.join('%s = ?' % k for k in values)), (*values.values(), rid))


def add_save(gid, system, data, device=None):
    kind = data.get('kind')
    if kind not in SAVE_KINDS:
        raise ValueError(tr('Unknown kind of save'))
    name, sha = clean_name(data.get('name')), data.get('sha256')
    if not has_blob(sha):
        raise ValueError(tr('The file %s has not been uploaded', name))
    with db() as con:
        if gid is not None:
            row = con.execute('SELECT system FROM games WHERE id = ?', (gid,)).fetchone()
            if not row:
                raise LookupError(tr('Unknown game'))
            system = row['system']
        elif system not in SYSTEM:
            raise ValueError(tr('Unknown system'))
        last = con.execute('SELECT id, blob FROM saves WHERE game IS ? AND system = ? AND kind = ? AND name = ? ORDER BY created DESC, id DESC LIMIT 1',
                           (gid, system, kind, name)).fetchone()
        if last and last['blob'] == sha:
            return {'id': last['id'], 'new': False}  # the same file as the newest: nothing to keep
        sid = con.execute('INSERT INTO saves (game, system, kind, name, blob, size, mtime, created, device, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                          (gid, system, kind, name, sha, blob_size(sha), int(data.get('mtime') or now()), now(),
                           (device or data.get('device') or '')[:60], (data.get('note') or '')[:500])).lastrowid
        if gid is not None:
            con.execute('UPDATE games SET updated = ? WHERE id = ?', (now(), gid))
    return {'id': sid, 'new': True}


def sync_game(data, device):
    """push.py: finds the game (by system and serial, else by title) or adds it; a different set of files
    than any version it has becomes a new version."""
    system = data.get('system')
    files = check_files(data.get('files'))
    with db() as con:
        row = None
        if data.get('serial'):
            row = con.execute('SELECT id FROM games WHERE system = ? AND serial = ?', (system, data['serial'])).fetchone()
        if not row:
            row = con.execute('SELECT id FROM games WHERE system = ? AND title = ? COLLATE NOCASE', (system, data.get('title'))).fetchone()
    if not row:
        gid = add_game(data)
        status = 'added'
    else:
        gid = row['id']
        want = sorted((n, s) for n, s, _ in files)
        with db() as con:
            have = [sorted((f['name'], f['blob']) for f in con.execute('SELECT name, blob FROM files WHERE version = ?', (v['id'],)))
                    for v in con.execute('SELECT id FROM versions WHERE game = ?', (gid,))]
            status = 'same'
            if want not in have:
                add_version_rows(con, gid, tr('From %s', device), 'full', None, '', files)
                status = 'version'
    if data.get('cover') and has_blob(data['cover']):
        with db() as con:
            con.execute('UPDATE games SET cover = COALESCE(cover, ?) WHERE id = ?', (data['cover'], gid))
    return {'id': gid, 'status': status}


def delete(table, rid):
    with db() as con:
        if not con.execute('DELETE FROM %s WHERE id = ?' % table, (rid,)).rowcount:
            raise LookupError(tr('Not found'))
    collect()


def version_download(vid):
    """What to send for a version: (blob path, file name) for one file, or a list of them for a zip.
    A patch is applied to its base once, and the result kept."""
    with db() as con:
        v = con.execute('SELECT v.*, g.title FROM versions v JOIN games g ON g.id = v.game WHERE v.id = ?', (vid,)).fetchone()
        if not v:
            raise LookupError(tr('Unknown version'))
        files = rows(con.execute('SELECT name, blob FROM files WHERE version = ? ORDER BY name', (vid,)))
        base_files = rows(con.execute('SELECT name, blob, size FROM files WHERE version = ? ORDER BY size DESC', (v['base'],))) if v['base'] else []
    if v['kind'] != 'patch':
        return [(blob_path(f['blob']), f['name']) for f in files], v['title'] + ' - ' + v['name']
    if not base_files:
        raise ValueError(tr('The version this patch applies to is gone'))
    target = base_files[0]  # the patch goes on the biggest file of the base (the ROM, the disc's .bin)
    built = v['built'] if v['built'] and has_blob(v['built']) else None
    if not built:
        fd, out = tempfile.mkstemp(dir=UPLOADS)
        os.close(fd)
        try:
            apply_patch(blob_path(target['blob']), blob_path(files[0]['blob']), files[0]['name'], out)
        except BaseException:
            Path(out).unlink(missing_ok=True)
            raise
        built = store(out)
        with db() as con:
            con.execute('UPDATE versions SET built = ? WHERE id = ?', (built, vid))
    stem, ext = Path(target['name']).stem, Path(target['name']).suffix
    patched = '%s (%s)%s' % (stem, v['name'], ext)
    out = [(blob_path(built), patched)]
    for f in base_files[1:]:
        out.append((blob_path(f['blob']), f['name']))
    return out, v['title'] + ' - ' + v['name']


def library_download(system=None):
    """Every game's newest version, as (blob path, name in the zip) laid out like the console's Games folder.
    A game whose files would clash with another's goes in a folder of its own (the console looks in subfolders)."""
    with db() as con:
        games = rows(con.execute('''SELECT g.title, g.system, (SELECT v.id FROM versions v WHERE v.game = g.id
            ORDER BY v.created DESC, v.id DESC LIMIT 1) AS version FROM games g %s ORDER BY g.title COLLATE NOCASE'''
            % ('WHERE g.system = ?' if system else ''), (system,) if system else ()))
    items, taken = [], set()
    for g in games:
        if not g['version']:
            continue
        try:
            files, _ = version_download(g['version'])
        except (LookupError, ValueError) as e:
            log('download all: %s left out (%s)' % (g['title'], e))
            continue
        folder = 'Games/' + (SYSTEM[g['system']]['folder'] if g['system'] in SYSTEM else g['system'])
        names = [folder + '/' + name for _, name in files]
        if any(n.lower() in taken for n in names):
            sub = folder + '/' + re.sub(r'[\\/:*?"<>|]', '_', g['title']).strip('. ')[:100]
            n = 1
            while any(('%s/%s' % (sub if n == 1 else '%s (%d)' % (sub, n), name)).lower() in taken for _, name in files):
                n += 1
            sub = sub if n == 1 else '%s (%d)' % (sub, n)
            names = [sub + '/' + name for _, name in files]
        taken.update(n.lower() for n in names)
        items += [(path, name) for (path, _), name in zip(files, names)]
    return items


def check():
    with db() as con:
        known = {r[0]: r[1] for r in con.execute('SELECT sha256, size FROM blobs')}
    missing = [s for s in known if not blob_path(s).exists()]
    stray = [p for p in BLOBS.glob('*/*') if p.name not in known]
    print('%d blobs, %d missing on disk, %d on disk not in the database' % (len(known), len(missing), len(stray)))
    for s in missing:
        print('  missing', s)
    return 1 if missing else 0


def cert(addresses):
    """A self-signed certificate (10 years) for this machine, in DATA/tls; prints its SHA-256 fingerprint."""
    names = ['localhost', socket.gethostname(), '127.0.0.1']
    try:  # the address of the default route (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1', 9))
            names.append(s.getsockname()[0])
    except OSError:
        pass
    names = list(dict.fromkeys(names + addresses))
    san = ','.join(('IP:' if re.fullmatch(r'[\d.]+|.*:.*', n) else 'DNS:') + n for n in names)
    TLS.mkdir(mode=0o700, exist_ok=True)
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes',
                    '-days', '3650', '-subj', '/CN=PAIStation Vault', '-keyout', str(TLS / 'key.pem'), '-out', str(TLS / 'cert.pem'),
                    '-addext', 'subjectAltName=' + san, '-addext', 'basicConstraints=critical,CA:FALSE',
                    '-addext', 'keyUsage=critical,digitalSignature', '-addext', 'extendedKeyUsage=serverAuth'],
                   check=True, capture_output=True)
    os.chmod(TLS / 'key.pem', 0o600)
    print('Certificate for %s in %s' % (', '.join(names), TLS / 'cert.pem'))
    print('SHA-256 fingerprint: %s' % fingerprint())


def fingerprint():
    der = ssl.PEM_cert_to_DER_cert((TLS / 'cert.pem').read_text())
    return ':'.join('%02X' % b for b in hashlib.sha256(der).digest())


class Server(ThreadingHTTPServer):
    daemon_threads = True
    tls = False

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


# ── HTTP ──────────────────────────────────────────────────────────────────────

STATIC = {'/': (WEB / 'index.html', 'text/html; charset=utf-8'),
          '/vault.js': (WEB / 'vault.js', 'text/javascript; charset=utf-8'),
          '/vault.css': (WEB / 'vault.css', 'text/css; charset=utf-8')}
SECURITY = {'Content-Security-Policy': "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
            'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Resource-Policy': 'same-origin'}


class Handler(BaseHTTPRequestHandler):
    server_version = 'PAIStationVault'
    sys_version = ''

    def log_message(self, fmt, *args):
        pass

    def setup(self):
        if self.server.tls:
            self.request.settimeout(30)
            self.request.do_handshake()
            self.request.settimeout(None)
        super().setup()

    # Behind a proxy on this machine (Caddy, nginx), the address the proxy says the request came from
    def ip(self):
        forwarded = self.headers.get('X-Forwarded-For')
        if forwarded and self.client_address[0] in ('127.0.0.1', '::1'):
            return forwarded.split(',')[-1].strip()
        return self.client_address[0]

    def https(self):
        return self.server.tls or self.headers.get('X-Forwarded-Proto') == 'https' or os.environ.get('VAULT_SECURE') == '1'

    def send(self, payload, code=200, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in {**SECURITY, **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, body, ctype, cache='no-store'):
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        for k, v in SECURITY.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def cookie(self):
        for part in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == 'vault':
                return v
        return None

    def who(self):
        """'browser', a device's name, or None when not signed in."""
        auth = self.headers.get('Authorization') or ''
        if auth.startswith('Bearer '):
            return token_device(auth[7:].strip())
        token = self.cookie()
        return 'browser' if token and session_valid(token) else None

    def body(self, limit=1 << 20):
        length = int(self.headers.get('Content-Length') or 0)
        if length > limit:
            raise ValueError(tr('Request too big'))
        raw = self.rfile.read(length) if length else b''
        try:
            data = json.loads(raw or b'{}')
        except ValueError:
            raise ValueError(tr('Wrong request'))
        if not isinstance(data, dict):
            raise ValueError(tr('Wrong request'))
        return data

    def send_file(self, path, name, inline=False):
        size = path.stat().st_size
        start, end = 0, size - 1
        m = re.match(r'bytes=(\d*)-(\d*)$', self.headers.get('Range') or '')
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header('Content-Range', 'bytes */%d' % size)
                self.end_headers()
                return
        self.send_response(206 if m and (m.group(1) or m.group(2)) else 200)
        ctype = mimetypes.guess_type(name)[0] if inline else None
        self.send_header('Content-Type', ctype or 'application/octet-stream')
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('Accept-Ranges', 'bytes')
        if start or end != size - 1:
            self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
        if not inline:
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
        self.send_header('Cache-Control', 'private, max-age=3600')
        for k, v in SECURITY.items():
            self.send_header(k, v)
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(start)
            left = end - start + 1
            while left:
                chunk = f.read(min(CHUNK, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def send_zip(self, items, name):
        """Several files (a disc's .cue and .bin) as one zip, written as it is sent: no copy on disk."""
        self.send_response(200)
        self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name + '.zip'))
        self.send_header('Connection', 'close')
        for k, v in SECURITY.items():
            self.send_header(k, v)
        self.end_headers()
        with zipfile.ZipFile(self.wfile, 'w', zipfile.ZIP_STORED) as z:
            for path, fname in items:
                info = zipfile.ZipInfo(fname, time.localtime(path.stat().st_mtime)[:6])
                with open(path, 'rb') as src, z.open(info, 'w', force_zip64=path.stat().st_size >= 1 << 31) as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
        self.close_connection = True

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        try:
            if path in STATIC:
                file, ctype = STATIC[path]
                return self.send_bytes(file.read_bytes(), ctype)
            if path == '/i18n.js':
                lang = language()
                head = 'const I18N_LANG = %s;\nconst I18N_STRINGS = %s;\n' % (json.dumps(lang), json.dumps(strings(lang), ensure_ascii=False))
                return self.send_bytes(head.encode() + (REPO / 'web' / 'i18n.js').read_bytes(), 'text/javascript; charset=utf-8')
            m = re.match(r'/fonts/([\w.-]+\.woff2)$', path)
            if m and (REPO / 'web' / 'fonts' / m.group(1)).exists():
                return self.send_bytes((REPO / 'web' / 'fonts' / m.group(1)).read_bytes(), 'font/woff2', 'public, max-age=86400')
            if path == '/api/me':
                return self.send({'signed_in': bool(self.who()), 'password_set': bool(setting('password')), 'language': language()})
            who = self.who()
            if not who:
                return self.send({'error': tr('Sign in first')}, 401)
            if path == '/api/library':
                return self.send(library())
            m = re.match(r'/api/games/(\d+)$', path)
            if m:
                return self.send(game_payload(int(m.group(1))))
            m = re.match(r'/api/memcards/(\w+)$', path)
            if m:
                return self.send({'saves': memcards_payload(m.group(1))})
            m = re.match(r'/api/uploads/([\w-]+)$', path)
            if m:
                return self.send({'received': Uploads.path(m.group(1)).stat().st_size})
            if path == '/api/tokens':
                with db() as con:
                    return self.send({'tokens': rows(con.execute('SELECT id, name, created, used FROM tokens ORDER BY created'))})
            if path == '/api/download':
                system = (urllib.parse.parse_qs(url.query).get('system') or [None])[0]
                items = library_download(system)
                if not items:
                    return self.send({'error': tr('No games yet')}, 404)
                return self.send_zip(items, 'Games' + (' - ' + SYSTEM[system]['short'] if system in SYSTEM else ''))
            m = re.match(r'/api/versions/(\d+)/download$', path)
            if m:
                items, name = version_download(int(m.group(1)))
                return self.send_file(*items[0]) if len(items) == 1 else self.send_zip(items, name)
            m = re.match(r'/dl/([0-9a-f]{64})/([^/]+)$', path)
            if m and has_blob(m.group(1)):
                return self.send_file(blob_path(m.group(1)), clean_name(urllib.parse.unquote(m.group(2))))
            m = re.match(r'/cover/(\d+)$', path)
            if m:
                with db() as con:
                    row = con.execute('SELECT cover FROM games WHERE id = ?', (int(m.group(1)),)).fetchone()
                if row and row['cover'] and has_blob(row['cover']):
                    data = blob_path(row['cover']).read_bytes()
                    ctype = 'image/png' if data[:4] == b'\x89PNG' else 'image/webp' if data[8:12] == b'WEBP' else 'image/jpeg'
                    return self.send_bytes(data, ctype, 'private, max-age=86400')
                return self.send({'error': tr('No cover')}, 404)
        except LookupError as e:
            return self.send({'error': str(e)}, 404)
        except (ValueError, OSError) as e:
            return self.send({'error': str(e)}, 409)
        return self.send({'error': tr('Not found')}, 404)

    def changes_allowed(self):
        """A device key, or the page itself: the X-Vault header and, if the browser says, the same origin."""
        if (self.headers.get('Authorization') or '').startswith('Bearer '):
            return True
        origin = self.headers.get('Origin')
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
            return False
        return self.headers.get('X-Vault') == '1'

    def do_PUT(self):
        try:
            m = re.match(r'/api/uploads/([\w-]+)$', urllib.parse.urlparse(self.path).path)
            if not m or not self.changes_allowed():
                return self.send({'error': tr('Not found')}, 404)
            if not self.who():
                return self.send({'error': tr('Sign in first')}, 401)
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            length = int(self.headers.get('Content-Length') or 0)
            if length > 64 * CHUNK:
                return self.send({'error': tr('Request too big')}, 413)
            return self.send(Uploads.put(m.group(1), int(query.get('offset', ['0'])[0]), self.rfile, length))
        except (ValueError, OSError) as e:
            return self.send({'error': str(e)}, 409)

    def do_DELETE(self):
        self.do_POST(delete_request=True)

    def do_POST(self, delete_request=False):
        path = urllib.parse.urlparse(self.path).path
        try:
            if not self.changes_allowed():
                return self.send({'error': tr('Not allowed')}, 403)
            if path == '/api/login':
                ip = self.ip()
                wait = Throttle.wait(ip)
                if wait:
                    return self.send({'error': tr('Too many attempts: try again in %d s', wait)}, 429)
                data = self.body()
                if not check_password(str(data.get('password') or '')):
                    Throttle.failed(ip)
                    log('sign-in failed from %s' % ip)
                    return self.send({'error': tr('Wrong password')}, 401)
                Throttle.clear(ip)
                log('signed in from %s' % ip)
                cookie = 'vault=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s' % (
                    new_session(self.headers.get('User-Agent') or ''), SESSION_DAYS * 86400, '; Secure' if self.https() else '')
                return self.send({'ok': True}, headers={'Set-Cookie': cookie})
            if path == '/api/logout':
                token = self.cookie()
                if token:
                    with db() as con:
                        con.execute('DELETE FROM sessions WHERE hash = ?', (digest(token),))
                return self.send({'ok': True}, headers={'Set-Cookie': 'vault=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0'})
            who = self.who()
            if not who:
                return self.send({'error': tr('Sign in first')}, 401)
            device = None if who == 'browser' else who
            if delete_request:
                for pattern, table in ((r'/api/games/(\d+)$', 'games'), (r'/api/versions/(\d+)$', 'versions'),
                                       (r'/api/saves/(\d+)$', 'saves'), (r'/api/tokens/(\d+)$', 'tokens')):
                    m = re.match(pattern, path)
                    if m:
                        if table == 'versions':
                            with db() as con:
                                v = con.execute('SELECT game, kind FROM versions WHERE id = ?', (int(m.group(1)),)).fetchone()
                                if v and v['kind'] != 'patch' and con.execute(
                                        "SELECT COUNT(*) FROM versions WHERE game = ? AND kind != 'patch'", (v['game'],)).fetchone()[0] == 1:
                                    raise ValueError(tr('This is the last copy of the game: delete the game instead'))
                        delete(table, int(m.group(1)))
                        return self.send({'ok': True})
                return self.send({'error': tr('Not found')}, 404)
            if path == '/api/uploads':
                return self.send(Uploads.start(self.body().get('size', -1)))
            if path == '/api/blobs/missing':
                hashes = [h for h in self.body(8 << 20).get('hashes', []) if isinstance(h, str)]
                return self.send({'missing': [h for h in hashes if not has_blob(h)]})
            if path == '/api/games':
                return self.send(game_payload(add_game(self.body())))
            m = re.match(r'/api/games/(\d+)$', path)
            if m:
                data = self.body()
                if 'cover' in data and data['cover'] is not None and not has_blob(data['cover']):
                    raise ValueError(tr('The image has not been uploaded'))
                update('games', int(m.group(1)), data, GAME_FIELDS + ('cover',))
                update('games', int(m.group(1)), {'updated': now()}, ('updated',))
                collect()
                return self.send(game_payload(int(m.group(1))))
            m = re.match(r'/api/games/(\d+)/versions$', path)
            if m:
                add_version(int(m.group(1)), self.body())
                return self.send(game_payload(int(m.group(1))))
            m = re.match(r'/api/versions/(\d+)$', path)
            if m:
                update('versions', int(m.group(1)), self.body(), ('name', 'notes'))
                return self.send({'ok': True})
            m = re.match(r'/api/games/(\d+)/saves$', path)
            if m:
                add_save(int(m.group(1)), None, self.body(), device)
                return self.send(game_payload(int(m.group(1))))
            if path == '/api/saves':
                data = self.body()
                data['kind'] = 'memcard'
                add_save(None, data.get('system'), data, device)
                return self.send({'saves': memcards_payload(data.get('system'))})
            m = re.match(r'/api/saves/(\d+)$', path)
            if m:
                update('saves', int(m.group(1)), self.body(), ('note',))
                return self.send({'ok': True})
            if path == '/api/sync/game':
                return self.send(sync_game(self.body(), device or tr('the browser')))
            if path == '/api/sync/save':
                data = self.body()
                return self.send(add_save(data.get('game'), data.get('system'), data, device))
            if path == '/api/tokens':
                return self.send({'token': new_token(self.body().get('name'))})
            if path == '/api/password':
                data = self.body()
                if not check_password(str(data.get('current') or '')):
                    return self.send({'error': tr('The current password is wrong')}, 401)
                set_password(str(data.get('new') or ''))
                cookie = 'vault=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s' % (
                    new_session(self.headers.get('User-Agent') or ''), SESSION_DAYS * 86400, '; Secure' if self.https() else '')
                return self.send({'ok': True}, headers={'Set-Cookie': cookie})
            if path == '/api/language':
                lang = self.body().get('language')
                if lang not in LANGUAGES:
                    raise ValueError(tr('Unknown language'))
                set_setting('language', lang)
                return self.send({'language': lang})
        except LookupError as e:
            return self.send({'error': str(e)}, 404)
        except (ValueError, OSError, sqlite3.Error) as e:
            return self.send({'error': str(e)}, 409)
        return self.send({'error': tr('Not found')}, 404)


def ask_password():
    first = getpass.getpass('New password: ')
    if getpass.getpass('Again: ') != first:
        sys.exit('The two passwords differ')
    try:
        set_password(first)
    except ValueError as e:
        sys.exit(str(e))
    print('Password set; every browser has to sign in again.')


def main():
    parser = argparse.ArgumentParser(description='PAIStation Vault: your games, their versions and their saves.')
    sub = parser.add_subparsers(dest='command')
    serve = sub.add_parser('serve')
    serve.add_argument('--host', default=os.environ.get('VAULT_HOST', '127.0.0.1'))
    serve.add_argument('--port', type=int, default=int(os.environ.get('VAULT_PORT', '8790')))
    serve.add_argument('--tls', action='store_true', default=os.environ.get('VAULT_TLS') == '1', help='serve HTTPS with the certificate of "cert"')
    sub.add_parser('cert').add_argument('addresses', nargs='*')
    sub.add_parser('password')
    token = sub.add_parser('token')
    token.add_argument('name')
    sub.add_parser('check')
    args = parser.parse_args()
    # A folder given on purpose (on an external disk, say) is not created: if it is missing, its disk is
    if os.environ.get('VAULT_DATA') and not DATA.is_dir():
        print('The data folder %s does not exist: is its disk mounted?' % DATA, file=sys.stderr)
        return 1
    setup()
    if args.command == 'password':
        return ask_password()
    if args.command == 'token':
        print(new_token(args.name))
        return
    if args.command == 'check':
        return check()
    if args.command == 'cert':
        return cert(args.addresses)
    host = getattr(args, 'host', '127.0.0.1')
    port = getattr(args, 'port', 8790)
    if not setting('password'):
        print('No password yet: set it with "%s password" first.' % sys.argv[0], file=sys.stderr)
        return 1
    Uploads.clean()
    collect()
    server = Server((host, port), Handler)
    if getattr(args, 'tls', False):
        if not (TLS / 'cert.pem').exists():
            print('No certificate yet: make it with "%s cert" first.' % sys.argv[0], file=sys.stderr)
            return 1
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(TLS / 'cert.pem', TLS / 'key.pem')
        # The handshake happens in the request's thread, so a slow client does not hold up the others
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        server.tls = True
    log('PAIStation Vault on %s://%s:%d/ (data in %s)' % ('https' if server.tls else 'http', host, port, DATA))
    if server.tls:
        log('certificate fingerprint (SHA-256) %s' % fingerprint())
    server.serve_forever()


if __name__ == '__main__':
    sys.exit(main())
