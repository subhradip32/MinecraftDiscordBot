#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "$#" -ne 1 ]; then
    echo "Usage: scripts/restore_world.sh <backup.zip>" >&2
    exit 2
fi
exec "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/restore_world.py" "$1"
