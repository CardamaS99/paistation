#!/usr/bin/env python3
"""Virtual PAIStation controller for testing without the real buttons (needs /dev/uinput access).

It reports exactly what the Pico 2 firmware should report (see CONTROLS.md): standard Linux
gamepad buttons, D-pad on the hat, sticks on X/Y and RX/RY, analog triggers on Z/RZ plus their
digital button. It is the same virtual controller a phone becomes when used as a controller.

Usage: virtual_gamepad.py STEP [STEP ...]
  north           press and release
  home+north      hold home, tap north, release home
  north:3         hold for 3 seconds
  lstick=1,0:2    push the left stick right for 2 seconds (also rstick)
  r2=0.8:1        pull the right trigger to 80 % for 1 second
  wait:2          do nothing for 2 seconds
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from server import VirtualGamepad  # noqa: E402


def run(pad, step):
    head, _, secs = step.partition(':')
    name, _, value = head.partition('=')
    if name == 'wait':
        time.sleep(float(secs or 1))
    elif name in ('lstick', 'rstick'):
        x, y = (float(v) for v in (value or '0,0').split(','))
        pad.stick(name[0], x, y)
        time.sleep(float(secs or 1))
        pad.stick(name[0], 0, 0)
    elif name in ('l2', 'r2') and value:
        pad.trigger(name, float(value))
        time.sleep(float(secs or 1))
        pad.trigger(name, 0)
    else:
        names = name.split('+')
        for n in names:
            pad.button(n, True)
            time.sleep(0.15)
        time.sleep(float(secs or 0.2))
        for n in reversed(names):
            pad.button(n, False)
            time.sleep(0.1)
    time.sleep(0.3)


if __name__ == '__main__':
    device = VirtualGamepad('PAIStation virtual gamepad')
    time.sleep(1.0)  # let udev, SDL and the browser notice the new device
    try:
        for s in sys.argv[1:]:
            run(device, s)
    finally:
        device.close()
