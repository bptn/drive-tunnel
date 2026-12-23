#!/bin/bash
# Runs inside the installed app, with the Python that came with it.
cd "$(dirname "$0")" || exit 1
printf '\033[8;36;120t'  # a window tall enough for the uploads list
DRIVE_TUNNEL_APP=1 exec python/bin/python3.14 -I -B drive_tunnel.py
