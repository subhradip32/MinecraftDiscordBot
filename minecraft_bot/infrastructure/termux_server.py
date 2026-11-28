from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import shutil
import socket
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import psutil

from minecraft_bot.config import Settings
from minecraft_bot.domain.models import LifecycleError
from minecraft_bot.infrastructure.minecraft.rcon import RconClient

logger = logging.getLogger(__name__)


class TermuxServerManager:
    """Manages one Minecraft Java process and its persistent data directory."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.data_dir = settings.data_dir
        self.log_path = self.data_dir / "server.log"
        self.pid_path = self.data_dir / "server.pid"
        self.jar_path = settings.server_jar or self.data_dir / "paper.jar"
        self.properties_path = self.data_dir / "server.properties"
        self.rcon_password_path = self.data_dir / ".rcon-password"
        self._startup_log_offset: int | None = None

    async def prepare(self) -> None:
        if not self.settings.eula_accepted:
            raise LifecycleError(
                "Server start blocked: review the Minecraft EULA, then set MC_EULA_ACCEPTED=true."
            )
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.settings.server_type == "VANILLA":
            if not self.settings.server_jar:
                raise LifecycleError("MC_SERVER_TYPE=VANILLA requires MC_SERVER_JAR.")
            if not self.jar_path.is_file():
                raise LifecycleError(f"Configured server jar not found: {self.jar_path}")
        elif not self.jar_path.exists():
            if not self.settings.paper_download or self.settings.server_jar:
                raise LifecycleError(f"Configured server jar not found: {self.jar_path}")
            await asyncio.to_thread(self._download_paper)
        self._write_eula()
        self._write_server_properties()
        self._write_whitelist()
        self._check_resources()

    async def is_running(self, runtime_id: str | None = None) -> bool:
        return await self._managed_pid(runtime_id) is not None

    async def _managed_pid(self, runtime_id: str | None = None) -> int | None:
        pid_file = self._read_pid(None)
        candidates = [runtime_id, str(pid_file) if pid_file else None]
        for candidate in dict.fromkeys(candidates):
            pid = self._read_pid(candidate)
            if pid is None:
                continue
            if await asyncio.to_thread(self._is_managed_process, pid):
                return pid
        return None

    def _is_managed_process(self, pid: int) -> bool:
        try:
            process = psutil.Process(pid)
            if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
                return False
            command = " ".join(process.cmdline())
            return Path(process.cwd()).resolve() == self.data_dir.resolve() and (
                str(self.jar_path) in command or self.jar_path.name in command
            )
        except (psutil.Error, OSError):
            return False

    async def start(self) -> str:
        if await self.is_running():
            pid = self._read_pid(None)
            if pid is not None:
                return str(pid)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.log_path.exists() and self.log_path.stat().st_size > 10 * 1024 * 1024:
            rotated = self.log_path.with_suffix(".log.1")
            rotated.unlink(missing_ok=True)
            self.log_path.replace(rotated)
        self._startup_log_offset = self.log_path.stat().st_size if self.log_path.exists() else 0
        log_file = self.log_path.open("ab", buffering=0)
        no_gui_argument = "nogui" if self.settings.server_type == "VANILLA" else "--nogui"
        try:
            process = await asyncio.create_subprocess_exec(
                self.settings.java_executable,
                f"-Xms{self.settings.java_xms}",
                f"-Xmx{self.settings.java_xmx}",
                "-jar",
                str(self.jar_path),
                no_gui_argument,
                cwd=self.data_dir,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=log_file,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            raise LifecycleError(f"Could not start Java server: {exc}") from exc
        finally:
            log_file.close()
        self.pid_path.write_text(str(process.pid), encoding="ascii")
        asyncio.create_task(self._reap(process), name=f"minecraft-process-{process.pid}")
        return str(process.pid)

    async def _reap(self, process: asyncio.subprocess.Process) -> None:
        code = await process.wait()
        logger.info("Minecraft process %s exited with code %s", process.pid, code)
        if self._read_pid(None) == process.pid:
            self.pid_path.unlink(missing_ok=True)

    async def wait_ready(self, timeout: int) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if not await self.is_running():
                return False
            if await asyncio.to_thread(self._log_contains, "Done (", self._startup_log_offset or 0):
                return await asyncio.to_thread(self._local_port_ready)
            await asyncio.sleep(2)
        return False

    async def stop(self, grace_seconds: int, runtime_id: str | None = None) -> bool:
        pid = await self._managed_pid(runtime_id)
        if pid is None:
            self.pid_path.unlink(missing_ok=True)
            return True
        try:
            await asyncio.to_thread(self._rcon, "stop")
        except (OSError, ConnectionError, LifecycleError) as exc:
            raise LifecycleError(
                "Could not issue graceful Minecraft stop through local RCON; "
                "server was left running."
            ) from exc
        deadline = asyncio.get_running_loop().time() + grace_seconds
        while asyncio.get_running_loop().time() < deadline:
            if not await self.is_running(str(pid)):
                self.pid_path.unlink(missing_ok=True)
                return True
            await asyncio.sleep(1)
        return False

    async def command(self, command: str) -> str:
        return await asyncio.to_thread(self._rcon, command)

    async def logs(self, limit: int = 40) -> str:
        if not self.log_path.exists():
            return "No server log exists yet."

        def read_tail() -> list[str]:
            with self.log_path.open("rb") as source:
                source.seek(max(0, self.log_path.stat().st_size - 65536))
                return source.read().decode("utf-8", errors="replace").splitlines()

        lines = await asyncio.to_thread(read_tail)
        return "\n".join(lines[-limit:])[-3500:]

    def _rcon(self, command: str) -> str:
        password = self.rcon_password_path.read_text(encoding="utf-8").strip()
        return RconClient("127.0.0.1", 25575, password).command(command)

    def _check_resources(self) -> None:
        usage = shutil.disk_usage(self.data_dir)
        if usage.free < self.settings.min_free_disk_gb * 1024**3:
            raise LifecycleError(
                f"Insufficient free disk space: need at least {self.settings.min_free_disk_gb} GB."
            )
        available_mb = psutil.virtual_memory().available // (1024 * 1024)
        required_mb = _memory_mb(self.settings.java_xmx) + self.settings.min_free_memory_mb
        if available_mb < required_mb:
            raise LifecycleError(
                f"Insufficient available memory: need approximately {required_mb} MB."
            )

    def _write_eula(self) -> None:
        (self.data_dir / "eula.txt").write_text(
            "# Accepted explicitly via MC_EULA_ACCEPTED=true\n eula=true\n",
            encoding="utf-8",
        )

    def _write_server_properties(self) -> None:
        props: dict[str, str] = {}
        if self.properties_path.exists():
            for line in self.properties_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    key, value = stripped.split("=", 1)
                    props[key.strip()] = value.strip()
        props.update(
            {
                "server-port": "25565",
                "online-mode": str(self.settings.online_mode).lower(),
                "white-list": str(self.settings.whitelist_enabled).lower(),
                "max-players": str(self.settings.max_players),
                "difficulty": self.settings.difficulty,
                "gamemode": self.settings.game_mode,
                "view-distance": str(self.settings.view_distance),
                "simulation-distance": str(self.settings.simulation_distance),
                "enable-rcon": "true",
                "rcon.port": "25575",
                "rcon.ip": "127.0.0.1",
                "rcon.password": self._rcon_password(),
                "enable-query": "false",
                "server-ip": "",
            }
        )
        self.properties_path.write_text(
            "# Managed values are refreshed on each server start.\n"
            + "".join(f"{key}={value}\n" for key, value in props.items()),
            encoding="utf-8",
        )
        try:
            os.chmod(self.properties_path, 0o600)
        except OSError:
            logger.warning("Could not restrict permissions on server.properties")

    def _rcon_password(self) -> str:
        if not self.rcon_password_path.exists():
            self.rcon_password_path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
            try:
                os.chmod(self.rcon_password_path, 0o600)
            except OSError:
                logger.warning("Could not restrict permissions on the RCON password file")
        return self.rcon_password_path.read_text(encoding="utf-8").strip()

    def _write_whitelist(self) -> None:
        if not self.settings.whitelist_enabled:
            return
        entries = []
        for username in self.settings.allowed_players:
            offline_uuid = uuid.UUID(
                bytes=hashlib.md5(f"OfflinePlayer:{username}".encode()).digest(),
                version=3,
            )
            entries.append({"uuid": str(offline_uuid), "name": username})
        path = self.data_dir / "whitelist.json"
        path.write_text(json.dumps(entries, indent=2), encoding="utf-8")

    def _download_paper(self) -> None:
        base = (
            "https://fill.papermc.io/v3/projects/paper/versions/"
            f"{self.settings.minecraft_version}/builds"
        )
        try:
            request = urllib.request.Request(
                base, headers={"User-Agent": "MinecraftDiscordBot/0.1"}
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                builds = json.load(response)
            build = next(
                (
                    item
                    for item in builds
                    if item["id"] == self.settings.paper_build and item.get("channel") == "STABLE"
                ),
                None,
            )
            if build is None:
                raise LifecycleError(
                    f"Paper build {self.settings.paper_build} is not available as a stable "
                    f"build for Minecraft {self.settings.minecraft_version}."
                )
            artifact = build["downloads"]["server:default"]
            url = artifact["url"]
            expected_hash = artifact["checksums"]["sha256"]
            temporary = self.jar_path.with_suffix(".jar.part")
            hasher = hashlib.sha256()
            with (
                urllib.request.urlopen(url, timeout=60) as response,
                temporary.open("wb") as target,
            ):
                while chunk := response.read(1024 * 1024):
                    target.write(chunk)
                    hasher.update(chunk)
            if hasher.hexdigest() != expected_hash:
                temporary.unlink(missing_ok=True)
                raise LifecycleError("Downloaded Paper jar failed its official SHA-256 checksum.")
            temporary.replace(self.jar_path)
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, TypeError) as exc:
            raise LifecycleError(
                f"Could not download Paper for Minecraft {self.settings.minecraft_version}: {exc}"
            ) from exc

    def _read_pid(self, runtime_id: str | None) -> int | None:
        candidate = runtime_id
        if candidate is None:
            try:
                candidate = self.pid_path.read_text(encoding="ascii").strip()
            except OSError:
                return None
        try:
            return int(candidate) if candidate else None
        except ValueError:
            return None

    def _log_contains(self, text: str, offset: int) -> bool:
        if not self.log_path.exists():
            return False
        try:
            with self.log_path.open("rb") as source:
                source.seek(max(offset, self.log_path.stat().st_size - 65536))
                return text.encode() in source.read()
        except OSError:
            return False

    @staticmethod
    def _local_port_ready() -> bool:
        try:
            with socket.create_connection(("127.0.0.1", 25565), timeout=1):
                return True
        except OSError:
            return False


def _memory_mb(value: str) -> int:
    number = int(value[:-1])
    return number * (1024 if value.endswith("G") else 1)
