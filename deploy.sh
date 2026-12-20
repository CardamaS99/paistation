#!/bin/bash
# Development: copy this folder to ~/consola on a console and restart it there (the console keeps its
# state in ~/consola/datos). Installing from the .deb or with instalar.sh is the way for everybody else.
# Usage: ./deploy.sh [user@host]       (default: rp20@raspberrypi20.local)
#   SSH_OPTS="-o ..." ./deploy.sh      extra ssh options
set -euo pipefail
HOST="${1:-rp20@raspberrypi20.local}"
SSH="ssh ${SSH_OPTS:-} $HOST"
cd "$(dirname "$0")"

tar -cf - server.py sistemas.json paistation web setup README.md CONTROLES.md LICENSE |
  $SSH 'mkdir -p ~/consola/datos && tar -C ~/consola -xf - && rm -rf ~/consola/kiosk.sh ~/consola/autostart ~/consola/setup/armsx2.py'
# Start on login (desktop autostart), show up in the applications menu, restart
$SSH '~/consola/paistation autoarranque si > /dev/null &&
  mkdir -p ~/.local/share/applications && cp ~/.config/autostart/paistation.desktop ~/.local/share/applications/ &&
  ~/consola/paistation restart'
echo "PAIStation deployed to $HOST"
