#!/bin/bash
# Development: copy this folder to ~/paistation on a console and restart it there. Installing from the
# .deb or with install.sh is the way for everybody else.
# Usage: ./deploy.sh [user@host]       (default: rp20@raspberrypi20.local)
#   SSH_OPTS="-o ..." ./deploy.sh      extra ssh options
set -euo pipefail
HOST="${1:-rp20@raspberrypi20.local}"
SSH="ssh ${SSH_OPTS:-} $HOST"
cd "$(dirname "$0")"

tar -cf - server.py systems.json paistation web setup remaster README.md CONTROLS.md LICENSE |
  $SSH 'mkdir -p ~/paistation && tar -C ~/paistation -xf -'
# Start on login (desktop autostart), show up in the applications menu, restart
$SSH '~/paistation/paistation autostart on > /dev/null &&
  mkdir -p ~/.local/share/applications && cp ~/.config/autostart/paistation.desktop ~/.local/share/applications/ &&
  ~/paistation/paistation restart'
echo "PAIStation deployed to $HOST"
