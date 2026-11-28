from __future__ import annotations

from pathlib import Path

import pytest

from minecraft_bot.config import Settings


def test_public_port_defaults_to_minecraft_java_port(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MINECRAFT_PUBLIC_HOST", "example.playit.gg")
    monkeypatch.delenv("MINECRAFT_PUBLIC_PORT", raising=False)

    result = Settings.load(env_file=tmp_path / "missing.env")

    assert result.public_host == "example.playit.gg"
    assert result.public_port == 25565


def test_public_port_can_override_default(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MINECRAFT_PUBLIC_HOST", "example.playit.gg")
    monkeypatch.setenv("MINECRAFT_PUBLIC_PORT", "12345")

    result = Settings.load(env_file=tmp_path / "missing.env")

    assert result.public_port == 12345


def test_tlauncher_allows_unrestricted_offline_mode(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TLAUNCHER_COMPATIBLE", "true")
    monkeypatch.setenv("MC_ONLINE_MODE", "false")
    monkeypatch.setenv("MC_WHITE_LIST", "false")
    monkeypatch.delenv("MC_ALLOWED_PLAYERS", raising=False)

    result = Settings.load(env_file=tmp_path / "missing.env")

    assert result.tlauncher_compatible
    assert not result.online_mode
    assert not result.whitelist_enabled
    assert result.allowed_players == ()


def test_whitelist_requires_at_least_one_allowed_player(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MC_WHITE_LIST", "true")
    monkeypatch.delenv("MC_ALLOWED_PLAYERS", raising=False)

    with pytest.raises(ValueError, match="at least one MC_ALLOWED_PLAYERS"):
        Settings.load(env_file=tmp_path / "missing.env")


def test_tlauncher_accepts_only_valid_allowlisted_names(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TLAUNCHER_COMPATIBLE", "true")
    monkeypatch.setenv("MC_ONLINE_MODE", "false")
    monkeypatch.setenv("MC_WHITE_LIST", "true")
    monkeypatch.setenv("MC_ALLOWED_PLAYERS", "TrustedPlayer, Another_One")

    result = Settings.load(env_file=tmp_path / "missing.env")

    assert result.tlauncher_compatible
    assert result.allowed_players == ("TrustedPlayer", "Another_One")


def test_docker_requires_an_immutable_image_digest(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SERVER_ADAPTER", "docker")
    monkeypatch.setenv("DOCKER_IMAGE", "itzg/minecraft-server:java21")

    with pytest.raises(ValueError, match="pinned by its full sha256 digest"):
        Settings.load(env_file=tmp_path / "missing.env")


def test_offline_authentication_cannot_be_enabled_implicitly(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MC_ONLINE_MODE", "false")
    monkeypatch.setenv("TLAUNCHER_COMPATIBLE", "false")

    with pytest.raises(ValueError, match="requires explicit TLAUNCHER_COMPATIBLE"):
        Settings.load(env_file=tmp_path / "missing.env")


def test_vanilla_server_requires_a_configured_jar(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MC_SERVER_TYPE", "VANILLA")
    monkeypatch.delenv("MC_SERVER_JAR", raising=False)

    with pytest.raises(ValueError, match="requires MC_SERVER_JAR"):
        Settings.load(env_file=tmp_path / "missing.env")


def test_vanilla_server_accepts_a_user_supplied_jar(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    jar_path = tmp_path / "server.jar"
    jar_path.write_bytes(b"test jar")
    monkeypatch.setenv("MC_SERVER_TYPE", "vanilla")
    monkeypatch.setenv("MC_SERVER_JAR", str(jar_path))
    monkeypatch.setenv("MC_VERSION", "26.3")

    result = Settings.load(env_file=tmp_path / "missing.env")

    assert result.server_type == "VANILLA"
    assert result.minecraft_version == "26.3"
    assert result.server_jar == jar_path.resolve()
