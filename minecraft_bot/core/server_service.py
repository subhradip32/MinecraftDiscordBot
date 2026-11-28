from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from minecraft_bot.config import Settings
from minecraft_bot.domain.models import (
    LifecycleError,
    PublicEndpoint,
    ServerRecord,
    ServerState,
    VoiceSession,
)
from minecraft_bot.domain.state_machine import transition
from minecraft_bot.infrastructure.database import Database, utc_now
from minecraft_bot.infrastructure.network import NetworkProvider
from minecraft_bot.time_utils import format_ist

logger = logging.getLogger(__name__)


class ServerAdapter(Protocol):
    async def prepare(self) -> None: ...

    async def is_running(self, runtime_id: str | None = None) -> bool: ...

    async def start(self) -> str: ...

    async def wait_ready(self, timeout: int) -> bool: ...

    async def stop(self, grace_seconds: int, runtime_id: str | None = None) -> bool: ...

    async def command(self, command: str) -> str: ...

    async def logs(self, limit: int = 40) -> str: ...


class Notifier(Protocol):
    async def prompt(self, session: VoiceSession, create: bool) -> int | None: ...

    async def status(
        self, title: str, message: str, *, endpoint: PublicEndpoint | None = None
    ) -> int | None: ...

    async def member_count(self) -> int: ...

    async def refresh_prompt(self, session: VoiceSession, message: str) -> None: ...


