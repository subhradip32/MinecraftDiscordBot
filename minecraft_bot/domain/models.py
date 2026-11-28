from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ServerState(StrEnum):
    IDLE = "IDLE"
    PROMPT_PENDING = "PROMPT_PENDING"
    CREATING = "CREATING"
    STARTING = "STARTING"
    ONLINE = "ONLINE"
    SHUTDOWN_PENDING = "SHUTDOWN_PENDING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class PublicEndpoint:
    host: str
    port: int

    def __str__(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass(frozen=True, slots=True)
class ServerRecord:
    id: str
    guild_id: str
    runtime_id: str | None
    runtime_name: str
    status: ServerState
    world_path: str
    minecraft_version: str
    server_type: str
    online_mode: bool
    public_host: str | None
    public_port: int | None
    shutdown_deadline_utc: datetime | None
    shutdown_generation: int
    last_error: str | None


@dataclass(frozen=True, slots=True)
class VoiceSession:
    id: str
    guild_id: str
    server_id: str
    voice_channel_id: str
    status: str
    prompt_message_id: str | None
    status_message_id: str | None
    started_at: datetime
    ended_at: datetime | None


class LifecycleError(RuntimeError):
    """Raised when a requested lifecycle action cannot safely complete."""
