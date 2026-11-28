# Discord Minecraft Server Bot

A Discord bot that starts one persistent Paper or user-provided Vanilla Java server when someone joins a configured voice lobby, then gracefully stops it after the lobby has been empty for a configurable interval (15 minutes by default). Termux on Android is the primary host. Linux with Docker is optional.

## What it does

- Posts one **Create Server / Start Server** prompt when the first human joins the monitored voice channel.
- Shares one world for the whole Discord guild; subsequent clicks cannot claim a second concurrent start.
- Starts the configured server with persistent host storage, waits for its startup log and local TCP listener, and requires an external Minecraft status probe to confirm the public address before it announces the server as ready.
- Persists voice sessions, server lifecycle state, and shutdown deadlines in SQLite. A rejoin cancels the persisted countdown; restarts reconstruct pending timers and reconcile the Java process.
- Sends `stop` through local RCON, waits for Java to exit, and keeps the world data.
- Supports administrator-only stop/restart/backup/setup/settings/log commands and participant-only start-prompt buttons.
- Defaults to Microsoft-account authentication (`online-mode=true`). Offline/TLauncher-compatible mode requires explicit configuration; the whitelist can be enabled for restricted access.

The bot does not join voice, record audio, or require the Message Content privileged intent. The `/minecraft address` command and ready announcement never treat a LAN-only check as proof of public reachability.

## Prerequisites

### Accounts and services

1. A Discord account with permission to create an application and bot, and manage the target Discord server.
2. A Playit.gg account and its supported Termux/Linux agent if players connect over the public internet. Configure a **Minecraft Java TCP** tunnel to the host's local `25565` port. Playit agent installation and agent authentication are handled with Playit's current official instructions; this project does not scrape its dashboard or invent an endpoint.
3. Optional: a Linux host and local Docker Engine for `SERVER_ADAPTER=docker`. Docker is not used or required on Termux.
4. Optional, only for TLauncher/offline clients: the usernames to place on the server allowlist. Offline authentication permits username impersonation; use a private tunnel/access policy and never publish an unprotected offline-mode server.

### Termux/Android host

- Android ARM64 device with Termux installed from a maintained source (the F-Droid/GitHub Termux distribution, not an outdated Play Store build).
- Reliable power/network; enough free storage and memory for the chosen Paper version, Java heap, and world.
- Termux packages: Python 3.12+, Git, Java 21 compatible with the selected Paper/Minecraft version, curl, and (optionally) `termux-services`.
- Android permission to run Termux in the background. Termux may be suspended or killed by Android regardless of bot settings.

### Windows/Linux development host

- Python 3.12 or newer and a 64-bit Java runtime compatible with the selected Minecraft version (Java 25 or newer for the supplied 26.3 server jar).
- The project runs/tests without a Discord token, Minecraft Java runtime, or Docker; the real server operations require those host-side prerequisites.

## Discord application setup

