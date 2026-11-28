from __future__ import annotations

import asyncio
import logging
import os
import secrets
import shutil
from typing import Any

import psutil

from minecraft_bot.config import Settings
from minecraft_bot.domain.models import LifecycleError

logger = logging.getLogger(__name__)


class DockerServerManager:
    """Optional Linux adapter. Docker API access stays local to the bot host."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: Any | None = None

    def _docker(self) -> Any:
        if self._client is None:
            try:
                import docker
            except ImportError as exc:
                raise LifecycleError(
                    "Docker adapter selected, but the optional 'docker' dependency is missing. "
                    "Install the docker extra."
                ) from exc
            try:
                self._client = docker.from_env()
                self._client.ping()
            except Exception as exc:
                raise LifecycleError(f"Cannot connect to the local Docker Engine: {exc}") from exc
        return self._client

    async def prepare(self) -> None:
        if not self.settings.eula_accepted:
            raise LifecycleError(
                "Server start blocked: review the Minecraft EULA, then set MC_EULA_ACCEPTED=true."
            )
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        password_path = self.settings.data_dir / ".rcon-password"
        if not password_path.exists():
            password_path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
            try:
                os.chmod(password_path, 0o600)
            except OSError:
                logger.warning("Could not restrict permissions on the Docker RCON password file")
        free_disk = shutil.disk_usage(self.settings.data_dir).free
        if free_disk < self.settings.min_free_disk_gb * 1024**3:
            raise LifecycleError(
                f"Insufficient free disk space: need at least {self.settings.min_free_disk_gb} GB."
            )
        memory_value = self.settings.docker_memory.lower()
        if not memory_value.endswith("g") or not memory_value[:-1].isdigit():
            raise LifecycleError(
                "DOCKER_MEMORY must be an integer number of gigabytes, such as 3g."
            )
        required_mb = int(memory_value[:-1]) * 1024 + self.settings.min_free_memory_mb
        if psutil.virtual_memory().available // (1024 * 1024) < required_mb:
            raise LifecycleError(
                "Insufficient available memory: Docker configuration needs approximately "
                f"{required_mb} MB."
            )
        await asyncio.to_thread(self._docker)

    async def is_running(self, runtime_id: str | None = None) -> bool:
        return await asyncio.to_thread(self._is_running, runtime_id)

    def _is_running(self, runtime_id: str | None) -> bool:
        try:
            container = self._find(runtime_id)
            container.reload()
            return container.status == "running"
        except Exception as exc:
            if exc.__class__.__name__ == "NotFound":
                return False
            raise LifecycleError(f"Could not inspect managed Docker container: {exc}") from exc

    async def start(self) -> str:
        return await asyncio.to_thread(self._start)

    def _start(self) -> str:
        client = self._docker()
        try:
            container = self._find(None)
            container.reload()
            if container.status == "running":
                return container.id
            container.start()
            return container.id
        except Exception as exc:
            if exc.__class__.__name__ != "NotFound":
                raise LifecycleError(f"Could not start Minecraft container: {exc}") from exc
        try:
            container = client.containers.run(
                self.settings.docker_image,
                name=self.settings.docker_container_name,
                detach=True,
                init=True,
                mem_limit=self.settings.docker_memory,
                nano_cpus=self.settings.docker_cpu_limit * 1_000_000_000,
                restart_policy={"Name": "no"},
                labels={
                    "managed-by": "discord-minecraft-bot",
                    "guild-id": str(self.settings.guild_id),
                },
                ports={"25565/tcp": 25565},
                volumes={str(self.settings.data_dir): {"bind": "/data", "mode": "rw"}},
                environment={
                    "EULA": "TRUE",
                    "TYPE": "PAPER",
                    "VERSION": self.settings.minecraft_version,
                    "MEMORY": self.settings.memory,
                    "MAX_PLAYERS": str(self.settings.max_players),
                    "PAPER_BUILD": str(self.settings.paper_build),
                    "MODE": self.settings.game_mode,
                    "DIFFICULTY": self.settings.difficulty,
                    "ONLINE_MODE": str(self.settings.online_mode).upper(),
                    "ENABLE_RCON": "true",
                    "RCON_PASSWORD_FILE": "/data/.rcon-password",
                    "ENABLE_WHITELIST": str(self.settings.whitelist_enabled).upper(),
                    "WHITELIST": (
                        ",".join(self.settings.allowed_players)
                        if self.settings.whitelist_enabled
                        else ""
                    ),
                },
            )
            logger.info("Started managed Minecraft container %s", container.id[:12])
            return container.id
        except Exception as exc:
            raise LifecycleError(f"Could not create Minecraft container: {exc}") from exc

    async def wait_ready(self, timeout: int) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            running = await self.is_running()
            if not running:
                return False
            logs = await self.logs(100)
            if "Done (" in logs:
                return True
            await asyncio.sleep(2)
        return False

    async def stop(self, grace_seconds: int, runtime_id: str | None = None) -> bool:
        def stop_container() -> bool:
            try:
                container = self._find(runtime_id)
                container.stop(timeout=grace_seconds)
                container.reload()
                return container.status != "running"
            except Exception as exc:
                if exc.__class__.__name__ == "NotFound":
                    return True
                raise LifecycleError(f"Could not stop Minecraft container: {exc}") from exc

        return await asyncio.to_thread(stop_container)

    async def command(self, command: str) -> str:
        return await asyncio.to_thread(self._command, command)

    def _command(self, command: str) -> str:
        try:
            container = self._find(None)
            result = container.exec_run(["rcon-cli", command], demux=True)
            if result.exit_code != 0:
                raise LifecycleError("Minecraft RCON command failed in the container.")
            output = result.output[0] or b""
            return output.decode(errors="replace")
        except Exception as exc:
            if isinstance(exc, LifecycleError):
                raise
            raise LifecycleError(f"Could not execute Minecraft console command: {exc}") from exc

    async def logs(self, limit: int = 40) -> str:
        def read() -> str:
            try:
                container = self._find(None)
                return container.logs(tail=limit).decode(errors="replace")[-3500:]
            except Exception as exc:
                if exc.__class__.__name__ == "NotFound":
                    return "No Minecraft container exists yet."
                raise LifecycleError(f"Could not read Minecraft logs: {exc}") from exc

        return await asyncio.to_thread(read)

    def _find(self, runtime_id: str | None) -> Any:
        client = self._docker()
        if runtime_id:
            try:
                container = client.containers.get(runtime_id)
            except Exception as exc:
                if exc.__class__.__name__ != "NotFound":
                    raise
                container = client.containers.get(self.settings.docker_container_name)
        else:
            container = client.containers.get(self.settings.docker_container_name)
        container.reload()
        labels = container.attrs.get("Config", {}).get("Labels") or {}
        if labels.get("managed-by") != "discord-minecraft-bot" or labels.get("guild-id") != str(
            self.settings.guild_id
        ):
            raise LifecycleError(
                "Refusing to manage a Docker container without the expected ownership labels."
            )
        return container
