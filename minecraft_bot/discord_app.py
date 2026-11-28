from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime

import discord
from discord import app_commands
from discord.ext import commands

from minecraft_bot.config import Settings
from minecraft_bot.core.server_service import ServerService
from minecraft_bot.domain.models import PublicEndpoint, ServerState, VoiceSession
from minecraft_bot.infrastructure.database import Database
from minecraft_bot.time_utils import IST, format_ist

logger = logging.getLogger(__name__)

_ERROR_MARKERS = (
    "error",
    "failed",
    "could not",
    "did not",
    "permission required",
    "only the administrator",
    "not online at a verified public endpoint",
    "join the configured minecraft voice channel",
    "this prompt is no longer active",
    "this prompt has expired",
    "the voice channel is empty. join it before starting",
    "a server operation is already underway",
    "no restart was performed",
    "public endpoint is not currently verified",
)


def _is_error_message(message: str) -> bool:
    lowered = message.lower()
    return any(marker in lowered for marker in _ERROR_MARKERS)


def _error_embed(message: str) -> discord.Embed:
    return discord.Embed(
        title="Error",
        description=message[:4000],
        color=discord.Color.red(),
    )


class MinecraftBot(commands.Bot):
    def __init__(
        self, settings: Settings, database: Database, service: ServerService | None = None
    ) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.settings = settings
        self.database = database
        self._service = service
        self._recovered = False
        self.minecraft = app_commands.Group(
            name="minecraft", description="Manage the shared server"
        )
        self.tree.add_command(self.minecraft)
        self._register_commands()

    @property
    def service(self) -> ServerService:
        if self._service is None:
            raise RuntimeError("Server service has not been configured")
        return self._service

    @service.setter
    def service(self, value: ServerService) -> None:
        self._service = value

    async def setup_hook(self) -> None:
        for session in await self.database.active_sessions():
            if session.guild_id == str(self.settings.guild_id):
                server = await self.database.get_server(session.guild_id)
                if server is None or server.status != ServerState.PROMPT_PENDING:
                    continue
                view = CreationView(self, session.id)
                self.add_view(
                    view,
                    message_id=int(session.prompt_message_id)
                    if session.prompt_message_id
                    else None,
                )
        guild = discord.Object(id=self.settings.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def on_ready(self) -> None:
        logger.info("Logged in as %s", self.user)
        self._recovered = True
        await self.service.recover()
        if await self.member_count() > 0:
            await self.service.member_joined(reconcile=True)
        else:
            await self.service.member_left()

    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        monitored = self.settings.voice_channel_id
        joined = (
            after.channel is not None
            and after.channel.id == monitored
            and (before.channel is None or before.channel.id != monitored)
        )
        left = (
            before.channel is not None
            and before.channel.id == monitored
            and (after.channel is None or after.channel.id != monitored)
        )
        if not joined and not left:
            return
        await asyncio.sleep(0.25)
        if joined:
            await self.service.member_joined()
        if left:
            await self.service.member_left()

    async def close(self) -> None:
        await super().close()

    async def send_user_message(
        self,
        interaction: discord.Interaction,
        message: str,
        *,
        ephemeral: bool = True,
        error: bool = False,
    ) -> None:
        embed = _error_embed(message) if error or _is_error_message(message) else None
        if interaction.response.is_done():
            if embed:
                await interaction.followup.send(embed=embed, ephemeral=ephemeral)
            else:
                await interaction.followup.send(message, ephemeral=ephemeral)
        elif embed:
            await interaction.response.send_message(embed=embed, ephemeral=ephemeral)
        else:
            await interaction.response.send_message(message, ephemeral=ephemeral)

    async def member_count(self) -> int:
        guild = self.get_guild(self.settings.guild_id)
        channel = guild.get_channel(self.settings.voice_channel_id) if guild else None
        if channel is None:
            try:
                channel = await self.fetch_channel(self.settings.voice_channel_id)
            except discord.HTTPException as exc:
                logger.exception("Cannot fetch configured Minecraft voice channel")
                raise RuntimeError("Cannot reconcile configured Minecraft voice channel") from exc
        if not isinstance(channel, discord.VoiceChannel):
            raise RuntimeError("Configured Minecraft channel is not a voice channel")
        return sum(not member.bot for member in channel.members)

    async def prompt(self, session: VoiceSession, create: bool) -> int | None:
        channel = await self._notification_channel()
        title = "Minecraft Server"
        detail = "Someone joined the Minecraft lobby. Start the shared Java server?"
        view = CreationView(self, session.id)
        view.create_button.label = "Create Server" if create else "Start Server"
        message = await channel.send(
            embed=discord.Embed(
                title=title,
                description=detail,
                color=discord.Color.green(),
            ),
            view=view,
        )
        return message.id

    async def status(
        self, title: str, message: str, *, endpoint: PublicEndpoint | None = None
    ) -> int | None:
        channel = await self._notification_channel()
        notified_at = datetime.now(IST)
        embed = discord.Embed(
            title=title,
            description=message[:4000],
            color=(
                discord.Color.red()
                if _is_error_message(f"{title}\n{message}")
                else discord.Color.green()
                if endpoint
                else discord.Color.blurple()
            ),
            timestamp=notified_at,
        )
        embed.set_footer(text=f"Time: {format_ist(notified_at)}")
        if endpoint:
            embed.add_field(name="Address", value=f"`{endpoint}`", inline=False)
        sent = await channel.send(embed=embed)
        session = await self.database.get_active_session(self.settings.guild_id)
        if session:
            await self.database.set_session_message(session.id, status_id=sent.id)
        return sent.id

    async def refresh_prompt(self, session: VoiceSession, message: str) -> None:
        channel = await self._notification_channel()
        if channel is None or session.prompt_message_id is None:
            return
        try:
            prompt = await channel.fetch_message(int(session.prompt_message_id))
        except discord.NotFound:
            return
        embed = prompt.embeds[0] if prompt.embeds else discord.Embed(title="Minecraft Server")
        embed.description = message[:4000]
        ended = message.startswith("The Minecraft server is ready.") or any(
            word in message.lower() for word in ("prompt has expired", "request was declined")
        )
        view = None if ended else CreationView(self, session.id)
        await prompt.edit(embed=embed, view=view)

    async def is_prompt_participant(self, interaction: discord.Interaction) -> bool:
        user = interaction.user
        if not isinstance(user, discord.Member) or user.bot:
            return False
        if interaction.guild_id != self.settings.guild_id:
            return False
        if interaction.channel_id != self.settings.notification_channel_id:
            return False
        voice = user.voice
        return bool(voice and voice.channel and voice.channel.id == self.settings.voice_channel_id)

    def is_admin(self, interaction: discord.Interaction) -> bool:
        user = interaction.user
        if not isinstance(user, discord.Member):
            return False
        if user.guild_permissions.administrator:
            return True
        return bool(
            self.settings.admin_role_id
            and any(role.id == self.settings.admin_role_id for role in user.roles)
        )

    async def _notification_channel(self) -> discord.TextChannel:
        channel = self.get_channel(self.settings.notification_channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(self.settings.notification_channel_id)
            except discord.HTTPException as exc:
                logger.exception("Cannot fetch configured notification channel")
                raise RuntimeError("Cannot fetch configured notification channel") from exc
        if not isinstance(channel, discord.TextChannel):
            logger.error("Configured notification channel is not a text channel")
            raise RuntimeError("Configured notification channel is not a text channel")
        return channel

    def _register_commands(self) -> None:
        @self.minecraft.command(name="status", description="Show current Minecraft server status")
        async def status(interaction: discord.Interaction) -> None:
            server, running, public = await self.service.status()
            if server is None:
                text = "No shared server has been created yet."
            else:
                endpoint = (
                    f"{server.public_host}:{server.public_port}"
                    if running and public and server.public_host and server.public_port
                    else "Not externally verified / offline"
                )
                state = server.status.value
                if running and server.status == ServerState.ONLINE and not public:
                    state = "ONLINE (public endpoint unavailable)"
                text = (
                    f"State: **{state}**\n"
                    f"Process running: **{'yes' if running else 'no'}**\n"
                    f"Version: **{server.minecraft_version}**\n"
                    f"Address: `{endpoint}`"
                )
                if server.last_error:
                    text += f"\nLast error: {server.last_error[:500]}"
            has_error = bool(
                server
                and (
                    server.last_error
                    or server.status == ServerState.ERROR
                    or (running and not public)
                )
            )
            await self.send_user_message(interaction, text, error=has_error)

        @self.minecraft.command(name="address", description="Show a verified public server address")
        async def address(interaction: discord.Interaction) -> None:
            server, running, public = await self.service.status()
            if (
                not server
                or not running
                or not public
                or not server.public_host
                or not server.public_port
            ):
                await self.send_user_message(
                    interaction,
                    "The server is not online at a verified public endpoint.",
                    error=True,
                )
                return
            await self.send_user_message(
                interaction, f"Java server address: `{server.public_host}:{server.public_port}`"
            )

        @self.minecraft.command(name="start", description="Start the shared Minecraft server")
        async def start(interaction: discord.Interaction) -> None:
            if not self.is_admin(interaction) and not await self.is_prompt_participant(interaction):
                await self.send_user_message(
                    interaction,
                    "Join the configured Minecraft voice channel or ask an administrator.",
                    error=True,
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            result = await self.service.manual_start()
            await self.send_user_message(interaction, result)

        @self.minecraft.command(name="stop", description="Stop the server (administrator only)")
        async def stop(interaction: discord.Interaction) -> None:
            if not self.is_admin(interaction):
                await self.send_user_message(
                    interaction, "Administrator permission required.", error=True
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.send_user_message(interaction, await self.service.manual_stop())

        @self.minecraft.command(
            name="restart", description="Restart the server (administrator only)"
        )
        async def restart(interaction: discord.Interaction) -> None:
            if not self.is_admin(interaction):
                await self.send_user_message(
                    interaction, "Administrator permission required.", error=True
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.send_user_message(interaction, await self.service.restart())

        @self.minecraft.command(name="backup", description="Back up the world (administrator only)")
        async def backup(interaction: discord.Interaction) -> None:
            if not self.is_admin(interaction):
                await self.send_user_message(
                    interaction, "Administrator permission required.", error=True
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                archive = await self.service.backup()
            except Exception as exc:
                logger.exception("World backup failed")
                await self.send_user_message(
                    interaction, f"Backup failed: {str(exc)[:500]}", error=True
                )
            else:
                await self.send_user_message(interaction, f"World backup created: `{archive.name}`")

        @self.minecraft.command(name="setup", description="Configure channels and admin role")
        @app_commands.describe(
            voice_channel="Voice lobby monitored for the first/last person",
            notification_channel="Text channel for prompts and status updates",
            admin_role="Role allowed to stop, restart, back up, and configure the server",
        )
        async def setup(
            interaction: discord.Interaction,
            voice_channel: discord.VoiceChannel,
            notification_channel: discord.TextChannel,
            admin_role: discord.Role | None = None,
        ) -> None:
            if not self.is_admin(interaction):
                await self.send_user_message(
                    interaction, "Administrator permission required.", error=True
                )
                return
            self.settings = replace(
                self.settings,
                voice_channel_id=voice_channel.id,
                notification_channel_id=notification_channel.id,
                admin_role_id=admin_role.id if admin_role else None,
            )
            self.service.settings = self.settings
            await self.database.configure_guild(
                self.settings.guild_id,
                voice_channel.id,
                notification_channel.id,
                self.settings.admin_role_id,
                self.settings.shutdown_delay_seconds,
                self.settings.prompt_timeout_seconds,
                self.settings.minecraft_version,
                self.settings.max_players,
            )
            server = await self.database.get_server(self.settings.guild_id)
            if server and await self.service.server.is_running(server.runtime_id):
                view = SetupRestartView(self, interaction.user.id)
                await interaction.response.send_message(
                    "Channel settings were saved. Minecraft is running. Restart it now? "
                    "Players will be disconnected.",
                    view=view,
                    ephemeral=True,
                )
                view.message = await interaction.original_response()
                return
            await interaction.response.send_message(
                "Channel settings were saved. Minecraft is not running, so no restart is needed.",
                ephemeral=True,
            )

        @self.minecraft.command(
            name="settings", description="Show safe server settings (administrator only)"
        )
        async def settings(interaction: discord.Interaction) -> None:
            if not self.is_admin(interaction):
                await self.send_user_message(
                    interaction, "Administrator permission required.", error=True
                )
                return
            await interaction.response.send_message(
                f"Adapter: `{self.settings.server_adapter}`\n"
                f"Minecraft: `{self.settings.minecraft_version}` / `{self.settings.server_type}`\n"
                f"Offline mode: `{self.settings.tlauncher_compatible}`\n"
                f"Whitelist: `{self.settings.whitelist_enabled}`\n"
                f"Shutdown delay: `{self.settings.shutdown_delay_seconds}s`\n"
                f"Voice channel: <#{self.settings.voice_channel_id}>\n"
                f"Notification channel: <#{self.settings.notification_channel_id}>",
                ephemeral=True,
            )

        @self.minecraft.command(name="logs", description="Show a safe, truncated server log tail")
        async def logs(interaction: discord.Interaction) -> None:
            if not self.is_admin(interaction):
                await self.send_user_message(
                    interaction, "Administrator permission required.", error=True
                )
                return
            content = (await self.service.logs()).replace("```", "'''")[-1700:]
            await self.send_user_message(interaction, f"```text\n{content}\n```")


class SetupRestartView(discord.ui.View):
    def __init__(self, bot: MinecraftBot, requester_id: int) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.requester_id = requester_id
        self.message: discord.InteractionMessage | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await self.bot.send_user_message(
            interaction,
            "Only the administrator who ran `/minecraft setup` can respond to this prompt.",
            error=True,
            )
            return False
        return True

    @discord.ui.button(label="Restart Minecraft", style=discord.ButtonStyle.danger)
    async def restart_button(
        self, interaction: discord.Interaction, _button: discord.ui.Button[SetupRestartView]
    ) -> None:
        await interaction.response.defer()
        self.disable_all_items()
        self.stop()
        try:
            result = await self.bot.service.restart()
        except Exception as exc:
            logger.exception("Setup-triggered Minecraft restart failed")
            result = f"Minecraft restart failed: {str(exc)[:500]}"
        if interaction.message:
            if _is_error_message(result):
                await interaction.message.edit(content=None, embed=_error_embed(result), view=None)
            else:
                await interaction.message.edit(content=result, view=None)
        else:
            await self.bot.send_user_message(interaction, result)

    @discord.ui.button(label="Not now", style=discord.ButtonStyle.secondary)
    async def cancel_button(
        self, interaction: discord.Interaction, _button: discord.ui.Button[SetupRestartView]
    ) -> None:
        self.stop()
        await interaction.response.edit_message(
            content="Channel settings were saved. Minecraft was not restarted.",
            view=None,
        )

    async def on_timeout(self) -> None:
        self.stop()
        if self.message:
            await self.message.edit(
            content="Channel settings were saved. The restart prompt expired; "
            "Minecraft was not restarted.",
            view=None,
            )


class CreationView(discord.ui.View):
    def __init__(self, bot: MinecraftBot, session_id: str) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.session_id = session_id
        self.create_button.label = "Create / Start Server"
        self.create_button.custom_id = f"minecraft:create:{session_id}"
        self.not_now_button.custom_id = f"minecraft:cancel:{session_id}"

    @discord.ui.button(label="Create / Start Server", style=discord.ButtonStyle.success)
    async def create_button(
        self, interaction: discord.Interaction, button: discord.ui.Button[CreationView]
    ) -> None:
        if not await self.bot.is_prompt_participant(interaction):
            await self.bot.send_user_message(
                interaction,
                "Join the configured Minecraft voice channel before accepting this prompt.",
                error=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.bot.service.accept_prompt(self.session_id, interaction.user.id)
        await self.bot.send_user_message(interaction, result)

    @discord.ui.button(label="Not Now", style=discord.ButtonStyle.secondary)
    async def not_now_button(
        self, interaction: discord.Interaction, button: discord.ui.Button[CreationView]
    ) -> None:
        if not await self.bot.is_prompt_participant(interaction):
            await self.bot.send_user_message(
                interaction,
                "Join the configured Minecraft voice channel to dismiss this prompt.",
                error=True,
            )
            return
        result = await self.bot.service.decline_prompt(self.session_id)
        await self.bot.send_user_message(interaction, result)
        self.stop()
