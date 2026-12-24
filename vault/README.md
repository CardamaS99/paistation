# PAIStation Vault

A private home for your games: every ROM and disc with its cover, the versions of each one (the original dump, patches such as translations or remasters, complete modified copies) and the history of its saves. It is password protected and meant for one person. It runs on any Linux machine with Python 3.10 or later and needs nothing else.

- **Versions.** A game starts with its original files, and you can add more versions to it:
  - **A patch** (`.ips`, `.ups`, `.bps` or `.xdelta`) applied over another version. The vault keeps only the patch, and applies it when you download the version. It also checks that the patch fits that dump.
  - **A complete modified copy**, such as a remaster that comes as a whole new ISO.
  - **Another original dump**, for example from another region.
- **Saves.** The game's own saves, the emulator's save states and the PS2 memory cards. Uploading a file again keeps the earlier copies, so you can go back to any of them. Each copy says when it was made and which device sent it.
- **No duplicates.** Files are stored once each by their SHA-256. Two versions that share a `.bin` keep only one copy of it.
- **Large uploads.** Files go up in 8 MB pieces, so a 4 GB disc survives a dropped connection.
- **From the console.** `push.py` sends the console's library, covers and saves, and adds only what changed. The second time, it takes seconds.
- **Download all.** One zip with the newest version of every game (or of one system), laid out like the console's `Games` folder: `Games/PS2/…`, `Games/DS/…`. Unzip it in your home folder on the console.

## Run it

```bash
git clone https://github.com/CardamaS99/paistation.git
python3 paistation/vault/vault.py password      # asked twice, at least 10 characters
python3 paistation/vault/vault.py serve         # http://127.0.0.1:8790
```

The data lives in `~/.local/share/paistation-vault` (or `$VAULT_DATA`): `vault.db` and `blobs/`, the files themselves. Copy that folder to back the vault up. `vault.py check` compares the files on disk with the database.

To start it at boot, `paistation-vault.service` is a systemd unit. Edit `User` and the paths in it, then:

```bash
sudo cp paistation/vault/paistation-vault.service /etc/systemd/system/
sudo systemctl enable --now paistation-vault
```

On a desktop PC whose data lives on an external disk, a user service fits better, because the disk is only mounted while you are logged in. Save this as `~/.config/systemd/user/paistation-vault.service` and run `systemctl --user enable --now paistation-vault`:

```ini
[Unit]
Description=PAIStation Vault

[Service]
Environment=VAULT_DATA=/media/you/disk/Games
ExecStart=/usr/bin/python3 %h/paistation/vault/vault.py serve
Restart=always
RestartSec=30

[Install]
WantedBy=default.target
```

The vault does not start until the disk is mounted: a `VAULT_DATA` folder that is missing is not created, and the service tries again every 30 s.

## Reach it from outside, safely

The vault only listens on `127.0.0.1`. Do not expose it on its own: put HTTPS in front of it.

- **Tailscale (recommended).** The vault stays out of the internet, and only your own devices reach it, with HTTPS:
  ```bash
  sudo tailscale serve --bg 8790
  ```
  The vault is then at `https://<machine>.<tailnet>.ts.net`, from your phone, your PC and the console once they join your tailnet.
- **Your own domain with Caddy**, if it has to be on the internet. Caddy gets the certificate by itself:
  ```
  vault.example.com {
      reverse_proxy 127.0.0.1:8790
  }
  ```
  Caddy tells the vault that the connection is HTTPS, so the session cookie is only sent over HTTPS.
- **A private network you already have**, such as your work's VPN. The vault serves HTTPS itself, with a self-signed certificate:
  ```bash
  python3 paistation/vault/vault.py cert                     # add other names or addresses as arguments
  python3 paistation/vault/vault.py serve --host 0.0.0.0 --tls
  ```
  `cert` prints the certificate's SHA-256 fingerprint. The first time a browser opens the vault it warns that it does not know the certificate: check that the fingerprint matches, and accept it. Open the port in the firewall only for the addresses that should reach the vault, for example `sudo ufw allow from 10.8.0.0/24 to any port 8790 proto tcp`.

After 5 wrong passwords from one address, sign-in waits 30 s, then twice as long after each new failure.

## Push the console's games

On the vault's website, open **Settings › Devices › New key**. Then, on the console:

```bash
python3 ~/paistation/vault/push.py --server https://vault.example.com --key pv_... --save
```

For a vault with a self-signed certificate, copy its `tls/cert.pem` to the console and add `--cert cert.pem`.

`--save` remembers the server, the key and the certificate in `~/.config/paistation/vault.json`, so the next time a plain `push.py` is enough. Other options:

- `--dry-run` shows what would be sent, without sending anything.
- `--only games` and `--only saves` send just one of the two.

The console has to be running, because `push.py` reads the library it already identified (titles, serials, covers).

`systems.json` says where each emulator keeps its saves:

| Emulator | What is sent |
|---|---|
| mGBA, melonDS | the `.sav` next to the ROM |
| mupen64plus | the `.sra`, `.eep`, `.fla` and `.mpk` files of the game |
| DuckStation | the game's memory card |
| Dolphin | the game's `.gci` files |
| ARMSX2 / PCSX2 | the memory cards, shared by all games |

Save states are sent too.

If the console's files for a game differ from every version in the vault (another dump, a patched ROM), they are kept as a new version named after the device that sent them.

## How it works

| File | What it does |
|---|---|
| `vault.py` | The server: standard library only, with SQLite for the data. The API is described at the top of the file. Signing in uses the password (PBKDF2, 600 000 rounds) and gives a 30-day cookie; devices use their keys. Changes made with the cookie need the `X-Vault` header, which another website cannot send: that is the protection against CSRF. |
| `push.py` | The console's side. It imports the console's `server.py` to know its systems and where each emulator saves. |
| `web/` | The website: `index.html`, `vault.js` and `vault.css`. It uses the console's fonts and `web/i18n.js`. Its Galician and Spanish texts are in `web/i18n/`, and `tools/check_translations.py` checks them too. |
