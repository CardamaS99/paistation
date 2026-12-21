#!/bin/bash
# One-time system setup for PAIStation, for the user who runs the console:
#   sudo paistation setup-permissions       (or: sudo bash setup/permissions.sh [user])
#   - polkit: the console UI may manage Wi-Fi, also when it was started over SSH
#   - sudoers: the console UI may switch the SSH server on and off (and nothing else)
#   - uinput: the input translator and the phones' gamepads may create virtual devices (users in 'input')
set -euo pipefail
USER_NAME="${1:-${SUDO_USER:-}}"
if [ "$(id -u)" != 0 ] || [ -z "$USER_NAME" ] || [ "$USER_NAME" = root ]; then
  echo "usage: sudo paistation setup-permissions   (as the user who will run the console)" >&2
  exit 1
fi
SYSTEMCTL=/usr/bin/systemctl  # the exact command server.py runs

if [ -d /etc/polkit-1/rules.d ]; then
  cat > /etc/polkit-1/rules.d/50-paistation.rules <<EOF
// PAIStation: let the console UI manage Wi-Fi, also when it was started over SSH
polkit.addRule(function (action, subject) {
  var wifi = [
    "org.freedesktop.NetworkManager.network-control",
    "org.freedesktop.NetworkManager.wifi.scan",
    "org.freedesktop.NetworkManager.settings.modify.system",
    "org.freedesktop.NetworkManager.settings.modify.own",
    "org.freedesktop.NetworkManager.enable-disable-wifi"
  ];
  if (subject.user == "$USER_NAME" && wifi.indexOf(action.id) >= 0) {
    return polkit.Result.YES;
  }
});
EOF
fi

cat > /etc/sudoers.d/paistation <<EOF
# PAIStation: the console UI may switch the SSH server on and off (nothing else)
$USER_NAME ALL=(root) NOPASSWD: $SYSTEMCTL enable --now ssh, $SYSTEMCTL disable --now ssh
EOF
chmod 440 /etc/sudoers.d/paistation
visudo -cf /etc/sudoers.d/paistation

echo uinput > /etc/modules-load.d/paistation.conf
cat > /etc/udev/rules.d/60-paistation-uinput.rules <<EOF
# PAIStation: the input translator presses emulator shortcuts through a virtual keyboard
KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"
EOF
modprobe uinput 2> /dev/null || true  # built into some kernels; loaded at boot from now on anyway
udevadm control --reload-rules 2> /dev/null || true  # without udev running, the rule applies at the next boot
udevadm trigger --sysname-match=uinput 2> /dev/null || true
usermod -aG input "$USER_NAME"
echo "PAIStation permissions installed for $USER_NAME (log out and back in for the 'input' group)"