class ServerService:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        server: ServerAdapter,
        network: NetworkProvider,
        notifier: Notifier,
    ) -> None:
        self.settings = settings
        self.database = database
        self.server = server
        self.network = network
        self.notifier = notifier
        self._lifecycle_lock = asyncio.Lock()
        self._operation_lock = asyncio.Lock()
        self._session_lock = asyncio.Lock()
        self._shutdown_tasks: dict[str, asyncio.Task[None]] = {}
        self._prompt_tasks: dict[str, asyncio.Task[None]] = {}

    async def member_joined(self, *, reconcile: bool = False) -> None:
        if await self.notifier.member_count() < 1:
            return
        async with self._session_lock:
            async with self._lifecycle_lock:
                server = await self._server_record()
                existing = await self.database.get_active_session(self.settings.guild_id)
                if existing:
                    if server.status == ServerState.SHUTDOWN_PENDING:
                        if await self.server.is_running(server.runtime_id):
                            await self.database.set_shutdown_deadline(
                                server.id, None, ServerState.ONLINE
                            )
                            self._cancel_timer(server.id)
                            await self._announce_existing(server)
                            return
                        await self.database.set_shutdown_deadline(
                            server.id, None, ServerState.STOPPED
                        )
                        self._cancel_timer(server.id)
                        await self.database.end_active_session(self.settings.guild_id)
                        existing = None
                    if existing is None:
                        pass
                    else:
                        if reconcile and await self.server.is_running(server.runtime_id):
                            await self._announce_existing(server)
                        return
                session = await self.database.create_session(
                    self.settings.guild_id, server.id, self.settings.voice_channel_id
                )
                if server.status == ServerState.SHUTDOWN_PENDING:
                    if await self.server.is_running(server.runtime_id):
                        await self.database.set_shutdown_deadline(
                            server.id, None, ServerState.ONLINE
                        )
                        self._cancel_timer(server.id)
                        await self.notifier.status(
                            "Shutdown cancelled", "A player rejoined; the server will stay online."
                        )
                        await self._announce_existing(server)
                        return
                    await self.database.set_shutdown_deadline(server.id, None, ServerState.STOPPED)
                    self._cancel_timer(server.id)
                    server = await self.database.get_server(self.settings.guild_id)
                    if server is None:
                        raise LifecycleError("The server record could not be found.")

                running = await self.server.is_running(server.runtime_id)
                if running:
                    await self._announce_existing(server)
                    return

                if server.status in {
                    ServerState.CREATING,
                    ServerState.STARTING,
                    ServerState.STOPPING,
                }:
                    await self.notifier.status(
                        "Minecraft server",
                        f"Server operation is already in progress ({server.status.value.lower()}).",
                    )
                    return

                if server.status != ServerState.PROMPT_PENDING:
                    target = ServerState.PROMPT_PENDING
                    transition(server.status, target)
                    await self.database.set_server_state(server.id, target)
                try:
                    message_id = await self.notifier.prompt(
                        session, create=not self._world_exists(Path(server.world_path))
                    )
                except Exception:
                    await self.database.set_server_state(server.id, ServerState.IDLE)
                    await self.database.end_active_session(self.settings.guild_id)
                    raise
                if message_id:
                    await self.database.set_session_message(session.id, prompt_id=message_id)
                self._schedule_prompt_expiry(session)

    async def member_left(self) -> None:
        if await self.notifier.member_count() > 0:
            return
        async with self._session_lock:
            await self.database.end_active_session(self.settings.guild_id)
            async with self._lifecycle_lock:
                server = await self.database.get_server(self.settings.guild_id)
                if (
                    server is None
                    or server.status
                    not in {
                        ServerState.ONLINE,
                        ServerState.SHUTDOWN_PENDING,
                        ServerState.ERROR,
                    }
                    or not await self.server.is_running(server.runtime_id)
                ):
                    return
                if server.status == ServerState.SHUTDOWN_PENDING:
                    return
                deadline = utc_now() + timedelta(seconds=self.settings.shutdown_delay_seconds)
                generation = await self.database.set_shutdown_deadline(
                    server.id, deadline, ServerState.SHUTDOWN_PENDING
                )
                self._cancel_timer(server.id)
                self._shutdown_tasks[server.id] = asyncio.create_task(
                    self._shutdown_after(server.id, generation, deadline),
                    name=f"minecraft-shutdown-{server.id}",
                )
                await self.notifier.status(
                    "Minecraft shutdown pending",
                    f"The voice channel is empty. The server will stop at "
                    f"{format_ist(deadline)} "
                    f"unless someone rejoins.",
                )

    async def accept_prompt(self, session_id: str, user_id: int) -> str:
        async with self._lifecycle_lock:
            session = await self.database.get_session(session_id)
            if (
                session is None
                or session.guild_id != str(self.settings.guild_id)
                or session.status != "ACTIVE"
                or session.voice_channel_id != str(self.settings.voice_channel_id)
            ):
                return "This prompt is no longer active."
            if utc_now() >= session.started_at + timedelta(
                seconds=self.settings.prompt_timeout_seconds
            ):
                return "This prompt has expired."
            if await self.notifier.member_count() < 1:
                return "The voice channel is empty. Join it before starting the server."
            server = await self.database.get_server(session.guild_id)
            if server is None:
                raise LifecycleError("The server record could not be found.")
            if await self.server.is_running(server.runtime_id):
                return "The Minecraft server is already running."
            expected = (ServerState.PROMPT_PENDING, ServerState.STOPPED, ServerState.ERROR)
            create_world = not self._world_exists(Path(server.world_path))
            target = ServerState.CREATING if create_world else ServerState.STARTING
            if not await self.database.claim_start(server.id, expected, target):
                latest = await self.database.get_server(session.guild_id)
                state = latest.status.value.lower() if latest else "unknown"
                return f"A server operation is already underway ({state})."

        return await self._start_claimed(session, server)

    async def _start_claimed(self, session: VoiceSession, server: ServerRecord) -> str:
        async with self._operation_lock:
            return await self._run_start_claimed(session, server)

    async def _run_start_claimed(self, session: VoiceSession, server: ServerRecord) -> str:
        ready_persisted = False
        try:
            await self.notifier.refresh_prompt(
                session, "Preparing the persistent Minecraft world..."
            )
            await self.server.prepare()
            claimed_server = await self.database.get_server_by_id(server.id)
            if claimed_server and claimed_server.status == ServerState.CREATING:
                await self.database.set_server_state(server.id, ServerState.STARTING)
            running = await self.server.is_running(server.runtime_id)
            runtime_id = server.runtime_id if running else await self.server.start()
            await self.database.set_server_state(
                server.id, ServerState.STARTING, runtime_id=runtime_id, clear_error=True
            )
            await self.notifier.refresh_prompt(session, "Waiting for Minecraft to become ready...")
            if not await self.server.wait_ready(self.settings.startup_timeout_seconds):
                raise LifecycleError(
                    "Minecraft did not become ready before the startup timeout. "
                    "Check the server log."
                )
            endpoint = await self.network.get_public_endpoint()
            if endpoint is None:
                raise LifecycleError(
                    "Minecraft started, but no public endpoint is configured. "
                    "Set MINECRAFT_PUBLIC_HOST from your Playit tunnel."
                )
            await self.notifier.refresh_prompt(
                session, "Checking the public endpoint from an external Minecraft status service..."
            )
            if not await self.network.health_check(endpoint):
                raise LifecycleError(
                    f"Minecraft is running, but the external status probe cannot reach "
                    f"the configured endpoint {endpoint}. Verify the Playit agent and TCP "
                    "origin, and make sure MINECRAFT_PUBLIC_PORT matches the public port "
                    "assigned by Playit."
                )
            await self.database.set_endpoint(server.id, endpoint.host, endpoint.port)
            await self.database.set_server_state(
                server.id, ServerState.ONLINE, runtime_id=runtime_id, clear_error=True
            )
            ready_persisted = True
            try:
                await self.notifier.status(
                    "Minecraft server is ready",
                    f"Edition: Java\nSoftware: {server.server_type.title()}\n"
                    f"Version: {server.minecraft_version}\n"
                    f"Status: Online\nMaximum players: {self.settings.max_players}\n"
                    f"Current players: Not available\n\nJoin using:\n`{endpoint}`",
                    endpoint=endpoint,
                )
                await self.notifier.refresh_prompt(session, "The Minecraft server is ready.")
            except Exception:
                logger.exception("Minecraft is ready, but Discord notification failed")
                return (
                    "Minecraft is online and the endpoint was verified, but the Discord status "
                    "message could not be updated."
                )
            self._cancel_prompt(session.id)
            if await self.notifier.member_count() == 0:
                await self.member_left()
            return "The Minecraft server is online and the public endpoint was verified."
        except Exception as exc:
            logger.exception("Minecraft startup or public readiness check failed")
            latest = await self.database.get_server(server.guild_id)
            if (
                not ready_persisted
                and latest
                and latest.status not in {ServerState.ERROR, ServerState.STOPPED}
            ):
                await self.database.set_server_state(server.id, ServerState.ERROR, error=str(exc))
            if ready_persisted:
                return (
                    "Minecraft is online and the endpoint was verified, but follow-up work failed: "
                    f"{str(exc)[:700]}"
                )
            safe_message = str(exc)[:800]
            await self.notifier.status(
                "Minecraft startup failed",
                f"{safe_message}\nThe server process may still be running; "
                "review logs before retrying.",
            )
            return f"Could not confirm server readiness: {safe_message}"

    async def decline_prompt(self, session_id: str) -> str:
        async with self._lifecycle_lock:
            session = await self.database.get_session(session_id)
            if (
                session is None
                or session.guild_id != str(self.settings.guild_id)
                or session.voice_channel_id != str(self.settings.voice_channel_id)
                or session.status != "ACTIVE"
            ):
                return "This prompt is no longer active."
            if utc_now() >= session.started_at + timedelta(
                seconds=self.settings.prompt_timeout_seconds
            ):
                return "This prompt has expired."
            server = await self.database.get_server(session.guild_id)
            if server and server.status == ServerState.PROMPT_PENDING:
                await self.database.set_server_state(server.id, ServerState.IDLE)
            await self.database.end_active_session(self.settings.guild_id)
            self._cancel_prompt(session.id)
            await self.notifier.refresh_prompt(session, "The start request was declined.")
            return "Okay. No server was started."

    async def manual_start(self) -> str:
        running = False
        session: VoiceSession | None = None
        server: ServerRecord
        async with self._lifecycle_lock:
            server = await self._server_record()
            running = await self.server.is_running(server.runtime_id)
            if running:
                if server.status == ServerState.SHUTDOWN_PENDING:
                    await self.database.set_shutdown_deadline(server.id, None, ServerState.ONLINE)
                    self._cancel_timer(server.id)
                session = None
            elif server.status in {
                ServerState.CREATING,
                ServerState.STARTING,
                ServerState.STOPPING,
            }:
                return f"A server operation is already underway ({server.status.value.lower()})."
            elif server.status == ServerState.SHUTDOWN_PENDING:
                await self.database.set_shutdown_deadline(server.id, None, ServerState.STOPPED)
                self._cancel_timer(server.id)
                server = await self.database.get_server(self.settings.guild_id)
                if server is None:
                    raise LifecycleError("The server record could not be found.")
            if running:
                pass
            else:
                if server.status not in {
                    ServerState.PROMPT_PENDING,
                    ServerState.STOPPED,
                    ServerState.ERROR,
                }:
                    await self.database.set_server_state(server.id, ServerState.PROMPT_PENDING)
                session = await self.database.create_session(
                    self.settings.guild_id, server.id, self.settings.voice_channel_id
                )
                create_world = not self._world_exists(Path(server.world_path))
                target = ServerState.CREATING if create_world else ServerState.STARTING
                claimed = await self.database.claim_start(
                    server.id,
                    (ServerState.PROMPT_PENDING, ServerState.STOPPED, ServerState.ERROR),
                    target,
                )
                if not claimed:
                    return "A server operation is already underway."
        if running:
            endpoint_verified = await self._announce_existing(server)
            if await self.notifier.member_count() == 0:
                await self.member_left()
            if endpoint_verified:
                return "Minecraft is already running and its public endpoint is verified."
            return (
                "Minecraft is already running locally, but its public endpoint could not be "
                "verified. Check the Playit agent, TCP origin, and configured public port."
            )
        if session is None:
            raise RuntimeError("Start was claimed without creating a session")
        return await self._start_claimed(session, server)

    async def manual_stop(self) -> str:
        async with self._operation_lock:
            return await self._manual_stop_locked()

    async def _manual_stop_locked(self) -> str:
        async with self._lifecycle_lock:
            server = await self.database.get_server(self.settings.guild_id)
            if server is None or not await self.server.is_running(server.runtime_id):
                return "The Minecraft server is already stopped."
            await self.database.set_server_state(server.id, ServerState.STOPPING)
            try:
                stopped = await self.server.stop(
                    self.settings.stop_grace_seconds, server.runtime_id
                )
            except Exception as exc:
                await self.database.set_server_state(server.id, ServerState.ERROR, error=str(exc))
                return f"Minecraft could not be stopped safely: {str(exc)[:500]}"
            if not stopped:
                await self.database.set_server_state(
                    server.id,
                    ServerState.ERROR,
                    error="Graceful stop timed out; process remains running.",
                )
                return "Minecraft did not stop gracefully; the process was left running."
            await self.database.set_shutdown_deadline(server.id, None, ServerState.STOPPED)
            await self.database.set_server_state(
                server.id, ServerState.STOPPED, stopped_at=utc_now(), clear_error=True
            )
            self._cancel_timer(server.id)
            await self.notifier.status(
                "Minecraft server stopped", "The world has been saved and remains on this device."
            )
            return "Minecraft was stopped. The persistent world was preserved."

    async def restart(self) -> str:
        stopped = await self.manual_stop()
        if stopped == "The Minecraft server is already stopped.":
            return "Minecraft was no longer running; no restart was performed."
        if stopped != "Minecraft was stopped. The persistent world was preserved.":
            return stopped
        return await self.manual_start()

    async def backup(self) -> Path:
        async with self._operation_lock:
            server = await self.database.get_server(self.settings.guild_id)
            if server is None:
                raise LifecycleError("No Minecraft world exists to back up.")
            is_running = await self.server.is_running(server.runtime_id)
            if is_running:
                await self.server.command("save-off")
                try:
                    await self.server.command("save-all flush")
                    await asyncio.sleep(2)
                    archive = await self._create_backup(Path(server.world_path))
                finally:
                    await self.server.command("save-on")
            else:
                archive = await self._create_backup(Path(server.world_path))
            return archive

    async def status(self) -> tuple[ServerRecord | None, bool, bool]:
        server = await self.database.get_server(self.settings.guild_id)
        if server is None:
            return None, False, False
        running = await self.server.is_running(server.runtime_id)
        endpoint = await self.network.get_public_endpoint()
        available = bool(running and endpoint and await self.network.health_check(endpoint))
        if available and endpoint:
            await self.database.set_endpoint(server.id, endpoint.host, endpoint.port)
            server = await self.database.get_server(self.settings.guild_id)
        return server, running, available

    async def logs(self) -> str:
        return await self.server.logs()

    async def recover(self) -> None:
        server = await self.database.get_server(self.settings.guild_id)
        if server is not None:
            self._validate_server_settings(server)
            await self._synchronize_authentication_mode(server)
            running = await self.server.is_running(server.runtime_id)
            if running:
                if server.status not in {
                    ServerState.ONLINE,
                    ServerState.SHUTDOWN_PENDING,
                    ServerState.STOPPING,
                    ServerState.STARTING,
                }:
                    await self.database.set_server_state(
                        server.id, ServerState.STARTING, runtime_id=server.runtime_id
                    )
                endpoint = await self.network.get_public_endpoint()
                if endpoint and await self.network.health_check(endpoint):
                    await self.database.set_endpoint(server.id, endpoint.host, endpoint.port)
                    if server.status not in {ServerState.SHUTDOWN_PENDING, ServerState.STOPPING}:
                        await self.database.set_server_state(
                            server.id, ServerState.ONLINE, runtime_id=server.runtime_id
                        )
                elif server.status not in {
                    ServerState.SHUTDOWN_PENDING,
                    ServerState.STOPPING,
                    ServerState.ERROR,
                }:
                    await self.database.set_server_state(
                        server.id,
                        ServerState.ERROR,
                        error=(
                            "Minecraft process is running but its public endpoint is not verified."
                        ),
                    )
            elif not running and server.status in {
                ServerState.ONLINE,
                ServerState.SHUTDOWN_PENDING,
                ServerState.STOPPING,
            }:
                await self.database.set_server_state(
                    server.id,
                    ServerState.STOPPED,
                    stopped_at=utc_now(),
                    error="Minecraft process was not running during recovery.",
                )
                await self.database.set_shutdown_deadline(server.id, None, ServerState.STOPPED)

        for pending in await self.database.pending_shutdowns():
            if pending.shutdown_deadline_utc is None:
                continue
            if await self.notifier.member_count() > 0:
                await self.database.set_shutdown_deadline(pending.id, None, ServerState.ONLINE)
                await self.notifier.status(
                    "Shutdown cancelled",
                    "The voice channel is occupied; the server will stay online.",
                )
                continue
            current_task = self._shutdown_tasks.get(pending.id)
            if current_task and not current_task.done():
                continue
            self._shutdown_tasks[pending.id] = asyncio.create_task(
                self._shutdown_after(
                    pending.id, pending.shutdown_generation, pending.shutdown_deadline_utc
                ),
                name=f"minecraft-shutdown-recovery-{pending.id}",
            )
        for session in await self.database.active_sessions():
            server = await self.database.get_server(session.guild_id)
            if server and server.status == ServerState.PROMPT_PENDING:
                self._schedule_prompt_expiry(session)

    async def _shutdown_after(self, server_id: str, generation: int, deadline: datetime) -> None:
        stopped_persisted = False
        try:
            delay = max(0, (deadline - utc_now()).total_seconds())
            await asyncio.sleep(delay)
            if not await self.database.shutdown_claim_matches(server_id, generation):
                return
            async with self._operation_lock:
                async with self._lifecycle_lock:
                    if not await self.database.shutdown_claim_matches(server_id, generation):
                        return
                    if await self.notifier.member_count() > 0:
                        await self.database.set_shutdown_deadline(
                            server_id, None, ServerState.ONLINE
                        )
                        return
                    server = await self.database.get_server(self.settings.guild_id)
                    if server is None or server.id != server_id:
                        return
                    await self.database.set_server_state(server.id, ServerState.STOPPING)
                    stopped = await self.server.stop(
                        self.settings.stop_grace_seconds, server.runtime_id
                    )
                    if not stopped:
                        raise LifecycleError("Minecraft did not stop within its graceful timeout.")
                    await self.database.set_shutdown_deadline(server.id, None, ServerState.STOPPED)
                    await self.database.set_server_state(
                        server.id, ServerState.STOPPED, stopped_at=utc_now(), clear_error=True
                    )
                    stopped_persisted = True
                    await self.notifier.status(
                        "Minecraft server stopped",
                        "The voice channel stayed empty. The server has saved and stopped; "
                        "the persistent world is preserved.",
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Automatic Minecraft shutdown failed")
            if not stopped_persisted:
                await self.database.set_server_state(server_id, ServerState.ERROR, error=str(exc))
                await self.notifier.status(
                    "Minecraft shutdown failed",
                    "The server could not be stopped safely. Check logs.",
                )
        finally:
            if self._shutdown_tasks.get(server_id) is asyncio.current_task():
                self._shutdown_tasks.pop(server_id, None)

    def _schedule_prompt_expiry(self, session: VoiceSession) -> None:
        self._cancel_prompt(session.id)
        self._prompt_tasks[session.id] = asyncio.create_task(
            self._expire_prompt(session),
            name=f"minecraft-prompt-expiry-{session.id}",
        )

    async def _expire_prompt(self, session: VoiceSession) -> None:
        try:
            expires = session.started_at + timedelta(seconds=self.settings.prompt_timeout_seconds)
            await asyncio.sleep(max(0, (expires - utc_now()).total_seconds()))
            async with self._lifecycle_lock:
                latest = await self.database.get_session(session.id)
                server = await self.database.get_server(session.guild_id)
                if (
                    latest is None
                    or latest.status != "ACTIVE"
                    or server is None
                    or server.status != ServerState.PROMPT_PENDING
                ):
                    return
                await self.database.end_active_session(self.settings.guild_id)
                await self.database.set_server_state(server.id, ServerState.IDLE)
                await self.notifier.refresh_prompt(session, "This start prompt has expired.")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Could not expire Minecraft start prompt")
        finally:
            if self._prompt_tasks.get(session.id) is asyncio.current_task():
                self._prompt_tasks.pop(session.id, None)

    async def _announce_existing(self, server: ServerRecord) -> bool:
        endpoint = await self.network.get_public_endpoint()
        if endpoint and await self.network.health_check(endpoint):
            await self.database.set_endpoint(server.id, endpoint.host, endpoint.port)
            await self.database.set_server_state(
                server.id, ServerState.ONLINE, runtime_id=server.runtime_id, clear_error=True
            )
            await self.notifier.status(
                "Minecraft server is online",
                f"Version: {server.minecraft_version}\nJoin using:\n`{endpoint}`",
                endpoint=endpoint,
            )
            return True
        else:
            latest = await self.database.get_server_by_id(server.id)
            if latest and latest.status not in {
                ServerState.SHUTDOWN_PENDING,
                ServerState.STOPPING,
                ServerState.ERROR,
            }:
                await self.database.set_server_state(
                    server.id,
                    ServerState.ERROR,
                    error="Minecraft process is running but its public endpoint is not verified.",
                )
            endpoint_detail = f"Configured endpoint: `{endpoint}`." if endpoint else (
                "No public endpoint is configured."
            )
            await self.notifier.status(
                "Minecraft server is running",
                "The local server is running, but its public endpoint could not be verified. "
                f"{endpoint_detail} Check the Playit agent, TCP origin, and public port.",
            )
            return False

    async def _server_record(self) -> ServerRecord:
        server = await self.database.get_or_create_server(
            self.settings.guild_id,
            self.settings.data_dir,
            self.settings.minecraft_version,
            self.settings.server_type,
            self.settings.online_mode,
        )
        self._validate_server_settings(server)
        await self._synchronize_authentication_mode(server)
        updated_server = await self.database.get_server_by_id(server.id)
        if updated_server is None:
            raise LifecycleError("The server record could not be found.")
        return updated_server

    def _validate_server_settings(self, server: ServerRecord) -> None:
        if Path(server.world_path).resolve() != self.settings.data_dir.resolve():
            raise LifecycleError(
                "MINECRAFT_DATA_DIR differs from the path stored for the existing world. "
                "Restore the original path before starting it."
            )
        if server.minecraft_version != self.settings.minecraft_version:
            raise LifecycleError(
                f"The existing world is on Minecraft {server.minecraft_version}; "
                f"configured version {self.settings.minecraft_version} requires a planned "
                "backup and migration before startup."
            )
        if server.server_type != self.settings.server_type:
            raise LifecycleError(
                "MC_SERVER_TYPE differs from the software used for this world. "
                "Use a separate data directory and database or plan a world migration first."
            )

    async def _synchronize_authentication_mode(self, server: ServerRecord) -> None:
        if server.online_mode == self.settings.online_mode:
            return
        if self.settings.online_mode or not self.settings.tlauncher_compatible:
            raise LifecycleError(
                "MC_ONLINE_MODE differs from the mode used for this world. Back up and plan "
                "the player-data migration before changing authentication mode."
            )
        if await self.server.is_running(server.runtime_id):
            raise LifecycleError(
                "Stop the existing Minecraft server before switching it to offline/TLauncher mode."
            )
        await self.database.set_server_online_mode(server.id, self.settings.online_mode)
        logger.warning(
            "Migrated the stored server authentication mode to offline; player UUIDs and "
            "player-specific data may differ from online mode."
        )

    async def validate_configuration(self) -> None:
        server = await self.database.get_server(self.settings.guild_id)
        if server:
            self._validate_server_settings(server)
            await self._synchronize_authentication_mode(server)

    async def _create_backup(self, world_path: Path) -> Path:
        if not world_path.exists():
            raise LifecycleError("Persistent server data directory does not exist.")
        self.settings.backup_dir.mkdir(parents=True, exist_ok=True)
        timestamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
        archive = self.settings.backup_dir / (f"minecraft-{timestamp}-{uuid.uuid4().hex[:8]}.zip")

        def write_archive() -> None:
            import zipfile

            temporary = archive.with_suffix(".zip.part")
            try:
                with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as output:
                    for path in world_path.rglob("*"):
                        if not path.is_file() or path.is_symlink() or path.name == ".rcon-password":
                            continue
                        relative = path.relative_to(world_path)
                        if path.name == "server.properties":
                            lines = path.read_text(encoding="utf-8").splitlines()
                            safe_text = "\n".join(
                                "rcon.password=" if line.startswith("rcon.password=") else line
                                for line in lines
                            )
                            output.writestr(str(relative), safe_text + "\n")
                        else:
                            output.write(path, str(relative))
                temporary.replace(archive)
                try:
                    archive.chmod(0o600)
                except OSError:
                    logger.warning("Could not restrict permissions on the world backup")
            except Exception:
                temporary.unlink(missing_ok=True)
                raise

        await asyncio.to_thread(write_archive)
        return archive

    @staticmethod
    def _world_exists(path: Path) -> bool:
        return (path / "world").exists()

    def _cancel_timer(self, server_id: str) -> None:
        task = self._shutdown_tasks.pop(server_id, None)
        if task is not None:
            task.cancel()

    def _cancel_prompt(self, session_id: str) -> None:
        task = self._prompt_tasks.pop(session_id, None)
        if task is not None:
            task.cancel()

    async def close(self) -> None:
        tasks = [*self._shutdown_tasks.values(), *self._prompt_tasks.values()]
        self._shutdown_tasks.clear()
        self._prompt_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
