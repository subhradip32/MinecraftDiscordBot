from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from minecraft_bot.domain.models import ServerRecord, ServerState, VoiceSession
from minecraft_bot.domain.state_machine import transition

SCHEMA = """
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
PRAGMA user_version = 1;
"""


def utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value else None


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._connection: aiosqlite.Connection | None = None
        self._transaction_lock = asyncio.Lock()

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = await aiosqlite.connect(self.path)
        self._connection.row_factory = aiosqlite.Row
        await self._connection.execute("PRAGMA journal_mode=WAL")
        await self._connection.executescript(SCHEMA)
        await self._connection.commit()

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("Database is not open")
        return self._connection

    async def configure_guild(
        self,
        guild_id: int,
        voice_channel_id: int,
        notification_channel_id: int,
        admin_role_id: int | None,
        shutdown_delay: int,
        prompt_timeout: int,
        minecraft_version: str,
        max_players: int,
    ) -> None:
        now = _iso(utc_now())
        async with self._transaction_lock:
            await self.connection.execute(
                """INSERT INTO guild_settings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    voice_channel_id=excluded.voice_channel_id,
                    notification_channel_id=excluded.notification_channel_id,
                    admin_role_id=excluded.admin_role_id,
                    shutdown_delay_seconds=excluded.shutdown_delay_seconds,
                    prompt_timeout_seconds=excluded.prompt_timeout_seconds,
                    minecraft_version=excluded.minecraft_version,
                    max_players=excluded.max_players,
                    updated_at=excluded.updated_at""",
                (
                    str(guild_id),
                    str(voice_channel_id),
                    str(notification_channel_id),
                    str(admin_role_id) if admin_role_id else None,
                    shutdown_delay,
                    prompt_timeout,
                    minecraft_version,
                    max_players,
                    now,
                    now,
                ),
            )
            await self.connection.commit()

    async def get_guild_settings(self, guild_id: int) -> dict[str, str | int | None] | None:
        cursor = await self.connection.execute(
            "SELECT * FROM guild_settings WHERE guild_id=?", (str(guild_id),)
        )
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def get_server(self, guild_id: int | str) -> ServerRecord | None:
        cursor = await self.connection.execute(
            "SELECT * FROM servers WHERE guild_id=?", (str(guild_id),)
        )
        row = await cursor.fetchone()
        return _server(row) if row else None

    async def get_or_create_server(
        self,
        guild_id: int,
        world_path: Path,
        minecraft_version: str,
        server_type: str,
        online_mode: bool = True,
    ) -> ServerRecord:
        now = _iso(utc_now())
        async with self._transaction_lock:
            await self.connection.execute(
                """INSERT OR IGNORE INTO servers
                (id, guild_id, runtime_name, status, world_path, minecraft_version,
                 server_type, online_mode, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(uuid.uuid4()),
                    str(guild_id),
                    f"discord-minecraft-{guild_id}",
                    ServerState.IDLE.value,
                    str(world_path),
                    minecraft_version,
                    server_type,
                    int(online_mode),
                    now,
                    now,
                ),
            )
            await self.connection.commit()
        server = await self.get_server(guild_id)
        if server is None:
            raise RuntimeError("Failed to create or load the shared server record")
        return server

    async def set_server_state(
        self,
        server_id: str,
        state: ServerState,
        *,
        runtime_id: str | None = None,
        error: str | None = None,
        clear_error: bool = False,
        stopped_at: datetime | None = None,
    ) -> None:
        async with self._transaction_lock:
            current = await self.get_server_by_id(server_id)
            if current is None:
                raise RuntimeError("Cannot update a missing server record")
            if current.status != state:
                transition(current.status, state)
            fields = ["status=?", "updated_at=?"]
            values: list[object] = [state.value, _iso(utc_now())]
            if runtime_id is not None:
                fields.append("runtime_id=?")
                values.append(runtime_id)
            if clear_error:
                fields.append("last_error=NULL")
            elif error is not None:
                fields.append("last_error=?")
                values.append(error[:1000])
            if stopped_at is not None:
                fields.append("stopped_at=?")
                values.append(_iso(stopped_at))
            values.extend((server_id, current.status.value))
            cursor = await self.connection.execute(
                f"UPDATE servers SET {', '.join(fields)} WHERE id=? AND status=?", values
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Server state changed concurrently; refusing stale update")
            await self.connection.commit()

    async def get_server_by_id(self, server_id: str) -> ServerRecord | None:
        cursor = await self.connection.execute("SELECT * FROM servers WHERE id=?", (server_id,))
        row = await cursor.fetchone()
        return _server(row) if row else None

    async def set_server_online_mode(self, server_id: str, online_mode: bool) -> None:
        async with self._transaction_lock:
            current = await self.get_server_by_id(server_id)
            if current is None:
                raise RuntimeError("Cannot update a missing server record")
            cursor = await self.connection.execute(
                "UPDATE servers SET online_mode=?, updated_at=? WHERE id=? AND online_mode=?",
                (int(online_mode), _iso(utc_now()), server_id, int(current.online_mode)),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Server authentication mode changed concurrently")
            await self.connection.commit()

    async def claim_start(
        self,
        server_id: str,
        expected: tuple[ServerState, ...],
        target: ServerState = ServerState.STARTING,
    ) -> bool:
        for state in expected:
            transition(state, target)
        placeholders = ",".join("?" for _ in expected)
        values: list[object] = [target.value, _iso(utc_now()), server_id]
        values.extend(state.value for state in expected)
        async with self._transaction_lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.connection.execute(
                    f"""UPDATE servers SET status=?, updated_at=?, last_error=NULL
                    WHERE id=? AND status IN ({placeholders})""",
                    values,
                )
                await self.connection.commit()
                return cursor.rowcount == 1
            except Exception:
                await self.connection.rollback()
                raise

    async def set_shutdown_deadline(
        self, server_id: str, deadline: datetime | None, state: ServerState
    ) -> int:
        async with self._transaction_lock:
            current = await self.get_server_by_id(server_id)
            if current is None:
                raise RuntimeError("Cannot set a shutdown deadline for a missing server")
            if current.status != state:
                transition(current.status, state)
            cursor = await self.connection.execute(
                """UPDATE servers SET status=?, shutdown_deadline_utc=?,
                shutdown_generation=shutdown_generation+1, updated_at=?
                WHERE id=? AND status=?""",
                (state.value, _iso(deadline), _iso(utc_now()), server_id, current.status.value),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Server state changed while updating its shutdown deadline")
            await self.connection.commit()
            cursor = await self.connection.execute(
                "SELECT shutdown_generation FROM servers WHERE id=?", (server_id,)
            )
            row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("Server record disappeared while updating shutdown deadline")
            return int(row["shutdown_generation"])

    async def shutdown_claim_matches(self, server_id: str, generation: int) -> bool:
        cursor = await self.connection.execute(
            """SELECT 1 FROM servers WHERE id=? AND status=? AND shutdown_generation=?
            AND shutdown_deadline_utc IS NOT NULL AND shutdown_deadline_utc<=?""",
            (
                server_id,
                ServerState.SHUTDOWN_PENDING.value,
                generation,
                _iso(utc_now()),
            ),
        )
        return await cursor.fetchone() is not None

    async def set_endpoint(self, server_id: str, host: str, port: int) -> None:
        async with self._transaction_lock:
            await self.connection.execute(
                """UPDATE servers SET public_host=?, public_port=?, updated_at=? WHERE id=?""",
                (host, port, _iso(utc_now()), server_id),
            )
            await self.connection.commit()

    async def create_session(
        self, guild_id: int, server_id: str, voice_channel_id: int
    ) -> VoiceSession:
        session_id = str(uuid.uuid4())
        now = _iso(utc_now())
        async with self._transaction_lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                await self.connection.execute(
                    """UPDATE sessions SET status='ENDED', ended_at=?
                    WHERE guild_id=? AND status='ACTIVE'""",
                    (now, str(guild_id)),
                )
                await self.connection.execute(
                    """INSERT INTO sessions
                    (id, guild_id, server_id, voice_channel_id, status, started_at)
                    VALUES (?, ?, ?, ?, 'ACTIVE', ?)""",
                    (session_id, str(guild_id), server_id, str(voice_channel_id), now),
                )
                await self.connection.commit()
            except Exception:
                await self.connection.rollback()
                raise
        result = await self.get_session(session_id)
        if result is None:
            raise RuntimeError("Failed to create session record")
        return result

    async def get_session(self, session_id: str) -> VoiceSession | None:
        cursor = await self.connection.execute("SELECT * FROM sessions WHERE id=?", (session_id,))
        row = await cursor.fetchone()
        return _session(row) if row else None

    async def get_active_session(self, guild_id: int | str) -> VoiceSession | None:
        cursor = await self.connection.execute(
            "SELECT * FROM sessions WHERE guild_id=? AND status='ACTIVE' "
            "ORDER BY started_at DESC LIMIT 1",
            (str(guild_id),),
        )
        row = await cursor.fetchone()
        return _session(row) if row else None

    async def set_session_message(
        self, session_id: str, *, prompt_id: int | None = None, status_id: int | None = None
    ) -> None:
        async with self._transaction_lock:
            if prompt_id is not None:
                await self.connection.execute(
                    "UPDATE sessions SET prompt_message_id=? WHERE id=?",
                    (str(prompt_id), session_id),
                )
            if status_id is not None:
                await self.connection.execute(
                    "UPDATE sessions SET status_message_id=? WHERE id=?",
                    (str(status_id), session_id),
                )
            await self.connection.commit()

    async def active_sessions(self) -> list[VoiceSession]:
        cursor = await self.connection.execute("SELECT * FROM sessions WHERE status='ACTIVE'")
        return [_session(row) for row in await cursor.fetchall()]

    async def end_active_session(self, guild_id: int) -> None:
        async with self._transaction_lock:
            await self.connection.execute(
                """UPDATE sessions SET status='ENDED', ended_at=?
                WHERE guild_id=? AND status='ACTIVE'""",
                (_iso(utc_now()), str(guild_id)),
            )
            await self.connection.commit()

    async def pending_shutdowns(self) -> list[ServerRecord]:
        cursor = await self.connection.execute(
            """SELECT * FROM servers WHERE status=? AND shutdown_deadline_utc IS NOT NULL""",
            (ServerState.SHUTDOWN_PENDING.value,),
        )
        return [_server(row) for row in await cursor.fetchall()]

    async def safe_status(self, guild_id: int) -> dict[str, object] | None:
        server = await self.get_server(guild_id)
        if server is None:
            return None
        return {
            "status": server.status.value,
            "version": server.minecraft_version,
            "endpoint": (
                f"{server.public_host}:{server.public_port}"
                if server.public_host and server.public_port
                else None
            ),
            "last_error": server.last_error,
            "shutdown_deadline_utc": _iso(server.shutdown_deadline_utc),
        }


def _server(row: aiosqlite.Row) -> ServerRecord:
    return ServerRecord(
        id=row["id"],
        guild_id=row["guild_id"],
        runtime_id=row["runtime_id"],
        runtime_name=row["runtime_name"],
        status=ServerState(row["status"]),
        world_path=row["world_path"],
        minecraft_version=row["minecraft_version"],
        server_type=row["server_type"],
        online_mode=bool(row["online_mode"]),
        public_host=row["public_host"],
        public_port=row["public_port"],
        shutdown_deadline_utc=_parse_time(row["shutdown_deadline_utc"]),
        shutdown_generation=row["shutdown_generation"],
        last_error=row["last_error"],
    )


def _session(row: aiosqlite.Row) -> VoiceSession:
    return VoiceSession(
        id=row["id"],
        guild_id=row["guild_id"],
        server_id=row["server_id"],
        voice_channel_id=row["voice_channel_id"],
        status=row["status"],
        prompt_message_id=row["prompt_message_id"],
        status_message_id=row["status_message_id"],
        started_at=_parse_time(row["started_at"]),  # type: ignore[arg-type]
        ended_at=_parse_time(row["ended_at"]),
    )
