from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from logging.handlers import RotatingFileHandler

from minecraft_bot.config import Settings
from minecraft_bot.core.server_service import ServerService
from minecraft_bot.discord_app import MinecraftBot
from minecraft_bot.infrastructure.database import Database
from minecraft_bot.infrastructure.docker_server import DockerServerManager
from minecraft_bot.infrastructure.network import PlayitManualProvider
from minecraft_bot.infrastructure.termux_server import TermuxServerManager


def configure_logging(settings: Settings) -> None:
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    level = getattr(logging, settings.log_level, logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    root = logging.getLogger()
    root.setLevel(level)
    handler = RotatingFileHandler(
        settings.log_dir / "bot.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(formatter)
    root.addHandler(handler)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)


logger = logging.getLogger(__name__)


async def run() -> None:
    settings = Settings.load()
    configure_logging(settings)
    if settings.tlauncher_compatible and not settings.whitelist_enabled:
        logger.warning(
            "TLauncher offline mode is unrestricted: anyone can join and impersonate usernames. "
            "Do not grant operator privileges to players on this server."
        )
    database = Database(settings.database_path)
    await database.open()
    stored = await database.get_guild_settings(settings.guild_id)
    if stored:
        settings = replace(
            settings,
            voice_channel_id=int(stored["voice_channel_id"]),
            notification_channel_id=int(stored["notification_channel_id"]),
            admin_role_id=(int(stored["admin_role_id"]) if stored["admin_role_id"] else None),
        )
    else:
        await database.configure_guild(
            settings.guild_id,
            settings.voice_channel_id,
            settings.notification_channel_id,
            settings.admin_role_id,
            settings.shutdown_delay_seconds,
            settings.prompt_timeout_seconds,
            settings.minecraft_version,
            settings.max_players,
        )

    server = (
        TermuxServerManager(settings)
        if settings.server_adapter == "termux"
        else DockerServerManager(settings)
    )
    network = PlayitManualProvider(settings)
    bot: MinecraftBot | None = None
    service: ServerService | None = None
    try:
        bot = MinecraftBot(settings, database)
        service = ServerService(settings, database, server, network, notifier=bot)
        await service.validate_configuration()
        bot.service = service
        await bot.start(settings.token)
    finally:
        if service:
            await service.close()
        if bot:
            await bot.close()
        await database.close()


if __name__ == "__main__":
    asyncio.run(run())