1. Open the [Discord Developer Portal](https://discord.com/developers/applications), create an application, then create its Bot user.
2. Reset/copy the bot token once and place it only in the protected environment file. Do not send it in Discord, commit it, or paste it into logs/issues.
3. This implementation uses `GUILDS` and `GUILD_VOICE_STATES` only. It does not need the Message Content or Server Members privileged intent and does not request audio access.
4. Under **OAuth2 → URL Generator**, select scopes `bot` and `applications.commands`. Grant only what the bot needs:
   - View Channels
   - Send Messages
   - Embed Links
   - Read Message History
   - Use Application Commands
5. Invite the bot to the target guild and confirm it can see the chosen voice channel and send messages to the chosen text channel.
6. `/minecraft setup` saves the voice channel, text channel, and optional administrator role. If Minecraft is running, the setup command asks the administrator whether to restart it; a restart disconnects players. Discord administrator permission always remains authorized. Channel IDs can also be supplied in the environment file.

## Configure and run locally

From the project directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
Copy-Item .env.example .env
```

Edit `.env` and set at least:

| Variable | What to set |
|---|---|
| `DISCORD_BOT_TOKEN` | Secret from the Developer Portal |
| `DISCORD_GUILD_ID` | Target Discord server ID |
| `VOICE_CHANNEL_ID` | Monitored voice channel ID |
| `NOTIFICATION_CHANNEL_ID` | Text channel ID for prompts and status |
| `ADMIN_ROLE_ID` | Optional role allowed to stop/restart/backup/configure; Discord administrators are always allowed |
| `MC_EULA_ACCEPTED` | Set `true` only after personally reviewing the [Minecraft EULA](https://aka.ms/MinecraftEULA) |
| `MC_SERVER_TYPE` | `PAPER` (default) or `VANILLA`. The Docker adapter currently supports Paper only |
| `MC_VERSION` / `PAPER_BUILD` | Minecraft version; for Paper downloads, use an exact stable build (the sample `1.21.4` / `232` pair is pinned and checksum-verified) |
| `MC_SERVER_JAR` | Required for `MC_SERVER_TYPE=VANILLA`; path to the server jar on the same host as the bot |
| `JAVA_EXECUTABLE` | Java executable compatible with the server; use a 64-bit Java 25+ runtime for the supplied 26.3 jar. Set its full path if another Java version is first on `PATH` |
| `PAPER_DOWNLOAD` | Paper-only automatic download switch; Vanilla uses the configured jar |
| `MINECRAFT_DATA_DIR` | Persistent server/world directory |
| `MINECRAFT_PUBLIC_HOST` | The actual hostname shown by your configured Playit tunnel, not an example or local address |
| `MINECRAFT_PUBLIC_PORT` | Optional public tunnel port; defaults to Minecraft Java's standard port, `25565` |
| `MC_ONLINE_MODE` | Keep `true` for official Microsoft accounts |
| `MC_WHITE_LIST` | Set `true` to restrict joining to `MC_ALLOWED_PLAYERS`; `false` allows anyone to try to join |
| `TLAUNCHER_COMPATIBLE` | Keep `false` unless intentionally enabling offline authentication |
| `MC_ALLOWED_PLAYERS` | Comma-separated Minecraft usernames; required only when the whitelist is enabled |

Set `MINECRAFT_PUBLIC_HOST` to the tunnel hostname. `MINECRAFT_PUBLIC_PORT` is optional and defaults to `25565`; set it only if your tunnel uses a different public port. The endpoint must pass the configured external Minecraft status service check (`EXTERNAL_STATUS_API`, default `https://api.mcsrvstat.us/3`). The external checker receives the public hostname and port. If you do not want that third-party status check, configure a trusted external status service implementing the same documented mcsrvstat-compatible JSON response (`{"online": true}`); do not replace it with a local socket check. The bot fails closed and does not publish an unverified endpoint.

For a Vanilla server, set `MC_SERVER_TYPE=VANILLA`, set `MC_VERSION` to the version matching your jar, and provide its path with `MC_SERVER_JAR`. The local Java adapter uses that jar directly; it does not download Paper. Keep an existing world on its original version and server software unless you have planned and backed up a migration.

Start the bot:

```powershell
.\.venv\Scripts\python.exe .\bot.py
```

Slash commands are guild-synced when the bot connects; Discord may take a short time to display them. First test `/minecraft status`, then join the configured voice channel. A real Minecraft start additionally requires compatible Java, an accepted EULA, sufficient memory/disk, and either a configured Vanilla jar or a working stable Paper download.

## Primary deployment: Termux

1. Install Termux from a maintained distribution and open it. Keep the project under `$HOME/minecraft-discord/app`; do not store the world under Android shared storage or a cache directory.
2. Copy/clone this project into that `app` directory.
3. Check available Java packages for your Termux repository and install Java 21 (or a Paper-tested compatible release). The install script requests `openjdk-21`; if that package is unavailable, use `pkg search openjdk`, install a compatible package, and confirm `java -version`.
4. Run `bash scripts/install_termux.sh`. It installs Python/Git/curl/nano/termux-services/Java, creates a venv, installs pinned bot dependencies, and creates `$HOME/minecraft-discord/config/bot.env` from the sample.
5. Edit `bot.env`, fill in Discord values and the actual Playit endpoint, review/accept the Minecraft EULA, and keep `MC_EULA_ACCEPTED=true` only after that explicit acceptance. Protect it: the script applies mode `600`.
6. Install and authenticate the Playit agent using its current supported Termux instructions. Keep it running and configure a Java TCP tunnel to `127.0.0.1:25565`. Confirm the assigned public host/port from Playit and put those exact values into `bot.env`.
7. Acquire a Termux wake lock with `termux-wake-lock` before unattended hosting. Also set Android's battery setting for Termux to unrestricted/no optimization, allow background activity/notifications, and keep the device powered. A wake lock does not guarantee mobile connectivity or prevent every Android process kill.
8. Run `bash scripts/start_termux.sh` in a foreground Termux session to test. For supervision, `termux-services` is installed by the setup script; run `sv up minecraft-discord-bot` and use `bash scripts/stop_termux.sh` to stop it.
9. In Discord, run `/minecraft setup` (or use the environment-file IDs), then verify the bot sees a test voice join. Start a test server and confirm another network can see the published address before inviting players.

All Termux server processes run unprivileged. The bot uses a local Java process and a loopback-only RCON listener; it does not use root or Docker.

## Optional Linux/Docker deployment

1. Install Python 3.12+, Docker Engine, and the project's optional package with `pip install -e ".[docker]"`.
2. Pin `DOCKER_IMAGE` to an exact trusted itzg Minecraft image **sha256 digest** (full `image@sha256:<64 hex digits>`); startup rejects a mutable tag. Review/pin a version compatible with `MC_VERSION` and Java.
3. Set `SERVER_ADAPTER=docker`, EULA acceptance, Minecraft settings, persistent paths, and an externally verified endpoint. Store the database/world/backups outside the container.
4. Run the bot as an unprivileged dedicated service user. The Docker SDK needs access to the local Docker Engine; Docker socket access is effectively host-root authority, so restrict the service account and never expose the Docker API over the network. The Minecraft container is not privileged and is not given the Docker socket.
5. Adjust [the systemd unit](deploy/linux/minecraft-discord-bot.service) paths/user, install it, protect the environment file, and enable the unit. `DOCKER_MEMORY` and `DOCKER_CPU_LIMIT` bound the Minecraft container. Do not use `docker compose down -v` or remove the persistent data directory.

The Docker adapter is an optional Linux alternative and has not been runtime-tested in this workspace. Termux is the primary target.

## Offline/TLauncher compatibility warning

`TLAUNCHER_COMPATIBLE=true` is an explicit opt-in that requires `MC_ONLINE_MODE=false`. Set `MC_WHITE_LIST=true` and provide `MC_ALLOWED_PLAYERS` to restrict joining; with `MC_WHITE_LIST=false`, anyone who can reach the tunnel can join and claim arbitrary usernames. Offline mode cannot verify Microsoft/Mojang ownership, so never grant operator privileges on an unrestricted offline server. Keep backups. Do **not** casually switch `online-mode` on an existing world: player UUIDs/data can differ. The bot allows this migration only when the old server process is stopped and logs a warning; take and verify a restorable backup first. TLauncher itself is a client launcher; compatibility still depends on matching the Minecraft version and reaching the server’s public endpoint.

## Data, backup, and restore

- SQLite: `DATABASE_PATH`; worlds/server files: `MINECRAFT_DATA_DIR`; backups: `BACKUP_DIR`; logs: `LOG_DIR`.
- The bot never deletes the world during a normal stop. Keep these paths under durable host storage.
- `/minecraft backup` (administrator only) issues `save-off`, `save-all flush`, zips server data, then re-enables saving. Backup archives exclude the RCON password file and redact the RCON password in server properties; they are created with restrictive permissions when supported.
- For a stopped Termux server, `bash scripts/backup_world.sh` creates a protected zip backup. Restore with `bash scripts/restore_world.sh <backup.zip>`. Restore refuses to run against an active Paper process and preserves the previous server directory as a `before-restore-*` copy; verify disk space before restoring.
- Copy backups to a separate device/location periodically. A backup on the same phone is not protection against device loss.

## Operations and troubleshooting

- `/minecraft status` — reports persisted state, actual runtime state, and whether the public endpoint is currently verified.
- `/minecraft address` — displays an endpoint only after a fresh external check.
- `/minecraft start`, `/minecraft stop`, `/minecraft restart`, `/minecraft backup`, `/minecraft setup`, `/minecraft settings`, `/minecraft logs`.
- Bot logs are written to `LOG_DIR/bot.log` with rotation. Server output is in `MINECRAFT_DATA_DIR/server.log` for Termux.
- **Prompt does not appear:** verify `GUILD_VOICE_STATES` intent, channel IDs, bot channel visibility, and that the joining account is not a bot.
- **Java start fails:** run `java -version`, check Paper/Java compatibility, `MC_EULA_ACCEPTED`, available memory/storage, and the server log. Ensure the Paper download can be reached or set a valid `MC_SERVER_JAR`.
- **Minecraft starts but no ready address appears:** the bot deliberately fails closed. Check Playit agent status and forwarding target/port, update the exact public hostname/port, then retry `/minecraft start`. Confirm the external status API reports the endpoint online from outside the device network.
- **Offline player cannot join:** confirm the exact username is in `MC_ALLOWED_PLAYERS`, whitelist is enabled, offline mode was explicitly selected before the world was created, and client/server versions match. The owner should understand the UUID and impersonation trade-offs before migrating an existing world.
- **Termux stops unexpectedly:** check Android battery restrictions, wake lock, device power/network, Termux service logs, and restart/recovery behavior. A bot cannot override Android's process management.
- **Bot restart:** SQLite and the PID/container identity are reconciled on startup; pending countdown deadlines are restored rather than reset. The bot never automatically creates a new world just because it restarted.

## Development and tests

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
```

The test suite uses fakes for Discord notification, networking, and Java lifecycle so it does not need real credentials, Java, Playit, or Docker. The full public-network and Termux acceptance workflow still needs a real Android host, an externally reachable tunnel, Discord application, and a Minecraft client on an independent network.
