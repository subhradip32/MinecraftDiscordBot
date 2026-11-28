from __future__ import annotations

from pathlib import Path

import pytest

from minecraft_bot.config import Settings


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Settings:
    values = {
        "DISCORD_BOT_TOKEN": "test-token",
        "DISCORD_GUILD_ID": "123456789",
        "VOICE_CHANNEL_ID": "123456790",
        "NOTIFICATION_CHANNEL_ID": "123456791",
        "ADMIN_ROLE_ID": "",
        "MINECRAFT_DATA_DIR": str(tmp_path / "server"),
        "DATABASE_PATH": str(tmp_path / "bot.db"),
        "BACKUP_DIR": str(tmp_path / "backups"),
        "LOG_DIR": str(tmp_path / "logs"),
        "MC_EULA_ACCEPTED": "true",
        "MC_WHITE_LIST": "false",
        "SHUTDOWN_DELAY_SECONDS": "1",
        "PROMPT_TIMEOUT_SECONDS": "10",
        "STARTUP_TIMEOUT_SECONDS": "30",
        "MIN_FREE_DISK_GB": "1",
        "MIN_FREE_MEMORY_MB": "128",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return Settings.load(env_file=tmp_path / "missing.env")
