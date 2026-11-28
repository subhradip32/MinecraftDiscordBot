from __future__ import annotations

import asyncio
from datetime import UTC

from minecraft_bot.domain.models import ServerState
from minecraft_bot.infrastructure.database import Database


async def test_only_one_concurrent_start_claim_succeeds(tmp_path) -> None:
    database = Database(tmp_path / "bot.db")
    await database.open()
    try:
        server = await database.get_or_create_server(123, tmp_path / "world", "1.21.4", "PAPER")
        await database.set_server_state(server.id, ServerState.PROMPT_PENDING)
        claims = await asyncio.gather(
            database.claim_start(server.id, (ServerState.PROMPT_PENDING,)),
            database.claim_start(server.id, (ServerState.PROMPT_PENDING,)),
        )
        assert sorted(claims) == [False, True]
    finally:
        await database.close()


async def test_shutdown_generation_invalidates_old_timer(tmp_path) -> None:
    database = Database(tmp_path / "bot.db")
    await database.open()
    try:
        server = await database.get_or_create_server(123, tmp_path / "world", "1.21.4", "PAPER")
        await database.set_server_state(server.id, ServerState.PROMPT_PENDING)
        await database.set_server_state(server.id, ServerState.STARTING)
        await database.set_server_state(server.id, ServerState.ONLINE)
        from datetime import datetime, timedelta

        old_generation = await database.set_shutdown_deadline(
            server.id,
            datetime.now(UTC) - timedelta(seconds=1),
            ServerState.SHUTDOWN_PENDING,
        )
        new_generation = await database.set_shutdown_deadline(server.id, None, ServerState.ONLINE)
        assert new_generation == old_generation + 1
        assert not await database.shutdown_claim_matches(server.id, old_generation)
    finally:
        await database.close()
