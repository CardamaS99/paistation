# Controles de PAIStation

## Lo que tiene que enviar el mando (firmware de la Pico 2)

La Pico 2 se conecta por USB como **mando HID** (uso *Game Pad*). Así Linux lo ve como un mando estándar y lo entienden a la vez la interfaz (Chrome), ARMSX2 (SDL) y el traductor de la consola. Cada control debe llegar con este código:

| Control | En la carcasa | Código Linux |
|---|---|---|
| Botón de abajo | B | `BTN_SOUTH` |
| Botón de la derecha | A | `BTN_EAST` |
| Botón de arriba | X | `BTN_NORTH` |
| Botón de la izquierda | Y | `BTN_WEST` |
| L1 / R1 | L1 / R1 | `BTN_TL` / `BTN_TR` |
| L2 / R2 (Hall) | L2 / R2 | ejes `ABS_Z` / `ABS_RZ` **y además** `BTN_TL2` / `BTN_TR2` al pasar la mitad |
| Clic de los sticks | L3 / R3 | `BTN_THUMBL` / `BTN_THUMBR` |
| Select / Start | SELECT / START | `BTN_SELECT` / `BTN_START` |
| Botón especial | ★ | `BTN_MODE` |
| Cruceta | ↑ ↓ ← → | hat `ABS_HAT0X` / `ABS_HAT0Y` (−1, 0, 1) |
| Stick izquierdo / derecho | | `ABS_X`, `ABS_Y` / `ABS_RX`, `ABS_RY` |

- **Gatillos:** que manden también el botón digital. Chrome ignora los ejes `ABS_Z`/`ABS_RZ` en mandos que no conoce, así que sin el botón la pantalla de Controles no los ve. ARMSX2 sí usa el eje analógico.
- **Nombre:** que el dispositivo se llame con «PAIStation» o «Pico» en el nombre. La consola lo prefiere sobre cualquier otro mando conectado.
- **Comprobarlo:** Ajustes › Controles muestra en una línea los datos tal como llegan (botones pulsados y ejes).

## Perfiles por emulador

- **Dónde se definen:** cada emulador declara en `systems.json` → `emulator.controls`:
  - `buttons`: los botones de la consola emulada;
  - `specials`: las acciones especiales con su atajo de teclado;
  - `defaults`: la asignación de fábrica (`buttons` = al pulsar, `combos` = con ★).
- **Dónde se guardan los cambios:** en `~/.local/share/paistation/controls.json`, que solo guarda lo que se cambia.
- **Cuándo se aplican:** al abrir un juego, la consola escribe la asignación en la configuración del propio emulador:
  - ARMSX2 (PCSX2 en un PC): `PCSX2.ini` › `[Pad1]`, con nombres SDL (las asignaciones de teclado se respetan). Ojo: SDL lee `BTN_NORTH` como el botón de la izquierda (en Linux comparte código con `BTN_X`), así que la consola escribe el de arriba como `FaceWest` y el de la izquierda como `FaceNorth`;
  - DuckStation: `settings.ini` › `[Pad1]`, igual que ARMSX2 pero con los nombres de SDL 3 (`A B X Y`, con el mismo cruce: el de arriba es `X`) y los sticks fijos;
  - mupen64plus: `mupen64plus.cfg` › `[Input-SDL-Control1…4]`, con los números de botón crudos de SDL (abajo 0, derecha 1, arriba 2, izquierda 3, L1 4, R1 5, L2 6, R2 7, SELECT 8, START 9, L3 11, R3 12; la cruceta es el hat 0). Cada botón del N64 admite una asignación de cada tipo, así que si dos botones de la consola hacen lo mismo, el segundo usa el eje del gatillo o el hat. El stick izquierdo es el del N64 y el derecho, los botones C;
  - Dolphin: `GCPadNew.ini` › `[GCPad1…4]`, con los nombres del kernel (`SOUTH`, `TL2`…) y el mando por su nombre (`evdev/0/PAIStation mando`); el stick derecho es el C-Stick y los gatillos analógicos, L y R;
  - melonDS y mGBA: el teclado (`melonDS.toml` › `[Instance0.Keyboard]`, `config.ini` › `[gb.input.QT_K]` / `[gba.input.QT_K]`); melonDS además desactiva `[Instance0.Joystick]`.
