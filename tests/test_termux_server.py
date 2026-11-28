from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from minecraft_bot.infrastructure.termux_server import TermuxServerManager


async def test_vanilla_uses_supplied_jar_and_nogui(
    settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    jar_path = tmp_path / "server.jar"
    jar_path.write_bytes(b"test jar")
    data_dir = tmp_path / "server-data"
    vanilla_settings = replace(
        settings,
        server_type="VANILLA",
        minecraft_version="26.3",
        server_jar=jar_path,
        data_dir=data_dir,
    )
    manager = TermuxServerManager(vanilla_settings)
    monkeypatch.setattr(manager, "_check_resources", lambda: None)
    monkeypatch.setattr(
        manager,
        "_download_paper",
        lambda: pytest.fail("Vanilla startup must not download Paper"),
    )

    await manager.prepare()

    command: tuple[str, ...] = ()
    working_directory: Path | None = None

    class Process:
        pid = 12345

        async def wait(self) -> int:
            return 0

    async def create_process(*args: str, **kwargs: object) -> Process:
        nonlocal command, working_directory
        command = args
        cwd = kwargs.get("cwd")
        assert isinstance(cwd, Path)
        working_directory = cwd
        return Process()

    async def is_running(_runtime_id: str | None = None) -> bool:
        return False

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(manager, "is_running", is_running)

    assert await manager.start() == "12345"
    await asyncio.sleep(0)

    jar_index = command.index("-jar")
    assert command[jar_index + 1] == str(jar_path)
    assert command[-1] == "nogui"
    assert working_directory == data_dir


def test_tlauncher_settings_write_offline_unrestricted_properties(settings, tmp_path: Path) -> None:
    offline_settings = replace(
        settings,
        online_mode=False,
        tlauncher_compatible=True,
        whitelist_enabled=False,
        allowed_players=(),
        data_dir=tmp_path / "server-data",
    )
    manager = TermuxServerManager(offline_settings)
    manager.data_dir.mkdir()

    manager._write_server_properties()

    properties = dict(
        line.split("=", 1)
        for line in manager.properties_path.read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.startswith("#")
    )
    assert properties["online-mode"] == "false"
    assert properties["white-list"] == "false"
