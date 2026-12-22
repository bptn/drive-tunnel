#!/bin/bash
# Double-click in Finder to upload.
cd "$(dirname "$0")" || exit 1
python3 drive_tunnel.py
