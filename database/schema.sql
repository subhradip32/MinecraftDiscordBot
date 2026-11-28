PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id TEXT PRIMARY KEY,
    voice_channel_id TEXT NOT NULL,
    notification_channel_id TEXT NOT NULL,
    admin_role_id TEXT,
    shutdown_delay_seconds INTEGER NOT NULL DEFAULT 900,
    prompt_timeout_seconds INTEGER NOT NULL DEFAULT 120,
    minecraft_version TEXT NOT NULL,
    max_players INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS servers (
    id TEXT PRIMARY KEY,
    guild_id TEXT NOT NULL UNIQUE,
    runtime_id TEXT,
    runtime_name TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    world_path TEXT NOT NULL UNIQUE,
    minecraft_version TEXT NOT NULL,
    server_type TEXT NOT NULL,
    online_mode INTEGER NOT NULL DEFAULT 1,
    public_host TEXT,
    public_port INTEGER,
    shutdown_deadline_utc TEXT,
    shutdown_generation INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    stopped_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    guild_id TEXT NOT NULL,
    server_id TEXT NOT NULL REFERENCES servers(id),
    voice_channel_id TEXT NOT NULL,
    status TEXT NOT NULL,
    prompt_message_id TEXT,
    status_message_id TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_guild_status ON sessions(guild_id, status);
CREATE INDEX IF NOT EXISTS idx_servers_status_deadline ON servers(status, shutdown_deadline_utc);
