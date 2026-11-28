from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Protocol

from minecraft_bot.config import Settings
from minecraft_bot.domain.models import PublicEndpoint

logger = logging.getLogger(__name__)


class NetworkProvider(Protocol):
    async def get_public_endpoint(self) -> PublicEndpoint | None: ...

    async def health_check(self, endpoint: PublicEndpoint) -> bool: ...


class PlayitManualProvider:
    """Uses the endpoint configured from the Playit tunnel's own interface."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def get_public_endpoint(self) -> PublicEndpoint | None:
        if not self.settings.public_host or not self.settings.public_port:
            return None
        return PublicEndpoint(self.settings.public_host, self.settings.public_port)

    async def health_check(self, endpoint: PublicEndpoint) -> bool:
        address = urllib.parse.quote(f"{endpoint.host}:{endpoint.port}", safe=":")
        url = f"{self.settings.external_status_api}/{address}"

        def request() -> bool:
            req = urllib.request.Request(url, headers={"User-Agent": "MinecraftDiscordBot/0.1"})
            try:
                with urllib.request.urlopen(req, timeout=12) as response:
                    payload = json.load(response)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                logger.warning("External Minecraft status check failed: %s", type(exc).__name__)
                return False
            return payload.get("online") is True

        return await asyncio.to_thread(request)