- **El traductor:** mientras dura la partida, `InputBridge` en `server.py` lee el mando. Mantener ★ y pulsar otro botón ejecuta la combinación del perfil pulsando el atajo del emulador en un teclado virtual (`/dev/uinput`).
  - **DS, GB, GBC, GBA:** traduce todos los botones, porque melonDS y mGBA van con el teclado. Por eso las combinaciones no llegan al juego. (mGBA lee además la cruceta y el stick izquierdo por su cuenta.)
  - **PS2, PS1, N64, GameCube:** el emulador lee el mando por su cuenta (sticks analógicos, gatillos), así que el traductor solo hace las combinaciones. El segundo botón de la combinación también llega al juego.
  - Un atajo puede llevar modificador: `KEY_LEFTSHIFT+KEY_F1` pulsa Mayúsculas y, 50 ms después, F1 (Dolphin necesita ver primero el modificador; si llegan a la vez lo toma por F1 solo, que es cargar).
- **Salir del juego:** la acción «Salir del juego» la hace la propia consola y vale en cualquier emulador.
- **Menú de pausa de la consola:** ★ solo (pulsado y soltado en menos de 0,8 s, sin otro botón) o tres dedos mantenidos 1,5 s en la pantalla. La consola para el emulador (`SIGSTOP` a todo su grupo de procesos) y pone la interfaz delante (`wlrctl` en labwc, `wmctrl` en X11). Mientras está abierto, el traductor se queda los mandos en exclusiva (`EVIOCGRAB`), así que el emulador parado no acumula pulsaciones, y los convierte en las teclas de la interfaz: cruceta y stick izquierdo → flechas, A → Intro, B → Esc. ★ o B vuelven al juego. Desde ahí se cambian el volumen y el brillo, se guarda o carga el estado, se abren Controles y Bluetooth o se cierra el juego. Los cambios de combinaciones se aplican al continuar; en PS2, PS1, N64 y GameCube, los de botones, la próxima vez que se abra el juego.

### Combinaciones de fábrica

| ★ + | PS2 y PS1 | N64 | GameCube | DS | GB, GBC, GBA |
|---|---|---|---|---|---|
| X | Captura | Captura | Captura | Cerrar / abrir la tapa | Guardar en otra ranura (menú) |
| Y | — | — | — | Soplar al micrófono (mientras se mantiene) | Cargar de otra ranura (menú) |
| L1 | Cargar estado | Cargar estado | Cargar estado | Intercambiar pantallas | Cargar estado |
| R1 | Guardar estado | Guardar estado | Guardar estado | Cambiar la pantalla grande | Guardar estado |
| L2 | Cambiar de ranura | Cambiar de ranura | — | — | Rebobinar (mientras se mantiene) |
| R2 | Avance rápido | Avance rápido | Sin límite de velocidad | Avance rápido | Avance rápido (mientras se mantiene) |
| START | Menú de pausa | Pausa | Pausa | Pausa | Pausa |
| SELECT | Salir del juego | Salir del juego | Salir del juego | Salir del juego | Salir del juego |

Los botones del juego también siguen las letras de la carcasa en las consolas de Nintendo (A a la derecha, B abajo). En N64, Z es L2; en GameCube, Z es R1 y los gatillos L y R son L2 y R2.

## El móvil como mando

Con Ajustes › Mando remoto activado, cada móvil conectado es un mando virtual más, `PAIStation phone N`, que envía exactamente los mismos códigos que la tabla de arriba (los gatillos del móvil son digitales: eje al máximo y botón a la vez). Por eso todo lo de este documento vale igual para el móvil: la interfaz, los perfiles, las combinaciones con ★ y el traductor, que lee todos los mandos conectados, también los que llegan a mitad de partida.

- **Página:** `web/gamepad.html`, servida en el puerto 8081. Táctil con varios dedos a la vez: sticks flotantes (la base aparece donde pones el pulgar), cruceta de 8 direcciones, y un dedo entre dos de A B X Y pulsa los dos.
- **Mensajes** (WebSocket `/ws`, JSON): primero `{"token"}` o `{"pin"}`; luego `{"b": "south", "v": 1}` para botones, `{"s": "l", "x": 0.5, "y": -1}` para sticks, `{"p": t}` cada segundo (la consola responde con el juego abierto y su color) y `{"r": 1}` para soltarlo todo.
- **Jugador 2 en PS2 y PS1:** la consola copia la asignación de `[Pad1]` (`SDL-0`) a `[Pad2]` (`SDL-1`), sin el teclado.
- **N64 y GameCube:** cada mando conectado al abrir el juego es un jugador (hasta 4); los que lleguen después no cuentan hasta el siguiente juego. El mando de la consola es siempre el jugador 1 y los móviles van detrás (un móvil que se acaba de desconectar conserva su mando un minuto y también cuenta).

## Probar sin el mando real

`setup/virtual_gamepad.py` crea un mando que envía exactamente lo de la tabla de arriba:

```bash
python3 ~/paistation/setup/virtual_gamepad.py north home+north:2 lstick=1,0:2 r2:1 wait:1
```

Necesita acceso a `/dev/uinput`, que da `sudo paistation setup-permissions`.
