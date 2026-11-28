from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from minecraft_bot.core.server_service import ServerService
from minecraft_bot.domain.models import LifecycleError, PublicEndpoint, ServerState
from minecraft_bot.infrastructure.database import Database


class FakeServer:
    running = False

    async def prepare(self) -> None:
        return None

    async def is_running(self, runtime_id=None) -> bool:
        return self.running

    async def start(self) -> str:
        self.running = True
        return "fake-pid"

    async def wait_ready(self, timeout: int) -> bool:
        return True

    async def stop(self, grace_seconds: int, runtime_id=None) -> bool:
        self.running = False
        return True

    async def command(self, command: str) -> str:
        return "Saved"

    async def logs(self, limit: int = 40) -> str:
        return "test log"


class FakeNetwork:
    def __init__(self) -> None:
        self.health_checks = 0
        self.health_result = True

    async def get_public_endpoint(self) -> PublicEndpoint:
        return PublicEndpoint("example.playit.gg", 25565)

    async def health_check(self, endpoint: PublicEndpoint) -> bool:
        self.health_checks += 1
        return self.health_result


class FakeNotifier:
    def __init__(self) -> None:
        self.humans = 1
        self.prompts = 0
        self.statuses = []

    async def prompt(self, session, create: bool) -> int:
        self.prompts += 1
        return 42

    async def status(self, title, message, *, endpoint=None) -> int:
        self.statuses.append(title)
        return 43

    async def member_count(self) -> int:
        return self.humans

    async def refresh_prompt(self, session, message: str) -> None:
        return None


async def test_status_does_not_verify_endpoint_when_server_is_stopped(settings) -> None:
    database = Database(settings.database_path)
    await database.open()
    server = FakeServer()
    network = FakeNetwork()
    service = ServerService(settings, database, server, network, FakeNotifier())
    try:
        record = await database.get_or_create_server(
            settings.guild_id,
            settings.data_dir,
            settings.minecraft_version,
            settings.server_type,
            settings.online_mode,
        )
        await database.set_endpoint(record.id, "stale.example.playit.gg", 25565)

        current, running, public = await service.status()

        assert current is not None
        assert not running
        assert not public
        assert current.public_host == "stale.example.playit.gg"
        assert network.health_checks == 0
    finally:
        await service.close()
        await database.close()


async def test_single_prompt_start_rejoin_cancels_shutdown_and_stops_after_empty(
    settings, tmp_path
) -> None:
    database = Database(settings.database_path)
    await database.open()
    server = FakeServer()
    notifier = FakeNotifier()
    service = ServerService(settings, database, server, FakeNetwork(), notifier)
    try:
        await service.member_joined()
        await service.member_joined()
        assert notifier.prompts == 1

        session = await database.get_active_session(settings.guild_id)
        assert session is not None
        result = await service.accept_prompt(session.id, 100)
        assert "public endpoint was verified" in result
        assert (await database.get_server(settings.guild_id)).status == ServerState.ONLINE

        notifier.humans = 0
        await service.member_left()
        await asyncio.sleep(0.1)
        notifier.humans = 1
        await service.member_joined()
        await asyncio.sleep(1.1)
        assert server.running
        assert (await database.get_server(settings.guild_id)).status == ServerState.ONLINE

        notifier.humans = 0
        await service.member_left()
        await asyncio.sleep(1.2)
        assert not server.running
        assert (await database.get_server(settings.guild_id)).status == ServerState.STOPPED
    finally:
        await service.close()
        await database.close()


async def test_changing_server_type_requires_a_separate_world(settings) -> None:
    database = Database(settings.database_path)
    await database.open()
    service = ServerService(
        replace(settings, server_type="VANILLA"),
        database,
        FakeServer(),
        FakeNetwork(),
        FakeNotifier(),
    )
    try:
        paper_server = await database.get_or_create_server(
            settings.guild_id,
            settings.data_dir,
            settings.minecraft_version,
            "PAPER",
            settings.online_mode,
        )

        with pytest.raises(LifecycleError, match="MC_SERVER_TYPE differs"):
            service._validate_server_settings(paper_server)
    finally:
        await service.close()
        await database.close()


async def test_stopped_world_can_be_migrated_to_explicit_tlauncher_mode(settings) -> None:
    database = Database(settings.database_path)
    await database.open()
    offline_settings = replace(
        settings,
        online_mode=False,
        tlauncher_compatible=True,
        whitelist_enabled=False,
        allowed_players=(),
    )
    server = FakeServer()
    service = ServerService(offline_settings, database, server, FakeNetwork(), FakeNotifier())
    try:
        await database.get_or_create_server(
            settings.guild_id,
            settings.data_dir,
            settings.minecraft_version,
            settings.server_type,
            online_mode=True,
        )

        await service.validate_configuration()

        migrated = await database.get_server(settings.guild_id)
        assert migrated is not None
        assert not migrated.online_mode
    finally:
        await service.close()
        await database.close()


async def test_running_world_cannot_change_authentication_mode(settings) -> None:
    database = Database(settings.database_path)
    await database.open()
    offline_settings = replace(
        settings,
        online_mode=False,
        tlauncher_compatible=True,
        whitelist_enabled=False,
        allowed_players=(),
    )
    server = FakeServer()
    server.running = True
    service = ServerService(offline_settings, database, server, FakeNetwork(), FakeNotifier())
    try:
        await database.get_or_create_server(
            settings.guild_id,
            settings.data_dir,
            settings.minecraft_version,
            settings.server_type,
            online_mode=True,
        )

        with pytest.raises(LifecycleError, match="Stop the existing Minecraft server"):
            await service.validate_configuration()
    finally:
        await service.close()
        await database.close()


async def test_restart_does_not_start_a_server_that_stopped_before_confirmation(settings) -> None:
    database = Database(settings.database_path)
    await database.open()
    server = FakeServer()
    service = ServerService(settings, database, server, FakeNetwork(), FakeNotifier())
    try:
        result = await service.restart()

        assert result == "Minecraft was no longer running; no restart was performed."
        assert not server.running
    finally:
        await service.close()
        await database.close()


async def test_start_retries_public_verification_when_server_is_already_running(settings) -> None:
    database = Database(settings.database_path)
    await database.open()
    server = FakeServer()
    server.running = True
    network = FakeNetwork()
    network.health_result = False
    service = ServerService(settings, database, server, network, FakeNotifier())
    try:
        await database.get_or_create_server(
            settings.guild_id,
            settings.data_dir,
            settings.minecraft_version,
            settings.server_type,
            settings.online_mode,
        )

        first_result = await service.manual_start()

        assert "public endpoint could not be verified" in first_result
        assert network.health_checks == 1

        network.health_result = True
        retry_result = await service.manual_start()

        assert "public endpoint is verified" in retry_result
        assert network.health_checks == 2
        record = await database.get_server(settings.guild_id)
        assert record is not None
        assert record.status == ServerState.ONLINE
    finally:
        await service.close()
        await database.close()
