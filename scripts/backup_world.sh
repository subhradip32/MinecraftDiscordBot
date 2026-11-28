#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/backup_world.py"
