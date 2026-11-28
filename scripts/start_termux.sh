#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$HOME/minecraft-discord/config/bot.env"
if [ ! -f "$ENV_FILE" ]; then
    echo "Missing $ENV_FILE. Run scripts/install_termux.sh and configure bot.env." >&2
    exit 1
fi
export BOT_ENV_FILE="$ENV_FILE"
cd "$APP_DIR"
exec "$APP_DIR/.venv/bin/python" "$APP_DIR/bot.py"
