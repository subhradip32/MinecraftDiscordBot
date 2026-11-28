from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import discord

import bot as entrypoint
from minecraft_bot.discord_app import CreationView, MinecraftBot, SetupRestartView
from minecraft_bot.infrastructure.database import Database
from minecraft_bot.time_utils import format_ist


async def test_bot_registers_minecraft_commands_and_persistent_prompt(settings) -> None:
    assert callable(entrypoint.run)
    bot = MinecraftBot(settings, Database(settings.database_path))
    command_names = {command.name for command in bot.minecraft.commands}
    assert {
        "status",
        "address",
        "start",
        "stop",
        "restart",
        "backup",
        "setup",
        "settings",
        "logs",
    } <= command_names

    view = CreationView(bot, "session-id")
    assert view.timeout is None
    assert view.create_button.custom_id == "minecraft:create:session-id"
    assert view.not_now_button.custom_id == "minecraft:cancel:session-id"

    restart_view = SetupRestartView(bot, 123)
    assert restart_view.timeout == 120
    assert {button.label for button in restart_view.children} == {
        "Restart Minecraft",
        "Not now",
    }
    await bot.close()


async def test_error_feedback_uses_red_embed_and_success_stays_plain(settings) -> None:
    bot = MinecraftBot(settings, Database(settings.database_path))
    error_interaction = Mock()
    error_interaction.response.is_done.return_value = False
    error_interaction.response.send_message = AsyncMock()

    await bot.send_user_message(error_interaction, "Could not confirm server readiness.")

    error_embed = error_interaction.response.send_message.await_args.kwargs["embed"]
    assert error_embed.color == discord.Color.red()

    success_interaction = Mock()
    success_interaction.response.is_done.return_value = False
    success_interaction.response.send_message = AsyncMock()

    await bot.send_user_message(success_interaction, "Minecraft was stopped successfully.")

    success_interaction.response.send_message.assert_awaited_once_with(
        "Minecraft was stopped successfully.", ephemeral=True
    )
    await bot.close()


def test_time_details_are_formatted_in_ist() -> None:
    utc_time = datetime(2026, 11, 29, 19, 49, 20, tzinfo=UTC)

    assert format_ist(utc_time) == "30 Nov 2026, 01:19:20 AM IST"
