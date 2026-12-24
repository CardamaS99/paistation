#!/usr/bin/env python3
"""Pushes this console's games, covers and saves to a PAIStation Vault.

Runs on the console, with its backend running (it reads the library the console already identified).
Sends only what the vault does not have: files go by their SHA-256, and a save that has not changed
since the last push is not added again. Hashes are remembered between runs, so a second push of a
10 GB library takes seconds.

Usage: push.py [--server URL] [--key KEY] [--cert FILE] [--save] [--only games|saves] [--dry-run]
  --server, --key   the vault and a device key (Vault › Settings › Devices); --save keeps them in
                    ~/.config/paistation/vault.json for the next runs
  --cert            the vault's own certificate (its tls/cert.pem), for a vault that serves HTTPS with
                    a self-signed one (vault.py serve --tls)
"""
import argparse
import glob
import hashlib
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402  the console's backend: its systems, with the emulators of this processor

CONFIG = Path.home() / '.config' / 'paistation' / 'vault.json'
HASHES = server.DATA / 'vault-hashes.json'
CONSOLE = 'http://127.0.0.1:%d' % server.PORT
PIECE = 32 << 20


class Vault:
    def __init__(self, url, key, cert=None):
        self.url, self.key = url.rstrip('/'), key
        self.context = ssl.create_default_context(cafile=cert) if cert else None

    def request(self, method, path, body=None, raw=None):
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=300, context=self.context) as r:
                return json.loads(r.read() or b'{}')
        except urllib.error.HTTPError as e:
            try:
                message = json.loads(e.read()).get('error')
            except ValueError:
                message = None
            raise RuntimeError('%s %s: %s' % (method, path, message or e.reason))

    def upload(self, path, size):
        uid = self.request('POST', '/api/uploads', {'size': size})['id']
        offset, done = 0, time.time()
        with open(path, 'rb') as f:
            while True:
                f.seek(offset)
                piece = f.read(PIECE)
                for attempt in range(5):
                    try:
                        r = self.request('PUT', '/api/uploads/%s?offset=%d' % (uid, offset), raw=piece)
                        break
                    except (OSError, RuntimeError):
                        if attempt == 4:
                            raise
                        time.sleep(2 * (attempt + 1))
                        offset = self.request('GET', '/api/uploads/' + uid)['received']
                        f.seek(offset)
                        piece = f.read(PIECE)
                offset = r['received']
                if size > PIECE:
                    rate = offset / max(time.time() - done, 0.1) / 1e6
                    print('\r    %3d %%  %.0f MB/s' % (offset * 100 // max(size, 1), rate), end='', flush=True)
                if r.get('sha256'):
                    if size > PIECE:
                        print()
                    return r['sha256']


class Hashes:
    """SHA-256 of the console's files, kept by path, size and modification time."""
    def __init__(self):
        try:
            self.known = json.loads(HASHES.read_text())
        except (OSError, ValueError):
            self.known = {}

    def of(self, path):
        st = path.stat()
        key = str(path)
        hit = self.known.get(key)
        if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
            return hit[2]
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(8 << 20), b''):
                h.update(chunk)
        self.known[key] = [st.st_size, st.st_mtime_ns, h.hexdigest()]
        return h.hexdigest()

    def save(self):
        HASHES.write_text(json.dumps(self.known))


def game_files(rom):
    """A game's files: the ROM, and for a .cue or .m3u the files it lists."""
    out = [rom]
    if rom.suffix.lower() in ('.cue', '.m3u'):
        for line in rom.read_text(errors='replace').splitlines():
            line = line.strip()
            name = None
            if rom.suffix.lower() == '.cue' and line.upper().startswith('FILE '):
                name = line[5:].rsplit(' ', 1)[0].strip().strip('"')
            elif rom.suffix.lower() == '.m3u' and line and not line.startswith('#'):
                name = line
            if name and (rom.parent / name).is_file():
                out += game_files(rom.parent / name)
    return list(dict.fromkeys(out))


def found(spec, system, rom, game):
    """The files a systems.json "saves"/"savestates"/"memcards" entry finds for a game (or for none)."""
    if not spec:
        return []
    fields = {k: glob.escape(str(game[k])) for k in ('serial', 'md5', 'dat_name') if game and game.get(k)}
    if rom:
        fields['stem'] = glob.escape(rom.stem)
    folder = Path(server.expand(spec['dir'], system, rom))
    out = []
    for pattern in spec['glob'] if isinstance(spec['glob'], list) else [spec['glob']]:
        try:
            pattern = pattern.format(**fields)
        except KeyError:  # the game lacks what the emulator names its files by
            continue
        out += [p for p in folder.glob(pattern) if p.is_file()]
    return sorted(set(out))


def send(vault, hashes, paths, dry):
    """Uploads the files the vault lacks; returns {path: sha256}."""
    shas = {p: hashes.of(p) for p in paths}
    missing = set(vault.request('POST', '/api/blobs/missing', {'hashes': list(set(shas.values()))})['missing'])
    for p, sha in shas.items():
        if sha in missing:
            print('  ↑ %s (%s)' % (p.name, size_text(p.stat().st_size)))
            if not dry:
                got = vault.upload(p, p.stat().st_size)
                if got != sha:
                    raise RuntimeError('%s changed while it was being sent' % p)
            missing.discard(sha)
    return shas


def size_text(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return '%.1f %s' % (n, unit) if unit != 'B' else '%d B' % n
        n /= 1024


def console_library():
    try:
        with urllib.request.urlopen(CONSOLE + '/api/library', timeout=30) as r:
            return json.loads(r.read())
    except OSError as e:
        sys.exit('The console is not running (%s): start it with "paistation"' % e)


def cover(game):
    url = (game.get('art') or {}).get('boxart')
    if not url:
        return None
    try:
        with urllib.request.urlopen(CONSOLE + url, timeout=30) as r:
            return r.read()
    except OSError:
        return None


def main():
    parser = argparse.ArgumentParser(description="Push this console's games and saves to a PAIStation Vault.")
    parser.add_argument('--server')
    parser.add_argument('--key')
    parser.add_argument('--cert', help="the vault's certificate, if it is self-signed")
    parser.add_argument('--save', action='store_true', help='remember the server and key')
    parser.add_argument('--only', choices=('games', 'saves'))
    parser.add_argument('--dry-run', action='store_true', help='say what would be sent, send nothing')
    args = parser.parse_args()
    try:
        config = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        config = {}
    url, key = args.server or config.get('server'), args.key or config.get('key')
    cert = str(Path(args.cert).resolve()) if args.cert else config.get('cert')
    if not url or not key:
        sys.exit('Which vault? Pass --server URL --key KEY (add --save to remember them)')
    if args.save:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps({'server': url, 'key': key, 'cert': cert}))
        os.chmod(CONFIG, 0o600)
    vault = Vault(url, key, cert)
    hashes = Hashes()
    library = console_library()
    totals = {'added': 0, 'version': 0, 'same': 0, 'saves': 0}
    try:
        for game in library['games']:
            system = server.SYSTEM.get(game['system'])
            if not system:
                continue
            rom = server.GAMES / game['file']
            print('%s · %s' % (system['short'], game['title']))
            gid = None
            if args.only != 'saves' and rom.exists():
                shas = send(vault, hashes, game_files(rom), args.dry_run)
                art = cover(game)
                art_sha = None
                if art:
                    art_sha = hashlib.sha256(art).hexdigest()
                    if not args.dry_run and vault.request('POST', '/api/blobs/missing', {'hashes': [art_sha]})['missing']:
                        tmp = server.DATA / 'vault-cover.tmp'
                        tmp.write_bytes(art)
                        vault.upload(tmp, len(art))
                        tmp.unlink()
                if not args.dry_run:
                    r = vault.request('POST', '/api/sync/game', {
                        'system': game['system'], 'title': game['title'], 'serial': game.get('serial'), 'region': game.get('region'),
                        'dat_name': game.get('dat_name'), 'cover': art_sha,
                        'files': [{'name': p.name, 'sha256': s} for p, s in shas.items()]})
                    gid = r['id']
                    totals[r['status']] += 1
                    if r['status'] != 'same':
                        print('  %s' % {'added': 'added to the vault', 'version': 'the files differ: kept as a new version'}[r['status']])
            if args.only == 'games':
                continue
            emulator = system['emulator']
            saves = [('save', p) for p in found(emulator.get('saves'), system, rom, game)]
            saves += [('state', p) for p in found(emulator.get('savestates'), system, rom, game)]
            if not saves:
                continue
            shas = send(vault, hashes, [p for _, p in saves], args.dry_run)
            for kind, p in saves:
                if args.dry_run:
                    print('  save %s' % p.name)
                    continue
                if gid is None:  # --only saves: the game has to be in the vault already
                    gid = vault.request('POST', '/api/sync/game', {
                        'system': game['system'], 'title': game['title'], 'serial': game.get('serial'),
                        'files': [{'name': f.name, 'sha256': hashes.of(f)} for f in game_files(rom)]})['id']
                r = vault.request('POST', '/api/sync/save', {'game': gid, 'kind': kind, 'name': p.name, 'sha256': shas[p],
                                                             'mtime': int(p.stat().st_mtime)})
                if r['new']:
                    totals['saves'] += 1
                    print('  save %s' % p.name)
        # Memory cards shared by every game of a system (PS2)
        if args.only != 'games':
            done = set()
            for system in server.SYSTEMS:
                spec = system['emulator'].get('memcards')
                if not spec or json.dumps(spec) in done:
                    continue
                done.add(json.dumps(spec))
                cards = found(spec, system, None, None)
                if not cards:
                    continue
                print('%s · memory cards' % system['short'])
                shas = send(vault, hashes, cards, args.dry_run)
                for p in cards:
                    if not args.dry_run and vault.request('POST', '/api/sync/save', {'system': system['id'], 'kind': 'memcard', 'name': p.name,
                                                                                     'sha256': shas[p], 'mtime': int(p.stat().st_mtime)})['new']:
                        totals['saves'] += 1
                        print('  card %s' % p.name)
    except RuntimeError as e:
        sys.exit(str(e))
    finally:
        hashes.save()
    print('\nDone: %(added)d games added, %(version)d new versions, %(same)d already there, %(saves)d new saves.' % totals)


if __name__ == '__main__':
    main()
