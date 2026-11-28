from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized not in {"true", "false", "1", "0", "yes", "no"}:
        raise ValueError(f"{name} must be true or false")
    return normalized in {"true", "1", "yes"}


def _int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _path(name: str, default: str) -> Path:
    raw = os.path.expandvars(os.getenv(name, default))
    raw = raw.replace("$HOME", str(Path.home()))
    return Path(raw).expanduser().resolve()


@dataclass(frozen=True, slots=True)
class Settings:
    token: str
    guild_id: int
    voice_channel_id: int
    notification_channel_id: int
    admin_role_id: int | None
    data_dir: Path
    database_path: Path
    backup_dir: Path
    log_dir: Path
    server_adapter: str
    java_executable: str
    java_xms: str
    java_xmx: str
    server_jar: Path | None
    paper_download: bool
    minecraft_version: str
    paper_build: int
    server_type: str
    memory: str
    max_players: int
    difficulty: str
    game_mode: str
    view_distance: int
    simulation_distance: int
    eula_accepted: bool
    online_mode: bool
    tlauncher_compatible: bool
    whitelist_enabled: bool
    allowed_players: tuple[str, ...]
    shutdown_delay_seconds: int
    prompt_timeout_seconds: int
    startup_timeout_seconds: int
    stop_grace_seconds: int
    min_free_disk_gb: int
    min_free_memory_mb: int
    public_host: str | None
    public_port: int | None
    external_status_api: str
    docker_container_name: str
    docker_image: str
    docker_memory: str
    docker_cpu_limit: int
    log_level: str

    @classmethod
    def load(cls, env_file: Path | None = None) -> Settings:
        configured_env_file = env_file or Path(os.getenv("BOT_ENV_FILE", ".env"))
        load_dotenv(configured_env_file)
        token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
        if not token:
            raise ValueError("DISCORD_BOT_TOKEN is required")

        def snowflake(name: str, required: bool = True) -> int | None:
            raw = os.getenv(name, "").strip()
            if not raw and not required:
                return None
            if not raw.isdigit() or int(raw) <= 0:
                raise ValueError(f"{name} must be a positive Discord ID")
            return int(raw)

        xms = os.getenv("JAVA_XMS", "1G").upper()
        xmx = os.getenv("JAVA_XMX", "2G").upper()
        memory_pattern = re.compile(r"^[1-9][0-9]*(?:M|G)$")
        if not memory_pattern.fullmatch(xms) or not memory_pattern.fullmatch(xmx):
            raise ValueError("JAVA_XMS and JAVA_XMX must use values such as 1G or 1024M")
        if _memory_mb(xms) > _memory_mb(xmx):
            raise ValueError("JAVA_XMS cannot exceed JAVA_XMX")
        memory = os.getenv("MC_MEMORY", xmx).upper()
        if not memory_pattern.fullmatch(memory):
            raise ValueError("MC_MEMORY must use a value such as 2G or 2048M")

        offline = _bool("TLAUNCHER_COMPATIBLE")
        online_mode = _bool("MC_ONLINE_MODE", default=not offline)
        whitelist = _bool("MC_WHITE_LIST", default=False)
        players = tuple(
            item.strip() for item in os.getenv("MC_ALLOWED_PLAYERS", "").split(",") if item.strip()
        )
        if offline and online_mode:
            raise ValueError("TLAUNCHER_COMPATIBLE=true requires MC_ONLINE_MODE=false")
        if not online_mode and not offline:
            raise ValueError(
                "MC_ONLINE_MODE=false requires explicit TLAUNCHER_COMPATIBLE=true opt-in"
            )
        if whitelist and not players:
            raise ValueError("MC_WHITE_LIST=true requires at least one MC_ALLOWED_PLAYERS username")
        if any(not re.fullmatch(r"[A-Za-z0-9_]{3,16}", name) for name in players):
            raise ValueError("MC_ALLOWED_PLAYERS contains an invalid Minecraft username")

        server_type = os.getenv("MC_SERVER_TYPE", "PAPER").strip().upper()
        if server_type not in {"PAPER", "VANILLA"}:
            raise ValueError("MC_SERVER_TYPE must be PAPER or VANILLA")
        difficulty = os.getenv("MC_DIFFICULTY", "normal").lower()
        game_mode = os.getenv("MC_GAME_MODE", "survival").lower()
        if difficulty not in {"peaceful", "easy", "normal", "hard"}:
            raise ValueError("MC_DIFFICULTY must be peaceful, easy, normal, or hard")
        if game_mode not in {"survival", "creative", "adventure", "spectator"}:
            raise ValueError("MC_GAME_MODE must be survival, creative, adventure, or spectator")
        adapter = os.getenv("SERVER_ADAPTER", "termux").lower()
        if adapter not in {"termux", "docker"}:
            raise ValueError("SERVER_ADAPTER must be termux or docker")
        jar_raw = os.getenv("MC_SERVER_JAR", "").strip()
        if server_type == "VANILLA" and not jar_raw:
            raise ValueError("MC_SERVER_TYPE=VANILLA requires MC_SERVER_JAR")
        if adapter == "docker" and server_type != "PAPER":
            raise ValueError("SERVER_ADAPTER=docker currently supports MC_SERVER_TYPE=PAPER only")
        if adapter == "docker" and jar_raw:
            raise ValueError("MC_SERVER_JAR is only supported with SERVER_ADAPTER=termux")
        docker_image = os.getenv("DOCKER_IMAGE", "").strip()
        docker_memory = os.getenv("DOCKER_MEMORY", "3g").lower()
        if adapter == "docker" and not re.search(r"@sha256:[0-9a-f]{64}$", docker_image):
            raise ValueError(
                "Docker deployment requires DOCKER_IMAGE pinned by its full sha256 digest"
            )
        if adapter == "docker":
            if not re.fullmatch(r"[1-9][0-9]*g", docker_memory):
                raise ValueError("DOCKER_MEMORY must be an integer number of gigabytes, such as 3g")
            if _memory_mb(memory) > int(docker_memory[:-1]) * 1024:
                raise ValueError("MC_MEMORY cannot exceed the Docker memory limit")
        host = os.getenv("MINECRAFT_PUBLIC_HOST", "").strip() or None
        raw_port = os.getenv("MINECRAFT_PUBLIC_PORT", "").strip()
        port = 25565 if host else None
        if raw_port:
            try:
                port = int(raw_port)
            except ValueError as exc:
                raise ValueError("MINECRAFT_PUBLIC_PORT must be an integer") from exc
            if not 1 <= port <= 65535:
                raise ValueError("MINECRAFT_PUBLIC_PORT must be between 1 and 65535")
        if port and not host:
            raise ValueError("MINECRAFT_PUBLIC_HOST is required when MINECRAFT_PUBLIC_PORT is set")
        if host and any(char.isspace() for char in host):
            raise ValueError("MINECRAFT_PUBLIC_HOST must be a hostname or IP address")

        version = os.getenv("MC_VERSION", "1.21.4").strip()
        if not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
            raise ValueError("MC_VERSION must be a numeric Minecraft version")
        paper_build = _int("PAPER_BUILD", 232, 1, 100000)
        return cls(
            token=token,
            guild_id=snowflake("DISCORD_GUILD_ID"),  # type: ignore[arg-type]
            voice_channel_id=snowflake("VOICE_CHANNEL_ID"),  # type: ignore[arg-type]
            notification_channel_id=snowflake("NOTIFICATION_CHANNEL_ID"),  # type: ignore[arg-type]
            admin_role_id=snowflake("ADMIN_ROLE_ID", required=False),
            data_dir=_path("MINECRAFT_DATA_DIR", "$HOME/minecraft-discord/data/server"),
            database_path=_path("DATABASE_PATH", "$HOME/minecraft-discord/data/bot.db"),
            backup_dir=_path("BACKUP_DIR", "$HOME/minecraft-discord/backups"),
            log_dir=_path("LOG_DIR", "$HOME/minecraft-discord/logs"),
            server_adapter=adapter,
            java_executable=os.getenv("JAVA_EXECUTABLE", "java"),
            java_xms=xms,
            java_xmx=xmx,
            server_jar=_path("MC_SERVER_JAR", jar_raw) if jar_raw else None,
            paper_download=_bool("PAPER_DOWNLOAD", default=True),
            minecraft_version=version,
            paper_build=paper_build,
            server_type=server_type,
            memory=memory,
            max_players=_int("MC_MAX_PLAYERS", 10, 1, 100),
            difficulty=difficulty,
            game_mode=game_mode,
            view_distance=_int("MC_VIEW_DISTANCE", 8, 3, 32),
            simulation_distance=_int("MC_SIMULATION_DISTANCE", 6, 3, 32),
            eula_accepted=_bool("MC_EULA_ACCEPTED"),
            online_mode=online_mode,
            tlauncher_compatible=offline,
            whitelist_enabled=whitelist,
            allowed_players=players,
            shutdown_delay_seconds=_int("SHUTDOWN_DELAY_SECONDS", 900, 1, 86400),
            prompt_timeout_seconds=_int("PROMPT_TIMEOUT_SECONDS", 120, 10, 3600),
            startup_timeout_seconds=_int("STARTUP_TIMEOUT_SECONDS", 300, 30, 1800),
            stop_grace_seconds=_int("STOP_GRACE_SECONDS", 60, 10, 600),
            min_free_disk_gb=_int("MIN_FREE_DISK_GB", 5, 1, 1000),
            min_free_memory_mb=_int("MIN_FREE_MEMORY_MB", 512, 128, 65536),
            public_host=host,
            public_port=port,
            external_status_api=os.getenv(
                "EXTERNAL_STATUS_API", "https://api.mcsrvstat.us/3"
            ).rstrip("/"),
            docker_container_name=os.getenv("DOCKER_CONTAINER_NAME", "discord-minecraft"),
            docker_image=docker_image,
            docker_memory=docker_memory,
            docker_cpu_limit=_int("DOCKER_CPU_LIMIT", 2, 1, 32),
            log_level=_log_level(os.getenv("LOG_LEVEL", "INFO")),
        )


def _memory_mb(value: str) -> int:
    amount = int(value[:-1])
    return amount * (1024 if value.endswith("G") else 1)


def _log_level(value: str) -> str:
    normalized = value.upper()
    if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")
    return normalized
