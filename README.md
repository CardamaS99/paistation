# PAIStation

Interfaz de una consola portátil de emulación hecha con una **Raspberry Pi 5**, una pantalla táctil y una batería Geekworm X1203. La interfaz muestra tus juegos con su carátula, se maneja con mando, con el dedo o con el teclado, y abre cada juego en su emulador, ya configurado para el mando. También funciona en un PC con Linux.

![Biblioteca de PAIStation](docs/library.jpg)

- **Biblioteca:** reconoce cada juego por su número de serie o su checksum y, con Internet, descarga su nombre y su carátula de las bases de datos de [libretro](https://github.com/libretro). Se pueden marcar favoritos y ver los estados guardados de cada juego.
- **Un solo mando para todo:** la consola escribe la configuración de cada emulador antes de abrir el juego. Con el botón especial **★** se guarda o carga el estado, se pausa o se sale (**★ + SELECT**). Todo se cambia desde Ajustes › Controles.
- **Subir juegos desde el móvil o el PC** con una página web protegida con PIN (y un código QR). Acepta `.zip` y `.7z`.
- **El móvil como mando:** hasta 4 móviles por Wi-Fi, para jugar a dobles.
- **Ajustes de la consola:** Wi-Fi (también eduroam), SSH, brillo, batería y apagado, sin teclado ni ratón.
- **En gallego, español o inglés:** Ajustes › Idioma cambia la interfaz, la página de subida y el mando del móvil.

## Sistemas

| Sistema | Carpeta | Formatos | Raspberry Pi 5 | PC (x86_64) |
|---|---|---|---|---|
| PlayStation 2 | `PS2` | `.iso .chd .cso .zso` | ARMSX2 2.9 | PCSX2 2.8 |
| PlayStation | `PS1` | `.cue` (con sus `.bin`) `.chd .pbp .m3u` | DuckStation | DuckStation |
| GameCube | `GC` | `.rvz .iso .gcm .ciso .gcz` | Dolphin (paquete de Debian) | Dolphin (paquete o Flathub) |
| Nintendo 64 | `N64` | `.z64 .n64 .v64` | mupen64plus + GLideN64, incluido en el `.deb` | mupen64plus + GLideN64, se compila al instalar |
| Nintendo DS | `DS` | `.nds` | melonDS 1.1 | melonDS 1.1 |
| Game Boy Advance, Color y clásica | `GBA` `GBC` `GB` | `.gba .gbc .gb` | mGBA | mGBA |

PAIStation no incluye juegos ni BIOS: usa copias de los tuyos.

## Instalar en una Raspberry Pi 5

Necesitas **Raspberry Pi OS 13 (trixie) de 64 bits con escritorio**. Descarga el paquete de la [última versión](https://github.com/CardamaS99/paistation/releases/latest) (aquí, la 0.7) e instálalo:

```bash
wget https://github.com/CardamaS99/paistation/releases/download/v0.7/paistation_0.7_arm64.deb
sudo apt install ./paistation_0.7_arm64.deb
sudo paistation setup-permissions
paistation install
paistation autostart on
```

- `apt` instala la aplicación en `/opt/paistation` junto con lo que necesita: Chromium, mGBA, Dolphin y el emulador de N64 ya compilado para la Pi 5.
- `sudo paistation setup-permissions` deja que la interfaz gestione el Wi-Fi y el SSH y cree mandos virtuales (los de los móviles).
- `paistation install` crea las carpetas de juegos y descarga el resto de emuladores: ARMSX2, DuckStation y melonDS, unos 180 MB.
- `paistation autostart on` abre la consola al iniciar sesión. Sin esta orden, PAIStation se abre desde el menú de aplicaciones o con `paistation`.

Cierra la sesión y vuelve a entrar (o reinicia) para que los permisos de los mandos se apliquen.

**Hardware.** Solo hace falta la Pi 5 y una pantalla. Con la [Touch Display 2](https://www.raspberrypi.com/products/touch-display-2/) se puede usar el dedo y salir de un juego manteniendo tres dedos 2 segundos. La [Geekworm X1203](https://wiki.geekworm.com/X1203) muestra la batería en pantalla. [CONTROLS.md](CONTROLS.md) describe qué debe enviar el mando de la consola: cualquier mando USB o Bluetooth también vale.

## Instalar en otro sistema (PC con Ubuntu, Debian…)

El instalador funciona en las distribuciones que usan `apt`, con procesador x86_64 (un PC normal) o ARM64:
- Ubuntu 24.04 o posterior.
- Debian 13 o posterior.
- Raspberry Pi OS.

Necesitas una sesión de escritorio (Wayland o X11) y una tarjeta gráfica con OpenGL y Vulkan, como la de cualquier PC de los últimos años.

```bash
sudo apt install git
git clone https://github.com/CardamaS99/paistation.git ~/paistation
cd ~/paistation
./install.sh
```

`install.sh` hace lo mismo que el paquete de la Pi:
1. Instala Python, Chromium y las bibliotecas que faltan.
2. Configura los permisos (pide la contraseña de `sudo`).
3. Crea el comando `paistation` en `~/.local/bin`.
4. Descarga los emuladores. En un PC se usa PCSX2 en lugar de ARMSX2. Si la distribución no tiene Dolphin, como Ubuntu, se instala el de Flathub. El emulador de N64 se compila en unos minutos.

Con `./install.sh --autostart` la consola se abre además al iniciar sesión, útil si el PC va a funcionar como consola.

Al terminar, cierra la sesión y vuelve a entrar. Después abre **PAIStation** desde el menú de aplicaciones o con `paistation`. Se abre a pantalla completa: para volver al escritorio, ve a Ajustes › Sistema › Salir al escritorio o pulsa Alt+F4.

Para actualizar:

```bash
cd ~/paistation && git pull && paistation emulators && paistation restart
```

**Otras distribuciones** (Fedora, Arch…): el instalador no las cubre, pero la aplicación es la misma. Necesitas:
- Python 3 con `qrcode`, `py7zr` y `Pillow`.
- Chromium o Chrome.
- Cada emulador en su carpeta de `~/Emulators`, como explica [`setup/emulators.sh`](setup/emulators.sh). Los AppImage van descomprimidos, con `--appimage-extract`.

## Juegos y BIOS

- **Juegos:** en `~/Games/<carpeta>`, con las carpetas de la tabla. También se pueden subir desde Ajustes › Subir juegos: la consola muestra una dirección, un PIN y un QR para abrir la página en el móvil o el PC. Acepta los formatos de la tabla y `.zip` o `.7z` con juegos dentro: un `.cue` llega con sus `.bin`. Los `.iso` y `.chd` pueden ser de dos sistemas, así que la consola mira dentro para decidir.
- **BIOS:** PS2 y PlayStation usan la carpeta `~/Emulators/bios`. Las de PS2 ocupan 4 MB. DuckStation arranca los juegos de PlayStation con la BIOS de PS2, que lleva dentro la de PS1, y elige la de la región del juego. El resto de sistemas no necesitan BIOS. Ajustes › Emuladores muestra qué BIOS se está usando.
- **Nombres y carátulas:** la primera vez que hay juegos de un sistema y conexión, la consola descarga su base de datos de libretro (No-Intro y Redump). Con ella reconoce cada juego aunque el archivo tenga otro nombre (`Pokemon-Amarillo.gb` → «Pokemon - Edicion Amarilla») y descarga su carátula. Si no hay carátula, o no es la buena, el botón «Carátula» de la página de subida permite subir una imagen o hacer una foto a la caja con el móvil.

## Uso

| | Mando | Teclado |
|---|---|---|
| Moverse | cruceta o stick | flechas |
| Jugar / aceptar | A | Intro |
| Volver | B | Esc |
| Ficha del juego | Y | `y` |
| Favorito | X | `x` |
| Cambiar de sistema | L1 / R1 | `q` / `e` |
| Ajustes | START | `s` |

- **Durante el juego**, con el botón especial ★ (el botón central del mando):
  - ★ + SELECT sale del juego.
  - ★ + R1 guarda el estado y ★ + L1 lo carga.
  - ★ + START abre el menú del emulador.
  - Las combinaciones de cada sistema se cambian en Ajustes › Controles. En la pantalla táctil, mantener tres dedos 2 segundos también sale del juego.
- **Mando remoto** (Ajustes › Mando remoto): el móvil, conectado a la misma Wi-Fi, abre la página con el QR y se convierte en un mando más.
  - La primera vez pide el PIN y después se conecta solo.
  - En iPhone, abre el QR en Safari y añade la página a la pantalla de inicio para quitar las barras.
  - Hasta 4 móviles. Si uno se desconecta, su mando se mantiene un minuto.
- **Acceso SSH** (Ajustes › Acceso SSH): activa el servidor SSH y muestra cómo conectarse, útil cuando la carcasa está cerrada.

Detalles del mando, de los perfiles de cada emulador y de las combinaciones en [CONTROLS.md](CONTROLS.md).

## Cómo está hecho

| Archivo | Qué hace |
|---|---|
| `server.py` | Servidor en `127.0.0.1:8777`, solo con la biblioteca estándar de Python. Busca y reconoce los juegos, abre y cierra los emuladores, escribe su configuración y traduce las combinaciones con ★ a los atajos de cada emulador. También gestiona la batería, el Wi-Fi, el SSH y los servidores de subida (puerto 8080) y del mando remoto (8081). |
| `systems.json` | Sistemas y emuladores: carpeta, formatos, cómo se lanza cada emulador, los ajustes que la consola fija antes de cada partida (`preset`) y los que se cambian desde la interfaz. Para añadir un sistema solo se toca este archivo. Varios sistemas pueden compartir emulador (`"use"`), y `"arch"` cambia de emulador según el procesador (ARMSX2 en ARM, PCSX2 en PC). |
| `web/` | La interfaz (HTML, CSS y JavaScript sin dependencias), la página de subida (`upload.html`) y el mando del móvil (`gamepad.html`). `i18n.js` y `i18n/` llevan los idiomas. |
| `paistation` | El comando: abre la consola (servidor + Chromium a pantalla completa) y hace la instalación (`install`, `emulators`, `setup-permissions`, `autostart`). |
| `setup/emulators.sh` | Instala los emuladores de cada procesador en `~/Emulators/<emulador>`, cada uno con un archivo `VERSION`. |
| `setup/permissions.sh` | Permisos de sistema: Wi-Fi (polkit), activar y desactivar SSH (sudoers) y `/dev/uinput` para los mandos virtuales. |
| `setup/virtual_gamepad.py` | Mando de prueba que envía lo mismo que enviará el mando de la consola. |
| `install.sh` | Instalación desde el código, en cualquier distribución con `apt`. |
| `packaging/build-deb.sh` | Genera el `.deb` para la Raspberry Pi 5. |
| `tools/check_translations.py` | Comprueba que todos los textos tienen su traducción. |
| `deploy.sh` | Desarrollo: copia el código a `~/paistation` en la Pi y reinicia la interfaz. |

**Dónde guarda las cosas:**
- **Datos de la interfaz** (estado, carátulas, bases de datos, idioma, logs de los emuladores): `~/.local/share/paistation`.
- **Log del servidor:** `/tmp/paistation.log`.
- **Emuladores:** `~/Emulators`, con su configuración en `~/Emulators/data` (PS2) o en las carpetas de siempre de cada uno (`~/.config/…`).

**Pantallas para desarrollo:** `http://127.0.0.1:8777/#game=<id>` y `#settings=<sección>` abren una pantalla directamente. Las secciones son `library`, `upload`, `emulators`, `controls`, `remote`, `display`, `language`, `power`, `wifi`, `ssh` y `system`.

**Recuperación tras reiniciar:** si el servidor se reinicia con un juego abierto, al arrancar recupera el emulador que sigue en marcha, con las combinaciones de ★, la salida con tres dedos y el tiempo de juego.

**Idiomas.** El código está en inglés: cada texto de la interfaz pasa por `t('…')` en las páginas y por `tr('…')` en `server.py`, y `web/i18n/gl.json` y `web/i18n/es.json` tienen su traducción (el inglés no necesita archivo). Al añadir o cambiar un texto, tradúcelo en los dos archivos y comprueba que no falta nada:

```bash
python3 tools/check_translations.py
```

Para añadir otro idioma: crea `web/i18n/<código>.json` y añade el código a `LANGS` en `web/i18n.js` y a `Language.CHOICES` en `server.py`.

**Generar el paquete de la Pi 5.** Hace falta la carpeta `~/Emulators/mupen64plus` de una Pi 5 en la que se haya compilado el emulador con `setup/emulators.sh`:

```bash
packaging/build-deb.sh path/to/mupen64plus     # deja dist/paistation_<versión>_arm64.deb
```

## Licencia

- **PAIStation:** licencia [MIT](LICENSE).
- **Tipografías** (`web/fonts`): Archivo e IBM Plex Mono, con licencia SIL Open Font License.
- **Emuladores:** cada uno mantiene su propia licencia. El paquete de la Pi 5 incluye mupen64plus y GLideN64 compilados (GPL-2.0). Sus fuentes exactas se publican con cada versión y los commits están en `/opt/paistation/emulators/mupen64plus/SOURCES`.
