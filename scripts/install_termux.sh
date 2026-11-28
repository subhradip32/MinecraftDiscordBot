#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$HOME/minecraft-discord"

pkg update -y
pkg install -y python git curl nano termux-services openjdk-21
java -version
mkdir -p "$ROOT/config" "$ROOT/data/server" "$ROOT/backups" "$ROOT/logs"

python -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

if [ ! -f "$ROOT/config/bot.env" ]; then
    cp "$APP_DIR/.env.example" "$ROOT/config/bot.env"
fi
chmod 600 "$ROOT/config/bot.env"

SERVICE_DIR="$PREFIX/var/service/minecraft-discord-bot"
mkdir -p "$SERVICE_DIR"
cp "$APP_DIR/deploy/termux/service-run" "$SERVICE_DIR/run"
chmod 700 "$SERVICE_DIR/run"
touch "$SERVICE_DIR/down"

echo "Installed. Edit $ROOT/config/bot.env, then run:"
echo "  $APP_DIR/scripts/start_termux.sh"
echo "For supervised startup, remove $SERVICE_DIR/down and run: sv up minecraft-discord-bot"
